//! The client: configuration, the request loop with its retry policy, and
//! one method per endpoint.

use std::fmt;
use std::path::Path;
use std::sync::Arc;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use reqwest::header::{HeaderMap, ACCEPT, AUTHORIZATION, CONTENT_TYPE, RETRY_AFTER, USER_AGENT};
use reqwest::{Method, Url};
use serde_json::{json, Map, Value};

use crate::error::{Error, Result};
use crate::types::{
    CrawlJob, CrawlPage, Document, ExtractRequest, MapLink, MonitorUrls, ParseInput, WaitOptions,
};

/// The hosted API. A self-hoster sets `SNOOPSCAN_BASE_URL`, for example to
/// `http://localhost:8099`.
pub const DEFAULT_BASE_URL: &str = "https://api.snoopscan.com";

/// The client's own HTTP deadline when none is set.
pub const DEFAULT_TIMEOUT: Duration = Duration::from_secs(120);

/// Retries after the first attempt when none is set.
pub const DEFAULT_MAX_RETRIES: u32 = 2;

const NO_KEY: &str =
    "No API key: pass one or set SNOOPSCAN_API_KEY. Create one at https://snoopscan.com/app/keys";

// `timeout` (milliseconds) in a request body is the ENGINE's own budget: how
// long it may keep trying tiers server-side. The client's HTTP deadline is a
// different clock. Were they equal, the two would race and the client's
// deadline could win, reporting a transport timeout in place of the engine's
// clean JSON error. 10 seconds of margin covers connection setup and response
// transfer that sit outside the engine's own accounting.
const TIMEOUT_MARGIN: Duration = Duration::from_secs(10);

const RETRY_AFTER_CAP: Duration = Duration::from_secs(60);
const BACKOFF_BASE: Duration = Duration::from_millis(500);
const BACKOFF_CAP: Duration = Duration::from_secs(8);

/// The HTTP deadline for one request: the client's own, widened when the
/// body carries a numeric engine `timeout` in milliseconds to
/// `timeout / 1000 + 10s`. Never narrower than the client's own deadline. A
/// non-numeric `timeout` is ignored.
#[doc(hidden)]
pub fn http_timeout_for(body: &Value, client_default: Duration) -> Duration {
    let Some(ms) = body.get("timeout").and_then(Value::as_f64) else {
        return client_default;
    };
    let secs = ms / 1000.0 + TIMEOUT_MARGIN.as_secs_f64();
    if secs.is_finite() && secs > client_default.as_secs_f64() {
        Duration::from_secs_f64(secs)
    } else {
        client_default
    }
}

fn format_secs(d: Duration) -> String {
    let secs = d.as_secs_f64();
    if secs.fract() == 0.0 {
        format!("{}", secs as u64)
    } else {
        let text = format!("{secs:.3}");
        text.trim_end_matches('0').trim_end_matches('.').to_owned()
    }
}

/// Percent-encodes an id as one path segment.
fn segment(id: &str) -> String {
    let mut out = String::with_capacity(id.len());
    for byte in id.bytes() {
        if byte.is_ascii_alphanumeric() || matches!(byte, b'-' | b'.' | b'_' | b'~') {
            out.push(byte as char);
        } else {
            out.push_str(&format!("%{byte:02X}"));
        }
    }
    out
}

/// Merges caller options into a body. Options must be a JSON object (or
/// absent), and their keys win, as they do in the other SDKs.
fn with_options(
    mut body: Map<String, Value>,
    options: Option<Value>,
) -> Result<Map<String, Value>> {
    match options {
        None | Some(Value::Null) => Ok(body),
        Some(Value::Object(extra)) => {
            body.extend(extra);
            Ok(body)
        }
        Some(_) => Err(Error::invalid("options must be a JSON object")),
    }
}

fn list_at(data: &Value, key: &str) -> Vec<Value> {
    data.get(key)
        .and_then(Value::as_array)
        .cloned()
        .unwrap_or_default()
}

fn next_cursor(next: Option<&Value>) -> Option<String> {
    let next = next?.as_str()?;
    if next.is_empty() {
        return None;
    }
    let url = Url::parse(next)
        .or_else(|_| Url::parse("http://relative.invalid/").and_then(|base| base.join(next)))
        .ok()?;
    let cursor = url
        .query_pairs()
        .find(|(k, _)| k == "cursor")
        .map(|(_, v)| v.into_owned());
    cursor.filter(|c| !c.is_empty())
}

