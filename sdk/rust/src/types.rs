//! Typed views of the API's answers. Each keeps the payload it came from in
//! `raw`, because the typed fields are a curated view: anything the API adds
//! later, and anything a caller wants to dump verbatim, would otherwise be
//! lost the moment it is parsed.

use std::path::PathBuf;
use std::time::Duration;

use serde_json::{Map, Value};

fn string_at(map: &Map<String, Value>, key: &str) -> Option<String> {
    map.get(key).and_then(Value::as_str).map(str::to_owned)
}

fn u64_at(map: &Map<String, Value>, key: &str) -> u64 {
    match map.get(key) {
        Some(Value::Number(n)) => n
            .as_u64()
            .or_else(|| n.as_f64().filter(|f| *f >= 0.0).map(|f| f as u64))
            .unwrap_or(0),
        _ => 0,
    }
}

fn bool_at(map: &Map<String, Value>, key: &str) -> bool {
    map.get(key).and_then(Value::as_bool).unwrap_or(false)
}

fn object_at(value: &Value, key: &str) -> Map<String, Value> {
    value
        .get(key)
        .and_then(Value::as_object)
        .cloned()
        .unwrap_or_default()
}

fn strings(value: Option<&Value>) -> Vec<String> {
    value
        .and_then(Value::as_array)
        .map(|items| {
            items
                .iter()
                .filter_map(|v| v.as_str().map(str::to_owned))
                .collect()
        })
        .unwrap_or_default()
}

/// What a request actually cost. Failed requests carry no cost.
#[derive(Debug, Clone, Default, PartialEq)]
#[non_exhaustive]
pub struct Cost {
    /// The tier that answered.
    pub tier: Option<String>,
    /// Every tier tried, in order.
    pub tiers_attempted: Vec<String>,
    /// Whether a proxy carried the request.
    pub proxy_used: bool,
    /// The kind of proxy, when one was used.
    pub proxy_type: Option<String>,
    /// Bytes that went through a proxy.
    pub proxy_bytes: u64,
    /// Milliseconds a real browser spent on the page.
    pub browser_ms: u64,
    /// How the content was extracted.
    pub extraction_path: Option<String>,
    /// Whether the answer came from cache.
    pub cached: bool,
}

impl Cost {
    /// Reads the API's snake_case cost object. Missing keys become
    /// `None`, `0`, `false` or empty.
    pub fn from_value(value: &Value) -> Cost {
        let empty = Map::new();
        let map = value.as_object().unwrap_or(&empty);
        Cost {
            tier: string_at(map, "tier"),
            tiers_attempted: strings(map.get("tiers_attempted")),
            proxy_used: bool_at(map, "proxy_used"),
            proxy_type: string_at(map, "proxy_type"),
            proxy_bytes: u64_at(map, "proxy_bytes"),
            browser_ms: u64_at(map, "browser_ms"),
            extraction_path: string_at(map, "extraction_path"),
            cached: bool_at(map, "cached"),
        }
    }
}

/// A fetched, extracted page: a scrape answer or one row of a crawl.
#[derive(Debug, Clone, Default, PartialEq)]
#[non_exhaustive]
pub struct Document {
    /// The page as markdown, when that format was asked for.
    pub markdown: Option<String>,
    /// Cleaned HTML, when asked for.
    pub html: Option<String>,
    /// The HTML exactly as served, when asked for.
    pub raw_html: Option<String>,
    /// Links found on the page. Empty when not asked for.
    pub links: Vec<String>,
    /// Structured fields, when a `json` format was asked for.
    pub json: Option<Value>,
    /// Everything known about the page: `url`, `sourceURL`, `title`,
    /// `pageType`, `wordCount`, `extractionConfidence` and more.
    pub metadata: Map<String, Value>,
    /// What producing it cost.
    pub cost: Cost,
    /// The payload exactly as it arrived.
    pub raw: Value,
}

impl Document {
    /// Builds a document from a scrape payload or a crawl page row.
    pub fn from_value(value: Value) -> Document {
        let get_string = |key: &str| value.get(key).and_then(Value::as_str).map(str::to_owned);
        Document {
            markdown: get_string("markdown"),
            html: get_string("html"),
            raw_html: get_string("rawHtml"),
            links: strings(value.get("links")),
            json: value.get("json").filter(|v| !v.is_null()).cloned(),
            metadata: object_at(&value, "metadata"),
            cost: Cost::from_value(value.get("cost").unwrap_or(&Value::Null)),
            raw: value,
        }
    }