// Jitter without a random-number crate: the clock's sub-second nanoseconds
// are unpredictable enough to spread retries from many clients apart.
fn jitter_fraction() -> f64 {
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.subsec_nanos())
        .unwrap_or(0);
    f64::from(nanos % 1_000_000) / 1_000_000.0
}

fn backoff(retry: u32) -> Duration {
    let base = BACKOFF_BASE.as_secs_f64() * 2f64.powi(retry.min(16) as i32);
    let capped = base.min(BACKOFF_CAP.as_secs_f64());
    Duration::from_secs_f64(capped * (1.0 + 0.25 * jitter_fraction()))
}

fn retry_after(headers: &HeaderMap) -> Option<Duration> {
    let text = headers.get(RETRY_AFTER)?.to_str().ok()?.trim();
    let secs: f64 = text.parse().ok()?;
    if secs.is_finite() && secs >= 0.0 {
        Some(Duration::from_secs_f64(secs))
    } else {
        None
    }
}

/// Whether a call may be sent again after a failure it did not cause.
#[derive(Clone, Copy, PartialEq, Eq)]
enum Repeat {
    /// Reads: every GET and DELETE, and the POSTs that only read.
    Safe,
    /// POSTs that start a paid job or create something.
    Unsafe,
}

enum Body {
    None,
    Json(Map<String, Value>),
    File { name: String, bytes: Vec<u8> },
}

struct Inner {
    api_key: String,
    base_url: String,
    timeout: Duration,
    max_retries: u32,
    http: reqwest::Client,
    user_agent: String,
}

/// A SnoopScan API client.
///
/// Cheap to clone: clones share one connection pool.
///
/// ```no_run
/// # async fn run() -> snoopscan::Result<()> {
/// let snoop = snoopscan::Client::new()?; // reads SNOOPSCAN_API_KEY
/// let page = snoop.scrape("https://example.com/", None).await?;
/// println!("{}", page.markdown.unwrap_or_default());
/// # Ok(())
/// # }
/// ```
#[derive(Clone)]
pub struct Client {
    inner: Arc<Inner>,
}

impl fmt::Debug for Client {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("Client")
            .field("base_url", &self.inner.base_url)
            .field("timeout", &self.inner.timeout)
            .field("max_retries", &self.inner.max_retries)
            .field("api_key", &"<redacted>")
            .finish()
    }
}

/// Builds a [`Client`]. Every setting is optional.
#[derive(Default)]
pub struct ClientBuilder {
    api_key: Option<String>,
    base_url: Option<String>,
    timeout: Option<Duration>,
    max_retries: Option<u32>,
    http: Option<reqwest::Client>,
    env: Option<fn(&str) -> Option<String>>,
}

impl fmt::Debug for ClientBuilder {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("ClientBuilder")
            .field("base_url", &self.base_url)
            .field("timeout", &self.timeout)
            .field("max_retries", &self.max_retries)
            .field("api_key", &self.api_key.as_ref().map(|_| "<redacted>"))
            .finish()
    }
}

impl ClientBuilder {
    /// The API key. Without one, `SNOOPSCAN_API_KEY` is read.
    pub fn api_key(mut self, key: impl Into<String>) -> Self {
        self.api_key = Some(key.into());
        self
    }

    /// The API's address. Without one, `SNOOPSCAN_BASE_URL` is read, and
    /// then the hosted API is used. Trailing slashes are removed.
    pub fn base_url(mut self, url: impl Into<String>) -> Self {
        self.base_url = Some(url.into());
        self
    }

    /// The client's own HTTP deadline. Default 120 seconds.
    pub fn timeout(mut self, timeout: Duration) -> Self {
        self.timeout = Some(timeout);
        self
    }

    /// Retries after the first attempt. Default 2; 0 disables retries.
    pub fn max_retries(mut self, retries: u32) -> Self {
        self.max_retries = Some(retries);
        self
    }

    /// Your own `reqwest::Client`, for a proxy, custom TLS or shared pool.
    /// Its own timeout is overridden per request by this client's deadline.
    pub fn http_client(mut self, client: reqwest::Client) -> Self {
        self.http = Some(client);
        self
    }

    /// Replaces the environment lookup. For tests.
    #[doc(hidden)]
    pub fn env_lookup(mut self, lookup: fn(&str) -> Option<String>) -> Self {
        self.env = Some(lookup);
        self
    }

    /// Builds the client. Fails with `INVALID_REQUEST` when there is no key.
    pub fn build(self) -> Result<Client> {
        let env = self.env.unwrap_or(|name: &str| std::env::var(name).ok());
        let non_empty = |v: Option<String>| v.filter(|s| !s.trim().is_empty());

        let api_key = non_empty(self.api_key)
            .or_else(|| non_empty(env("SNOOPSCAN_API_KEY")))
            .ok_or_else(|| Error::invalid(NO_KEY))?;
        let base_url = non_empty(self.base_url)
            .or_else(|| non_empty(env("SNOOPSCAN_BASE_URL")))
            .unwrap_or_else(|| DEFAULT_BASE_URL.to_owned());
        let base_url = base_url.trim().trim_end_matches('/').to_owned();
        let http = match self.http {
            Some(client) => client,
            None => reqwest::Client::builder().build().map_err(|e| {
                Error::new("INTERNAL", format!("Could not build the HTTP client: {e}"))
            })?,
        };

        Ok(Client {
            inner: Arc::new(Inner {
                api_key,
                base_url,
                timeout: self.timeout.unwrap_or(DEFAULT_TIMEOUT),
                max_retries: self.max_retries.unwrap_or(DEFAULT_MAX_RETRIES),
                http,
                user_agent: format!("snoopscan-rust/{}", crate::VERSION),
            }),
        })
    }
}

impl Client {
    /// A client configured from the environment: `SNOOPSCAN_API_KEY` and,
    /// when set, `SNOOPSCAN_BASE_URL`.
    pub fn new() -> Result<Client> {
        Client::builder().build()
    }

    /// A builder for every setting.
    pub fn builder() -> ClientBuilder {
        ClientBuilder::default()
    }

    /// The API address in use, without a trailing slash.
    pub fn base_url(&self) -> &str {
        &self.inner.base_url
    }

    /// The client's own HTTP deadline.
    pub fn timeout(&self) -> Duration {
        self.inner.timeout
    }

    /// Retries after the first attempt.
    pub fn max_retries(&self) -> u32 {
        self.inner.max_retries
    }

    // -- plumbing ----------------------------------------------------------

    async fn request(
        &self,
        method: Method,
        path: &str,
        query: &[(&str, String)],
        body: Body,
        repeat: Repeat,
    ) -> Result<Value> {
        let deadline = match &body {
            Body::Json(map) => http_timeout_for(&Value::Object(map.clone()), self.inner.timeout),
            _ => self.inner.timeout,
        };
        let mut url = Url::parse(&format!("{}{}", self.inner.base_url, path))
            .map_err(|e| Error::invalid(format!("Bad base URL {}: {e}", self.inner.base_url)))?;
        if !query.is_empty() {
            let mut pairs = url.query_pairs_mut();
            for (key, value) in query {
                pairs.append_pair(key, value);
            }
        }

        let mut attempt: u32 = 0;
        loop {
            let error = match self.attempt(&method, &url, path, &body, deadline).await {
                Ok(data) => return Ok(data),
                Err(error) => error,
            };
            if attempt >= self.inner.max_retries || !Self::should_retry(&error, repeat) {
                return Err(error);
            }
            let wait = match (error.status(), error.retry_after()) {
                (Some(429), Some(after)) => after.min(RETRY_AFTER_CAP),
                _ => backoff(attempt),
            };
            tokio::time::sleep(wait).await;
            attempt += 1;
        }
    }

    fn should_retry(error: &Error, repeat: Repeat) -> bool {
        match error.status() {
            // The rate limiter refused before anything ran: always safe.
            Some(429) => true,
            // A gateway's failure, or the API's own INTERNAL, on a call that
            // is safe to repeat. The engine's other codes are answers, and
            // asking again repeats the same work for the same answer.
            Some(500 | 502 | 503 | 504) => {
                repeat == Repeat::Safe && (!error.from_envelope || error.code() == "INTERNAL")
            }
            _ => false,
        }
    }