    /// `metadata.title`.
    pub fn title(&self) -> Option<&str> {
        self.metadata.get("title").and_then(Value::as_str)
    }

    /// `metadata.url`.
    pub fn url(&self) -> Option<&str> {
        self.metadata.get("url").and_then(Value::as_str)
    }

    /// `metadata.pageType`, or `"unknown"`.
    pub fn page_type(&self) -> &str {
        self.metadata
            .get("pageType")
            .and_then(Value::as_str)
            .unwrap_or("unknown")
    }

    /// `metadata.wordCount`, or 0.
    pub fn word_count(&self) -> u64 {
        u64_at(&self.metadata, "wordCount")
    }

    /// 0 to 1. Treat anything below 0.5 as suspect and cross-check it.
    pub fn extraction_confidence(&self) -> f64 {
        self.metadata
            .get("extractionConfidence")
            .and_then(Value::as_f64)
            .unwrap_or(0.0)
    }

    /// True when [`extraction_confidence`](Self::extraction_confidence) is
    /// below 0.5.
    pub fn is_suspect(&self) -> bool {
        self.extraction_confidence() < 0.5
    }
}

/// A crawl or batch job.
#[derive(Debug, Clone, Default, PartialEq)]
#[non_exhaustive]
pub struct CrawlJob {
    /// The job id.
    pub id: String,
    /// `scraping`, `completed`, `failed`, `cancelled` and so on.
    pub status: String,
    /// Pages the job expects to fetch.
    pub total: u64,
    /// Pages fetched.
    pub completed: u64,
    /// Pages that failed.
    pub failed: u64,
    /// The cost so far.
    pub cost: Map<String, Value>,
    /// The payload exactly as it arrived.
    pub raw: Value,
}

impl CrawlJob {
    /// Builds a job from a crawl or batch payload.
    pub fn from_value(value: Value) -> CrawlJob {
        let empty = Map::new();
        let map = value.as_object().unwrap_or(&empty);
        CrawlJob {
            id: string_at(map, "id").unwrap_or_default(),
            status: string_at(map, "status").unwrap_or_default(),
            total: u64_at(map, "total"),
            completed: u64_at(map, "completed"),
            failed: u64_at(map, "failed"),
            cost: object_at(&value, "cost"),
            raw: value,
        }
    }

    /// True once the job has stopped: completed, failed or cancelled.
    pub fn finished(&self) -> bool {
        matches!(self.status.as_str(), "completed" | "failed" | "cancelled")
    }
}

/// One URL found by [`Client::map`](crate::Client::map).
#[derive(Debug, Clone, Default, PartialEq)]
#[non_exhaustive]
pub struct MapLink {
    /// The URL.
    pub url: String,
    /// Its title, when known.
    pub title: Option<String>,
    /// Where it was found: `sitemap`, `crawl` or `robots`.
    pub source: Option<String>,
    /// The link exactly as it arrived.
    pub raw: Value,
}

impl MapLink {
    /// Builds a link from a map row. A bare string is read as the URL.
    pub fn from_value(value: Value) -> MapLink {
        if let Some(url) = value.as_str() {
            return MapLink {
                url: url.to_owned(),
                title: None,
                source: None,
                raw: value,
            };
        }
        let empty = Map::new();
        let map = value.as_object().unwrap_or(&empty);
        MapLink {
            url: string_at(map, "url").unwrap_or_default(),
            title: string_at(map, "title"),
            source: string_at(map, "source"),
            raw: value,
        }
    }
}

/// One page of a crawl's or batch's results.
#[derive(Debug, Clone, Default, PartialEq)]
#[non_exhaustive]
pub struct CrawlPage {
    /// The documents on this page.
    pub documents: Vec<Document>,
    /// The cursor for the next page, or `None` on the last one.
    pub next_cursor: Option<String>,
}

/// How long [`Client::crawl_and_wait`](crate::Client::crawl_and_wait) polls.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct WaitOptions {
    /// Time between status checks. Default 3 seconds.
    pub poll_interval: Duration,
    /// Give up after this long with a `TIMEOUT` error. Default 900 seconds.
    pub max_wait: Duration,
}

impl Default for WaitOptions {
    fn default() -> Self {
        WaitOptions {
            poll_interval: Duration::from_secs(3),
            max_wait: Duration::from_secs(900),
        }
    }
}