    async fn attempt(
        &self,
        method: &Method,
        url: &Url,
        path: &str,
        body: &Body,
        deadline: Duration,
    ) -> Result<Value> {
        let mut request = self
            .inner
            .http
            .request(method.clone(), url.clone())
            .timeout(deadline)
            .header(AUTHORIZATION, format!("Bearer {}", self.inner.api_key))
            .header(USER_AGENT, &self.inner.user_agent)
            .header(ACCEPT, "application/json");
        request = match body {
            Body::None => request,
            Body::Json(map) => request
                .header(CONTENT_TYPE, "application/json")
                .body(Value::Object(map.clone()).to_string()),
            // No Content-Type of our own: reqwest writes the boundary.
            Body::File { name, bytes } => {
                let part = reqwest::multipart::Part::bytes(bytes.clone()).file_name(name.clone());
                request.multipart(reqwest::multipart::Form::new().part("file", part))
            }
        };

        let response = request
            .send()
            .await
            .map_err(|e| self.transport_error(e, path, deadline))?;
        let status = response.status().as_u16();
        let after = retry_after(response.headers());
        let text = response
            .text()
            .await
            .map_err(|e| self.transport_error(e, path, deadline))?;
        Self::unwrap(status, after, &text)
    }

    fn transport_error(&self, error: reqwest::Error, path: &str, deadline: Duration) -> Error {
        if error.is_timeout() {
            return Error::new(
                "TIMEOUT",
                format!(
                    "Request to {path} timed out after {}s",
                    format_secs(deadline)
                ),
            );
        }
        // reqwest's own Display is only the outermost layer; the cause chain
        // is what says "connection refused" or "dns error".
        let mut cause = error.to_string();
        let mut source = std::error::Error::source(&error);
        while let Some(inner) = source {
            cause.push_str(": ");
            cause.push_str(&inner.to_string());
            source = inner.source();
        }
        Error::new(
            "NETWORK_ERROR",
            format!("Could not reach {}: {cause}", self.inner.base_url),
        )
    }

    fn unwrap(status: u16, retry_after: Option<Duration>, text: &str) -> Result<Value> {
        let payload: Option<Map<String, Value>> = serde_json::from_str(text).ok();
        let Some(mut payload) = payload.filter(|p| p.contains_key("success")) else {
            // Something in front of the API answered: a proxy, a load
            // balancer, an error page. Reported with the status so callers
            // can still branch on the code.
            let mut detail = Map::new();
            detail.insert("status_code".to_owned(), json!(status));
            return Err(Error::new(
                "INTERNAL",
                format!("Non-JSON response from the API (HTTP {status})"),
            )
            .with_detail(detail)
            .with_status(status)
            .with_retry_after(retry_after));
        };

        if payload.get("success").and_then(Value::as_bool) == Some(true) {
            return Ok(payload.remove("data").unwrap_or(Value::Null));
        }
        let error = payload.remove("error").unwrap_or(Value::Null);
        let code = error
            .get("code")
            .and_then(Value::as_str)
            .unwrap_or("INTERNAL");
        let message = error
            .get("message")
            .and_then(Value::as_str)
            .unwrap_or("Unknown error");
        let detail = error
            .get("detail")
            .and_then(Value::as_object)
            .cloned()
            .unwrap_or_default();
        let mut err = Error::new(code, message)
            .with_detail(detail)
            .with_status(status)
            .with_retry_after(retry_after);
        err.from_envelope = true;
        Err(err)
    }

    async fn post(&self, path: &str, body: Map<String, Value>, repeat: Repeat) -> Result<Value> {
        self.request(Method::POST, path, &[], Body::Json(body), repeat)
            .await
    }

    async fn get(&self, path: &str, query: &[(&str, String)]) -> Result<Value> {
        self.request(Method::GET, path, query, Body::None, Repeat::Safe)
            .await
    }

    async fn delete(&self, path: &str) -> Result<Value> {
        self.request(Method::DELETE, path, &[], Body::None, Repeat::Safe)
            .await
    }

    async fn post_with(
        &self,
        path: &str,
        key: &str,
        value: Value,
        options: Option<Value>,
        repeat: Repeat,
    ) -> Result<Value> {
        let mut body = Map::new();
        body.insert(key.to_owned(), value);
        let body = with_options(body, options)?;
        self.post(path, body, repeat).await
    }

    async fn pages(&self, path: String, cursor: Option<&str>, limit: u32) -> Result<CrawlPage> {
        let mut query = vec![("limit", limit.to_string())];
        if let Some(cursor) = cursor.filter(|c| !c.is_empty()) {
            query.push(("cursor", cursor.to_owned()));
        }
        let data = self.get(&path, &query).await?;
        let documents = list_at(&data, "pages")
            .into_iter()
            .map(Document::from_value)
            .collect();
        Ok(CrawlPage {
            documents,
            next_cursor: next_cursor(data.get("next")),
        })
    }

    // -- pages ---------------------------------------------------------------

    /// Fetches and extracts one URL. `POST /v1/scrape`.
    ///
    /// `options` is `None` or a JSON object of the API's own keys, such as
    /// `json!({"formats": ["markdown"], "onlyMainContent": true})`.
    pub async fn scrape(&self, url: &str, options: impl Into<Option<Value>>) -> Result<Document> {
        let data = self
            .post_with(
                "/v1/scrape",
                "url",
                json!(url),
                options.into(),
                Repeat::Safe,
            )
            .await?;
        Ok(Document::from_value(data))
    }

    /// Starts a crawl and returns at once with its job. `POST /v1/crawl`.
    ///
    /// Never retried on a server error: a repeat could start a second crawl.
    pub async fn crawl(&self, url: &str, options: impl Into<Option<Value>>) -> Result<CrawlJob> {
        let data = self
            .post_with(
                "/v1/crawl",
                "url",
                json!(url),
                options.into(),
                Repeat::Unsafe,
            )
            .await?;
        Ok(CrawlJob::from_value(data))
    }

    /// A crawl's progress. `GET /v1/crawl/{id}`.
    pub async fn crawl_status(&self, id: &str) -> Result<CrawlJob> {
        let data = self.get(&format!("/v1/crawl/{}", segment(id)), &[]).await?;
        Ok(CrawlJob::from_value(data))
    }

    /// One page of a crawl's results, plus the cursor for the next.
    /// `GET /v1/crawl/{id}/pages`.
    ///
    /// Results are paginated because a 10,000-page crawl must not arrive as
    /// one JSON body. The API's default `limit` is 50.
    pub async fn crawl_pages(
        &self,
        id: &str,
        cursor: Option<&str>,
        limit: u32,
    ) -> Result<CrawlPage> {
        self.pages(format!("/v1/crawl/{}/pages", segment(id)), cursor, limit)
            .await
    }

    /// The pages a crawl could not fetch, with their signals.
    /// `GET /v1/crawl/{id}/errors`.
    pub async fn crawl_errors(&self, id: &str) -> Result<Vec<Value>> {
        let data = self
            .get(&format!("/v1/crawl/{}/errors", segment(id)), &[])
            .await?;
        Ok(list_at(&data, "errors"))
    }

    /// Stops a crawl. `DELETE /v1/crawl/{id}`.
    pub async fn cancel_crawl(&self, id: &str) -> Result<CrawlJob> {
        let data = self.delete(&format!("/v1/crawl/{}", segment(id))).await?;
        Ok(CrawlJob::from_value(data))
    }

    /// Starts a crawl, waits until it finishes, then returns every page.
    ///
    /// Convenience only. For anything large, start the crawl and read pages
    /// as they arrive rather than holding the whole result in memory. Fails
    /// with `TIMEOUT` when the crawl is still running after `max_wait`.
    pub async fn crawl_and_wait(
        &self,
        url: &str,
        options: impl Into<Option<Value>>,
        wait: WaitOptions,
    ) -> Result<Vec<Document>> {
        let job = self.crawl(url, options).await?;
        let deadline = Instant::now() + wait.max_wait;
        loop {
            if Instant::now() >= deadline {
                return Err(Error::new(
                    "TIMEOUT",
                    format!(
                        "Crawl {} did not finish within {}s",
                        job.id,
                        format_secs(wait.max_wait)
                    ),
                ));
            }
            if self.crawl_status(&job.id).await?.finished() {
                break;
            }
            tokio::time::sleep(wait.poll_interval).await;
        }

        let mut documents = Vec::new();
        let mut cursor: Option<String> = None;
        loop {
            let page = self.crawl_pages(&job.id, cursor.as_deref(), 50).await?;
            documents.extend(page.documents);
            match page.next_cursor {
                Some(next) => cursor = Some(next),
                None => return Ok(documents),
            }
        }
    }