/// A request to [`Client::extract`](crate::Client::extract).
///
/// Give a `schema` **or** a `template`, never both: a template is a schema.
/// Both, or neither, fails with `INVALID_REQUEST` before anything is sent.
///
/// ```
/// use serde_json::json;
/// use snoopscan::ExtractRequest;
///
/// let by_template = ExtractRequest::template(["https://shop.example/p/1"], "product");
/// let by_schema = ExtractRequest::schema(
///     ["https://example.com/"],
///     json!({"type": "object", "properties": {"title": {"type": "string"}}}),
/// )
/// .prompt("The page's main heading");
/// # let _ = (by_template, by_schema);
/// ```
#[derive(Debug, Clone, Default, PartialEq)]
pub struct ExtractRequest {
    /// The pages to extract from.
    pub urls: Vec<String>,
    /// Your own JSON Schema.
    pub schema: Option<Value>,
    /// A named template: `product`, `article`, `jobPosting` and the rest.
    pub template: Option<String>,
    /// Guidance for the model, when one is called.
    pub prompt: Option<String>,
    /// Extra body keys, such as `scrapeOptions`. Must be a JSON object.
    pub options: Option<Value>,
}

impl ExtractRequest {
    /// Extract with your own JSON Schema.
    pub fn schema<I, S>(urls: I, schema: Value) -> Self
    where
        I: IntoIterator<Item = S>,
        S: Into<String>,
    {
        ExtractRequest {
            urls: urls.into_iter().map(Into::into).collect(),
            schema: Some(schema),
            ..Default::default()
        }
    }

    /// Extract with a named template.
    pub fn template<I, S>(urls: I, template: impl Into<String>) -> Self
    where
        I: IntoIterator<Item = S>,
        S: Into<String>,
    {
        ExtractRequest {
            urls: urls.into_iter().map(Into::into).collect(),
            template: Some(template.into()),
            ..Default::default()
        }
    }

    /// Adds a prompt.
    pub fn prompt(mut self, prompt: impl Into<String>) -> Self {
        self.prompt = Some(prompt.into());
        self
    }

    /// Adds extra body keys. Must be a JSON object.
    pub fn options(mut self, options: Value) -> Self {
        self.options = Some(options);
        self
    }
}

/// What [`Client::parse`](crate::Client::parse) reads.
#[derive(Debug, Clone, PartialEq)]
pub enum ParseInput {
    /// A document on the web. The engine fetches it and reads PDFs, HTML and
    /// text. A `.docx` URL is refused: download it and pass a path.
    Url(String),
    /// A file on disk, uploaded as it is (binary-safe).
    Path(PathBuf),
    /// A document already in memory. `filename` says what kind it is;
    /// without one it is sent as `document`.
    Content {
        /// The document's bytes.
        bytes: Vec<u8>,
        /// The name to upload it under, such as `report.pdf`.
        filename: Option<String>,
    },
}

impl ParseInput {
    /// Text already in memory, uploaded as `document.txt`.
    pub fn text(text: impl Into<String>) -> Self {
        ParseInput::Content {
            bytes: text.into().into_bytes(),
            filename: Some("document.txt".to_owned()),
        }
    }

    /// Bytes already in memory, uploaded under `filename`.
    pub fn bytes(bytes: impl Into<Vec<u8>>, filename: impl Into<String>) -> Self {
        ParseInput::Content {
            bytes: bytes.into(),
            filename: Some(filename.into()),
        }
    }
}

/// The page or pages a monitor watches.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum MonitorUrls {
    /// One page, sent as `url`.
    One(String),
    /// Several pages, sent as `urls`.
    Many(Vec<String>),
}

impl From<&str> for MonitorUrls {
    fn from(url: &str) -> Self {
        MonitorUrls::One(url.to_owned())
    }
}

impl From<String> for MonitorUrls {
    fn from(url: String) -> Self {
        MonitorUrls::One(url)
    }
}

impl From<Vec<String>> for MonitorUrls {
    fn from(urls: Vec<String>) -> Self {
        MonitorUrls::Many(urls)
    }
}

impl From<Vec<&str>> for MonitorUrls {
    fn from(urls: Vec<&str>) -> Self {
        MonitorUrls::Many(urls.into_iter().map(str::to_owned).collect())
    }
}

impl<const N: usize> From<[&str; N]> for MonitorUrls {
    fn from(urls: [&str; N]) -> Self {
        MonitorUrls::Many(urls.iter().map(|u| (*u).to_owned()).collect())
    }
}