    /// Scrapes many URLs as one job. `POST /v1/batch/scrape`.
    ///
    /// Never retried on a server error: a repeat could start a second job.
    pub async fn batch_scrape<I, S>(
        &self,
        urls: I,
        options: impl Into<Option<Value>>,
    ) -> Result<CrawlJob>
    where
        I: IntoIterator<Item = S>,
        S: Into<String>,
    {
        let urls: Vec<String> = urls.into_iter().map(Into::into).collect();
        let data = self
            .post_with(
                "/v1/batch/scrape",
                "urls",
                json!(urls),
                options.into(),
                Repeat::Unsafe,
            )
            .await?;
        Ok(CrawlJob::from_value(data))
    }

    /// A batch's progress. `GET /v1/batch/{id}`.
    pub async fn batch_status(&self, id: &str) -> Result<CrawlJob> {
        let data = self.get(&format!("/v1/batch/{}", segment(id)), &[]).await?;
        Ok(CrawlJob::from_value(data))
    }

    /// One page of a batch's results. `GET /v1/batch/{id}/pages`.
    pub async fn batch_pages(
        &self,
        id: &str,
        cursor: Option<&str>,
        limit: u32,
    ) -> Result<CrawlPage> {
        self.pages(format!("/v1/batch/{}/pages", segment(id)), cursor, limit)
            .await
    }

    /// Discovers URLs on a site without fetching page bodies. Fast and cheap.
    /// `POST /v1/map`.
    pub async fn map(&self, url: &str, options: impl Into<Option<Value>>) -> Result<Vec<MapLink>> {
        let data = self
            .post_with("/v1/map", "url", json!(url), options.into(), Repeat::Safe)
            .await?;
        Ok(list_at(&data, "links")
            .into_iter()
            .map(MapLink::from_value)
            .collect())
    }

    /// Searches the web. `POST /v1/search`.
    pub async fn search(&self, query: &str, options: impl Into<Option<Value>>) -> Result<Value> {
        self.post_with(
            "/v1/search",
            "query",
            json!(query),
            options.into(),
            Repeat::Safe,
        )
        .await
    }

    // -- structured ------------------------------------------------------------

    /// Schema-constrained extraction across one or more URLs.
    /// `POST /v1/extract`.
    ///
    /// Returns one `{url, data, confidence, error}` row per URL. Output is
    /// validated before it is returned, so a row with an `error` means the
    /// page lacked the fields, not that the request should be retried.
    pub async fn extract(&self, request: ExtractRequest) -> Result<Vec<Value>> {
        let ExtractRequest {
            urls,
            schema,
            template,
            prompt,
            options,
        } = request;
        if schema.is_some() == template.is_some() {
            return Err(Error::invalid(
                "give either schema or template, not both and not neither: a template IS a schema",
            ));
        }
        let mut body = Map::new();
        body.insert("urls".to_owned(), json!(urls));
        let mut body = with_options(body, options)?;
        if let Some(schema) = schema {
            body.insert("schema".to_owned(), schema);
        }
        if let Some(template) = template {
            body.insert("template".to_owned(), json!(template));
        }
        if let Some(prompt) = prompt.filter(|p| !p.is_empty()) {
            body.insert("prompt".to_owned(), json!(prompt));
        }
        let data = self.post("/v1/extract", body, Repeat::Safe).await?;
        Ok(match data {
            Value::Array(rows) => rows,
            Value::Null => Vec::new(),
            other => vec![other],
        })
    }

    /// The named templates this deployment offers, with their fields.
    /// `GET /v1/templates`.
    pub async fn templates(&self) -> Result<Vec<Value>> {
        let data = self.get("/v1/templates", &[]).await?;
        Ok(list_at(&data, "templates"))
    }

    /// Turns a document into markdown: PDF, DOCX, HTML, TXT or Markdown.
    ///
    /// A URL is fetched by the engine (`POST /v1/scrape` with the PDF parser)
    /// and answered in the same shape as an upload:
    /// `{markdown, url, kind, metadata, cost}`. A path or content is uploaded
    /// to `POST /v1/parse` as one multipart `file` part.
    pub async fn parse(&self, input: ParseInput) -> Result<Value> {
        let (name, bytes) = match input {
            ParseInput::Url(url) => return self.parse_url(&url).await,
            ParseInput::Path(path) => {
                if path.as_os_str().is_empty() {
                    return Err(Error::invalid(
                        "parse takes exactly one of url, path or content",
                    ));
                }
                let bytes = std::fs::read(&path).map_err(|e| {
                    Error::invalid(format!("Could not read {}: {e}", path.display()))
                })?;
                let name = Path::new(&path)
                    .file_name()
                    .map(|n| n.to_string_lossy().into_owned())
                    .unwrap_or_else(|| "document".to_owned());
                (name, bytes)
            }
            ParseInput::Content { bytes, filename } => {
                (filename.unwrap_or_else(|| "document".to_owned()), bytes)
            }
        };
        self.request(
            Method::POST,
            "/v1/parse",
            &[],
            Body::File { name, bytes },
            Repeat::Safe,
        )
        .await
    }

    async fn parse_url(&self, url: &str) -> Result<Value> {
        if url.trim().is_empty() {
            return Err(Error::invalid(
                "parse takes exactly one of url, path or content",
            ));
        }
        let without_query = url.split(['?', '#']).next().unwrap_or(url);
        if without_query.to_ascii_lowercase().ends_with(".docx") {
            return Err(Error::invalid(
                "A Word document is read from a file, not a URL: download it and pass a path.",
            ));
        }
        let mut body = Map::new();
        body.insert("url".to_owned(), json!(url));
        body.insert("formats".to_owned(), json!(["markdown"]));
        body.insert("parsers".to_owned(), json!(["pdf"]));
        let data = self.post("/v1/scrape", body, Repeat::Safe).await?;

        let metadata = data
            .get("metadata")
            .and_then(Value::as_object)
            .cloned()
            .unwrap_or_default();
        let source = ["sourceURL", "url"]
            .iter()
            .find_map(|k| {
                metadata
                    .get(*k)
                    .and_then(Value::as_str)
                    .filter(|s| !s.is_empty())
            })
            .unwrap_or(url)
            .to_owned();
        Ok(json!({
            "markdown": data.get("markdown").and_then(Value::as_str).unwrap_or(""),
            "url": source,
            "kind": "url",
            "metadata": metadata,
            "cost": data.get("cost").cloned().unwrap_or(Value::Null),
        }))
    }

    // -- platforms -------------------------------------------------------------

    /// A store's whole catalog from its own platform endpoint: Shopify,
    /// WooCommerce, Squarespace, Magento. `POST /v1/products`.
    pub async fn products(&self, url: &str, options: impl Into<Option<Value>>) -> Result<Value> {
        self.post_with(
            "/v1/products",
            "url",
            json!(url),
            options.into(),
            Repeat::Safe,
        )
        .await
    }

    /// A site's posts from its API (WordPress, Substack, Squarespace,
    /// Discourse) or its RSS/Atom feed. `POST /v1/posts`.
    pub async fn posts(&self, url: &str, options: impl Into<Option<Value>>) -> Result<Value> {
        self.post_with("/v1/posts", "url", json!(url), options.into(), Repeat::Safe)
            .await
    }

    // -- company and domain ----------------------------------------------------

    /// What a company's own site says about itself: firmographics plus,
    /// unless `contacts` is false, the contacts it publishes.
    /// `POST /v1/company`.
    pub async fn company(&self, url: &str, options: impl Into<Option<Value>>) -> Result<Value> {
        self.post_with(
            "/v1/company",
            "url",
            json!(url),
            options.into(),
            Repeat::Safe,
        )
        .await
    }

    /// Registration, DNS and backlinks for a domain. `POST /v1/domain`.
    pub async fn domain(&self, domain: &str, options: impl Into<Option<Value>>) -> Result<Value> {
        self.post_with(
            "/v1/domain",
            "domain",
            json!(domain),
            options.into(),
            Repeat::Safe,
        )
        .await
    }

    /// A buyer's report on a domain. `POST /v1/domain/report`.
    ///
    /// Hosted API only: a self-hosted engine has `/v1/domain` but not this.
    pub async fn domain_report(
        &self,
        domain: &str,
        options: impl Into<Option<Value>>,
    ) -> Result<Value> {
        self.post_with(
            "/v1/domain/report",
            "domain",
            json!(domain),
            options.into(),
            Repeat::Safe,
        )
        .await
    }

    /// Availability for a list of names, up to 500. `POST /v1/domain/screen`.
    ///
    /// Hosted API only.
    pub async fn domain_screen<I, S>(
        &self,
        domains: I,
        options: impl Into<Option<Value>>,
    ) -> Result<Value>
    where
        I: IntoIterator<Item = S>,
        S: Into<String>,
    {
        let domains: Vec<String> = domains.into_iter().map(Into::into).collect();
        self.post_with(
            "/v1/domain/screen",
            "domains",
            json!(domains),
            options.into(),
            Repeat::Safe,
        )
        .await
    }

    /// Reads a report's pending archive snapshots.
    /// `POST /v1/domain/history/snapshots`.
    ///
    /// Hosted API only.
    pub async fn domain_snapshots(
        &self,
        domain: &str,
        options: impl Into<Option<Value>>,
    ) -> Result<Value> {
        self.post_with(
            "/v1/domain/history/snapshots",
            "domain",
            json!(domain),
            options.into(),
            Repeat::Safe,
        )
        .await
    }

    // -- monitors --------------------------------------------------------------

    /// Watches one page or several for changes. `POST /v1/monitor`.
    ///
    /// Options include `intervalMinutes` (at least 5, default 60), `goal`
    /// and `webhook`. Never retried on a server error: a repeat could create
    /// a duplicate monitor.
    pub async fn create_monitor(
        &self,
        name: &str,
        urls: impl Into<MonitorUrls>,
        options: impl Into<Option<Value>>,
    ) -> Result<Value> {
        let mut body = Map::new();
        body.insert("name".to_owned(), json!(name));
        let mut body = with_options(body, options.into())?;
        match urls.into() {
            MonitorUrls::One(url) => body.insert("url".to_owned(), json!(url)),
            MonitorUrls::Many(urls) => body.insert("urls".to_owned(), json!(urls)),
        };
        self.post("/v1/monitor", body, Repeat::Unsafe).await
    }

    /// This key's monitors. `GET /v1/monitor`.
    pub async fn monitors(&self) -> Result<Vec<Value>> {
        let data = self.get("/v1/monitor", &[]).await?;
        Ok(list_at(&data, "monitors"))
    }

    /// One monitor, with its latest check. `GET /v1/monitor/{id}`.
    pub async fn monitor(&self, id: &str) -> Result<Value> {
        self.get(&format!("/v1/monitor/{}", segment(id)), &[]).await
    }

    /// Deletes a monitor and its checks. `DELETE /v1/monitor/{id}`.
    pub async fn delete_monitor(&self, id: &str) -> Result<()> {
        self.delete(&format!("/v1/monitor/{}", segment(id))).await?;
        Ok(())
    }

    /// Runs a check now and returns it. `POST /v1/monitor/{id}/run`.
    pub async fn run_monitor(&self, id: &str) -> Result<Value> {
        self.post(
            &format!("/v1/monitor/{}/run", segment(id)),
            Map::new(),
            Repeat::Unsafe,
        )
        .await
    }

    /// A monitor's recent checks, newest first. The API's default `limit`
    /// is 20. `GET /v1/monitor/{id}/checks`.
    pub async fn monitor_checks(&self, id: &str, limit: u32) -> Result<Vec<Value>> {
        let data = self
            .get(
                &format!("/v1/monitor/{}/checks", segment(id)),
                &[("limit", limit.to_string())],
            )
            .await?;
        Ok(list_at(&data, "checks"))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ids_are_escaped_as_one_segment() {
        assert_eq!(segment("crawl_01J8Z"), "crawl_01J8Z");
        assert_eq!(segment("a/b c"), "a%2Fb%20c");
    }

    #[test]
    fn backoff_doubles_and_caps() {
        let first = backoff(0).as_secs_f64();
        assert!((0.5..=0.625).contains(&first), "{first}");
        let later = backoff(10).as_secs_f64();
        assert!((8.0..=10.0).contains(&later), "{later}");
    }

    #[test]
    fn seconds_print_without_noise() {
        assert_eq!(format_secs(Duration::from_secs(120)), "120");
        assert_eq!(format_secs(Duration::from_millis(1500)), "1.5");
    }

    #[test]
    fn next_cursor_is_decoded() {
        let next = json!("https://api.example.com/v1/crawl/x/pages?cursor=ab%2Bc%3D&limit=50");
        assert_eq!(next_cursor(Some(&next)).as_deref(), Some("ab+c="));
        assert_eq!(next_cursor(None), None);
        assert_eq!(next_cursor(Some(&Value::Null)), None);
    }
}
