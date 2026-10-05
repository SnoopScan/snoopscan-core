//! Every call against a mocked HTTP server. No live network.

use std::time::Duration;

use mockito::{Matcher, Server, ServerGuard};
use snoopscan::{http_timeout_for, json, Client, ExtractRequest, ParseInput, Value, WaitOptions};

const KEY: &str = "sk_test_123";

fn client(server: &ServerGuard) -> Client {
    client_with_retries(server, 2)
}

fn client_with_retries(server: &ServerGuard, retries: u32) -> Client {
    Client::builder()
        .api_key(KEY)
        .base_url(server.url())
        .max_retries(retries)
        .build()
        .expect("client")
}

fn ok(data: Value) -> String {
    json!({"success": true, "data": data}).to_string()
}

fn fail(code: &str, message: &str, detail: Value) -> String {
    json!({"success": false, "error": {"code": code, "message": message, "detail": detail}})
        .to_string()
}

// 1
#[tokio::test]
async fn scrape_posts_the_body_and_parses_a_document() {
    let mut server = Server::new_async().await;
    let mock = server
        .mock("POST", "/v1/scrape")
        .match_header("authorization", format!("Bearer {KEY}").as_str())
        .match_header("user-agent", "snoopscan-rust/0.1.0")
        .match_header("accept", "application/json")
        .match_header("content-type", "application/json")
        .match_body(Matcher::Json(json!({
            "url": "https://example.com/",
            "formats": ["markdown"],
            "onlyMainContent": true
        })))
        .with_status(200)
        .with_body(ok(json!({
            "markdown": "# Hello",
            "links": ["https://example.com/a"],
            "metadata": {
                "title": "Hello",
                "url": "https://example.com/",
                "pageType": "article",
                "wordCount": 12,
                "extractionConfidence": 0.3
            },
            "cost": {"tier": "http", "tiers_attempted": ["http"], "proxy_bytes": 0},
            "somethingNew": {"kept": true}
        })))
        .create_async()
        .await;

    let page = client(&server)
        .scrape(
            "https://example.com/",
            json!({"formats": ["markdown"], "onlyMainContent": true}),
        )
        .await
        .expect("scrape");

    mock.assert_async().await;
    assert_eq!(page.markdown.as_deref(), Some("# Hello"));
    assert_eq!(page.title(), Some("Hello"));
    assert_eq!(page.url(), Some("https://example.com/"));
    assert_eq!(page.page_type(), "article");
    assert_eq!(page.word_count(), 12);
    assert!(page.is_suspect());
    assert_eq!(page.cost.tier.as_deref(), Some("http"));
    assert_eq!(page.cost.tiers_attempted, vec!["http".to_owned()]);
    assert!(!page.cost.cached);
    assert_eq!(page.links, vec!["https://example.com/a".to_owned()]);
    assert_eq!(page.raw["somethingNew"]["kept"], json!(true));
}

#[tokio::test]
async fn a_document_without_metadata_has_safe_defaults() {
    let mut server = Server::new_async().await;
    server
        .mock("POST", "/v1/scrape")
        .with_body(ok(json!({})))
        .create_async()
        .await;
    let page = client(&server)
        .scrape("https://x.test/", None)
        .await
        .unwrap();
    assert_eq!(page.title(), None);
    assert_eq!(page.page_type(), "unknown");
    assert_eq!(page.word_count(), 0);
    assert_eq!(page.extraction_confidence(), 0.0);
    assert!(page.is_suspect());
    assert_eq!(page.cost.tier, None);
    assert!(page.links.is_empty());
}

#[tokio::test]
async fn options_that_are_not_an_object_are_refused_before_sending() {
    let mut server = Server::new_async().await;
    let mock = server
        .mock("POST", "/v1/scrape")
        .expect(0)
        .create_async()
        .await;
    let err = client(&server)
        .scrape("https://x.test/", json!(["markdown"]))
        .await
        .unwrap_err();
    assert_eq!(err.code(), "INVALID_REQUEST");
    mock.assert_async().await;
}

// 2
#[tokio::test]
async fn an_error_envelope_becomes_an_error_with_everything_on_it() {
    let mut server = Server::new_async().await;
    let mock = server
        .mock("POST", "/v1/scrape")
        .with_status(502)
        .with_body(fail(
            "BLOCKED",
            "Target returned a challenge page at all attempted tiers",
            json!({"final_signal": "challenge_page"}),
        ))
        .expect(1)
        .create_async()
        .await;

    let err = client(&server)
        .scrape("https://x.test/", None)
        .await
        .unwrap_err();

    // 6: BLOCKED is the engine's answer, never retried.
    mock.assert_async().await;
    assert_eq!(err.code(), "BLOCKED");
    assert_eq!(
        err.message(),
        "Target returned a challenge page at all attempted tiers"
    );
    assert_eq!(err.detail()["final_signal"], json!("challenge_page"));
    assert_eq!(err.status(), Some(502));
    assert!(err.is_blocked());
    assert!(!err.is_target_error());
    assert!(!err.is_rate_limited());
    assert_eq!(
        err.to_string(),
        "BLOCKED: Target returned a challenge page at all attempted tiers"
    );
}

#[tokio::test]
async fn target_error_and_missing_detail() {
    let mut server = Server::new_async().await;
    server
        .mock("POST", "/v1/scrape")
        .with_status(502)
        .with_body(
            json!({"success": false, "error": {"code": "TARGET_ERROR", "message": "404"}})
                .to_string(),
        )
        .create_async()
        .await;
    let err = client(&server)
        .scrape("https://x.test/", None)
        .await
        .unwrap_err();
    assert!(err.is_target_error());
    assert!(err.detail().is_empty());
}

// 3
#[tokio::test]
async fn a_non_json_502_is_internal_and_a_crawl_is_not_retried() {
    let mut server = Server::new_async().await;
    let mock = server
        .mock("POST", "/v1/crawl")
        .with_status(502)
        .with_header("content-type", "text/html")
        .with_body("<html>Bad Gateway</html>")
        .expect(1)
        .create_async()
        .await;

    let err = client(&server)
        .crawl("https://x.test/", None)
        .await
        .unwrap_err();

    mock.assert_async().await;
    assert_eq!(err.code(), "INTERNAL");
    assert_eq!(err.message(), "Non-JSON response from the API (HTTP 502)");
    assert_eq!(err.detail()["status_code"], json!(502));
    assert_eq!(err.status(), Some(502));
}

#[tokio::test]
async fn json_without_success_is_internal_too() {
    let mut server = Server::new_async().await;
    server
        .mock("POST", "/v1/crawl")
        .with_status(200)
        .with_body(r#"{"hello": "world"}"#)
        .create_async()
        .await;
    let err = client(&server)
        .crawl("https://x.test/", None)
        .await
        .unwrap_err();
    assert_eq!(err.code(), "INTERNAL");
    assert_eq!(err.detail()["status_code"], json!(200));
}

// 4
#[tokio::test]
async fn a_429_with_retry_after_is_retried_then_succeeds() {
    let mut server = Server::new_async().await;
    let limited = server
        .mock("POST", "/v1/crawl")
        .with_status(429)
        .with_header("retry-after", "0")
        .with_body(fail("RATE_LIMITED", "Slow down", json!({})))
        .expect(1)
        .create_async()
        .await;
    let accepted = server
        .mock("POST", "/v1/crawl")
        .with_status(200)
        .with_body(ok(json!({"id": "job1", "status": "scraping"})))
        .expect(1)
        .create_async()
        .await;

    // A crawl (a create) is still retried on 429: nothing ran.
    let job = client(&server)
        .crawl("https://x.test/", None)
        .await
        .expect("crawl");

    limited.assert_async().await;
    accepted.assert_async().await;
    assert_eq!(job.id, "job1");
    assert!(!job.finished());
}

// 5
#[tokio::test]
async fn a_503_from_a_gateway_on_a_get_is_retried() {
    let mut server = Server::new_async().await;
    let gateway = server
        .mock("GET", "/v1/crawl/job1")
        .with_status(503)
        .with_body("Service Unavailable")
        .expect(1)
        .create_async()
        .await;
    let answer = server
        .mock("GET", "/v1/crawl/job1")
        .with_status(200)
        .with_body(ok(
            json!({"id": "job1", "status": "completed", "total": 3, "completed": 3}),
        ))
        .expect(1)
        .create_async()
        .await;

    let job = client(&server).crawl_status("job1").await.expect("status");

    gateway.assert_async().await;
    answer.assert_async().await;
    assert!(job.finished());
    assert_eq!(job.total, 3);
    assert_eq!(job.completed, 3);
    assert_eq!(job.failed, 0);
}

#[tokio::test]
async fn an_internal_envelope_on_a_read_is_retried() {
    let mut server = Server::new_async().await;
    let first = server
        .mock("POST", "/v1/map")
        .with_status(500)
        .with_body(fail("INTERNAL", "oops", json!({})))
        .expect(1)
        .create_async()
        .await;
    let second = server
        .mock("POST", "/v1/map")
        .with_body(ok(json!({"links": [
            {"url": "https://x.test/pricing", "title": "Pricing", "source": "sitemap"}
        ]})))
        .expect(1)
        .create_async()
        .await;
    let links = client(&server).map("https://x.test/", None).await.unwrap();
    first.assert_async().await;
    second.assert_async().await;
    assert_eq!(links.len(), 1);
    assert_eq!(links[0].url, "https://x.test/pricing");
    assert_eq!(links[0].title.as_deref(), Some("Pricing"));
    assert_eq!(links[0].source.as_deref(), Some("sitemap"));
}

// 7
#[tokio::test]
async fn a_503_on_crawl_is_not_retried() {
    let mut server = Server::new_async().await;
    let mock = server
        .mock("POST", "/v1/crawl")
        .with_status(503)
        .with_body("Service Unavailable")
        .expect(1)
        .create_async()
        .await;
    let err = client(&server)
        .crawl("https://x.test/", None)
        .await
        .unwrap_err();
    mock.assert_async().await;
    assert_eq!(err.status(), Some(503));
}

#[tokio::test]
async fn a_4xx_is_not_retried() {
    let mut server = Server::new_async().await;
    let mock = server
        .mock("GET", "/v1/crawl/nope")
        .with_status(404)
        .with_body(fail("JOB_NOT_FOUND", "Unknown job", json!({})))
        .expect(1)
        .create_async()
        .await;
    let err = client(&server).crawl_status("nope").await.unwrap_err();
    mock.assert_async().await;
    assert_eq!(err.code(), "JOB_NOT_FOUND");
}

// 8
#[tokio::test]
async fn a_429_every_time_gives_up_after_three_attempts() {
    let mut server = Server::new_async().await;
    let mock = server
        .mock("POST", "/v1/scrape")
        .with_status(429)
        .with_header("retry-after", "0")
        .with_body(fail("RATE_LIMITED", "Slow down", json!({})))
        .expect(3)
        .create_async()
        .await;
    let err = client_with_retries(&server, 2)
        .scrape("https://x.test/", None)
        .await
        .unwrap_err();
    mock.assert_async().await;
    assert!(err.is_rate_limited());
    assert_eq!(err.retry_after(), Some(Duration::ZERO));
}

#[tokio::test]
async fn zero_retries_means_one_attempt() {
    let mut server = Server::new_async().await;
    let mock = server
        .mock("POST", "/v1/scrape")
        .with_status(429)
        .with_header("retry-after", "0")
        .with_body(fail("RATE_LIMITED", "Slow down", json!({})))
        .expect(1)
        .create_async()
        .await;
    let err = client_with_retries(&server, 0)
        .scrape("https://x.test/", None)
        .await
        .unwrap_err();
    mock.assert_async().await;
    assert!(err.is_rate_limited());
}

// 9
#[test]
fn the_key_and_base_url_come_from_the_environment() {
    fn env(name: &str) -> Option<String> {
        match name {
            "SNOOPSCAN_API_KEY" => Some("sk_from_env".to_owned()),
            "SNOOPSCAN_BASE_URL" => Some("http://localhost:8099///".to_owned()),
            _ => None,
        }
    }
    let snoop = Client::builder().env_lookup(env).build().expect("client");
    assert_eq!(snoop.base_url(), "http://localhost:8099");
    assert_eq!(snoop.timeout(), Duration::from_secs(120));
    assert_eq!(snoop.max_retries(), 2);
    assert!(!format!("{snoop:?}").contains("sk_from_env"));

    // An explicit value wins over the environment.
    let snoop = Client::builder()
        .env_lookup(env)
        .api_key("sk_explicit")
        .base_url("https://api.example.com/")
        .build()
        .expect("client");
    assert_eq!(snoop.base_url(), "https://api.example.com");
}

#[test]
fn no_key_anywhere_fails_at_construction() {
    fn empty(_: &str) -> Option<String> {
        None
    }
    let err = Client::builder().env_lookup(empty).build().unwrap_err();
    assert_eq!(err.code(), "INVALID_REQUEST");
    assert_eq!(
        err.message(),
        "No API key: pass one or set SNOOPSCAN_API_KEY. Create one at https://snoopscan.com/app/keys"
    );

    let snoop = Client::builder()
        .env_lookup(empty)
        .api_key("sk")
        .build()
        .unwrap();
    assert_eq!(snoop.base_url(), "https://api.snoopscan.com");
}

#[test]
fn client_new_reads_the_real_environment() {
    // The only test that touches the process environment, so nothing races.
    std::env::set_var("SNOOPSCAN_API_KEY", "sk_real_env");
    std::env::set_var("SNOOPSCAN_BASE_URL", "http://127.0.0.1:9/");
    let snoop = Client::new().expect("client");
    assert_eq!(snoop.base_url(), "http://127.0.0.1:9");
    std::env::remove_var("SNOOPSCAN_API_KEY");
    std::env::remove_var("SNOOPSCAN_BASE_URL");
}

// 10
#[tokio::test]
async fn extract_sends_a_template_without_a_schema() {
    let mut server = Server::new_async().await;
    let mock = server
        .mock("POST", "/v1/extract")
        .match_body(Matcher::Json(json!({
            "urls": ["https://shop.example/p/1"],
            "template": "product"
        })))
        .with_body(ok(
            json!([{"url": "https://shop.example/p/1", "data": {"name": "Mug"}}]),
        ))
        .create_async()
        .await;
    let rows = client(&server)
        .extract(ExtractRequest::template(
            ["https://shop.example/p/1"],
            "product",
        ))
        .await
        .unwrap();
    mock.assert_async().await;
    assert_eq!(rows[0]["data"]["name"], json!("Mug"));
}

#[tokio::test]
async fn extract_sends_a_schema_and_a_prompt() {
    let schema = json!({"type": "object", "properties": {"title": {"type": "string"}}});
    let mut server = Server::new_async().await;
    let mock = server
        .mock("POST", "/v1/extract")
        .match_body(Matcher::Json(json!({
            "urls": ["https://x.test/"],
            "schema": schema,
            "prompt": "The main heading",
            "scrapeOptions": {"onlyMainContent": true}
        })))
        .with_body(ok(json!([])))
        .create_async()
        .await;
    let rows = client(&server)
        .extract(
            ExtractRequest::schema(["https://x.test/"], schema.clone())
                .prompt("The main heading")
                .options(json!({"scrapeOptions": {"onlyMainContent": true}})),
        )
        .await
        .unwrap();
    mock.assert_async().await;
    assert!(rows.is_empty());
}

#[tokio::test]
async fn extract_with_both_or_neither_is_refused_before_sending() {
    let mut server = Server::new_async().await;
    let mock = server
        .mock("POST", "/v1/extract")
        .expect(0)
        .create_async()
        .await;
    let snoop = client(&server);

    let both = ExtractRequest {
        template: Some("product".into()),
        ..ExtractRequest::schema(["https://x.test/"], json!({}))
    };
    let neither = ExtractRequest {
        urls: vec!["https://x.test/".into()],
        ..Default::default()
    };
    for request in [both, neither] {
        let err = snoop.extract(request).await.unwrap_err();
        assert_eq!(err.code(), "INVALID_REQUEST");
        assert_eq!(
            err.message(),
            "give either schema or template, not both and not neither: a template IS a schema"
        );
    }
    mock.assert_async().await;
}

#[tokio::test]
async fn templates_are_unwrapped() {
    let mut server = Server::new_async().await;
    server
        .mock("GET", "/v1/templates")
        .with_body(ok(
            json!({"templates": [{"name": "product", "fields": ["name"]}]}),
        ))
        .create_async()
        .await;
    let templates = client(&server).templates().await.unwrap();
    assert_eq!(templates[0]["name"], json!("product"));
}

// 11
#[tokio::test]
async fn crawl_and_wait_polls_then_reads_every_page() {
    let mut server = Server::new_async().await;
    let start = server
        .mock("POST", "/v1/crawl")
        .match_body(Matcher::Json(json!({"url": "https://x.test/", "limit": 3})))
        .with_body(ok(json!({"id": "job1", "status": "scraping"})))
        .expect(1)
        .create_async()
        .await;
    let running = server
        .mock("GET", "/v1/crawl/job1")
        .with_body(ok(
            json!({"id": "job1", "status": "scraping", "total": 3, "completed": 1}),
        ))
        .expect(1)
        .create_async()
        .await;
    let done = server
        .mock("GET", "/v1/crawl/job1")
        .with_body(ok(
            json!({"id": "job1", "status": "completed", "total": 3, "completed": 3}),
        ))
        .expect(1)
        .create_async()
        .await;
    let first_page = server
        .mock("GET", "/v1/crawl/job1/pages")
        .match_query(Matcher::Regex("^limit=50$".into()))
        .with_body(ok(json!({
            "pages": [
                {"markdown": "one", "metadata": {"url": "https://x.test/1"}},
                {"markdown": "two", "metadata": {"url": "https://x.test/2"}}
            ],
            "next": format!("{}/v1/crawl/job1/pages?cursor=c2&limit=50", server.url())
        })))
        .expect(1)
        .create_async()
        .await;
    let second_page = server
        .mock("GET", "/v1/crawl/job1/pages")
        .match_query(Matcher::AllOf(vec![
            Matcher::UrlEncoded("cursor".into(), "c2".into()),
            Matcher::UrlEncoded("limit".into(), "50".into()),
        ]))
        .with_body(ok(json!({
            "pages": [{"markdown": "three", "metadata": {"url": "https://x.test/3"}}]
        })))
        .expect(1)
        .create_async()
        .await;

    let docs = client(&server)
        .crawl_and_wait(
            "https://x.test/",
            json!({"limit": 3}),
            WaitOptions {
                poll_interval: Duration::from_millis(5),
                max_wait: Duration::from_secs(10),
            },
        )
        .await
        .expect("crawl");

    start.assert_async().await;
    running.assert_async().await;
    done.assert_async().await;
    first_page.assert_async().await;
    second_page.assert_async().await;
    let marks: Vec<_> = docs
        .iter()
        .map(|d| d.markdown.as_deref().unwrap())
        .collect();
    assert_eq!(marks, ["one", "two", "three"]);
    assert_eq!(docs[2].url(), Some("https://x.test/3"));
}

#[tokio::test]
async fn crawl_and_wait_times_out() {
    let mut server = Server::new_async().await;
    server
        .mock("POST", "/v1/crawl")
        .with_body(ok(json!({"id": "slow", "status": "scraping"})))
        .create_async()
        .await;
    server
        .mock("GET", "/v1/crawl/slow")
        .with_body(ok(json!({"id": "slow", "status": "scraping"})))
        .create_async()
        .await;
    let err = client(&server)
        .crawl_and_wait(
            "https://x.test/",
            None,
            WaitOptions {
                poll_interval: Duration::from_millis(5),
                max_wait: Duration::from_millis(30),
            },
        )
        .await
        .unwrap_err();
    assert_eq!(err.code(), "TIMEOUT");
    assert!(err
        .message()
        .starts_with("Crawl slow did not finish within"));
}

// 12
#[test]
fn an_engine_timeout_widens_the_http_deadline() {
    let secs = Duration::from_secs;
    assert_eq!(
        http_timeout_for(&json!({"timeout": 120_000}), secs(60)),
        secs(130)
    );
    // Never narrower than the client's own deadline.
    assert_eq!(
        http_timeout_for(&json!({"timeout": 5_000}), secs(120)),
        secs(120)
    );
    assert_eq!(http_timeout_for(&json!({}), secs(120)), secs(120));
    assert_eq!(
        http_timeout_for(&json!({"query": "widgets"}), secs(120)),
        secs(120)
    );
    // A non-numeric timeout is ignored.
    assert_eq!(
        http_timeout_for(&json!({"timeout": "soon"}), secs(120)),
        secs(120)
    );
}

#[tokio::test]
async fn the_client_deadline_is_a_timeout_error() {
    let mut server = Server::new_async().await;
    server
        .mock("POST", "/v1/scrape")
        .with_chunked_body(|w| {
            std::thread::sleep(Duration::from_millis(1500));
            w.write_all(b"{}")
        })
        .create_async()
        .await;
    let snoop = Client::builder()
        .api_key(KEY)
        .base_url(server.url())
        .timeout(Duration::from_millis(200))
        .build()
        .unwrap();
    let err = snoop.scrape("https://x.test/", None).await.unwrap_err();
    assert_eq!(err.code(), "TIMEOUT");
    assert_eq!(err.message(), "Request to /v1/scrape timed out after 0.2s");
    assert_eq!(err.status(), None);
}

#[tokio::test]
async fn an_unreachable_api_is_a_network_error() {
    let snoop = Client::builder()
        .api_key(KEY)
        .base_url("http://127.0.0.1:9")
        .max_retries(0)
        .build()
        .unwrap();
    let err = snoop.crawl_status("x").await.unwrap_err();
    assert_eq!(err.code(), "NETWORK_ERROR");
    assert!(err
        .message()
        .starts_with("Could not reach http://127.0.0.1:9: "));
    assert_eq!(err.status(), None);
}

// 13
#[tokio::test]
async fn parse_uploads_content_as_a_multipart_file() {
    let mut server = Server::new_async().await;
    let mock = server
        .mock("POST", "/v1/parse")
        .match_header(
            "content-type",
            Matcher::Regex("^multipart/form-data; boundary=".into()),
        )
        .match_header("authorization", format!("Bearer {KEY}").as_str())
        .match_body(Matcher::AllOf(vec![
            Matcher::Regex(r#"name="file"; filename="notes.md""#.into()),
            Matcher::Regex("# Notes".into()),
        ]))
        .with_body(ok(json!({"markdown": "# Notes", "kind": "file"})))
        .expect(1)
        .create_async()
        .await;
    let out = client(&server)
        .parse(ParseInput::bytes(b"# Notes".to_vec(), "notes.md"))
        .await
        .unwrap();
    mock.assert_async().await;
    assert_eq!(out["markdown"], json!("# Notes"));
}

#[tokio::test]
async fn parse_text_defaults_to_document_txt() {
    let mut server = Server::new_async().await;
    let mock = server
        .mock("POST", "/v1/parse")
        .match_body(Matcher::Regex(r#"filename="document.txt""#.into()))
        .with_body(ok(json!({"markdown": "hi"})))
        .create_async()
        .await;
    client(&server).parse(ParseInput::text("hi")).await.unwrap();
    mock.assert_async().await;
}

#[tokio::test]
async fn parse_uploads_a_file_by_its_basename() {
    let dir = std::env::temp_dir().join(format!("snoopscan-rust-test-{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let path = dir.join("report.pdf");
    std::fs::write(&path, b"%PDF-1.4 fake").unwrap();

    let mut server = Server::new_async().await;
    let mock = server
        .mock("POST", "/v1/parse")
        .match_body(Matcher::AllOf(vec![
            Matcher::Regex(r#"filename="report.pdf""#.into()),
            Matcher::Regex("%PDF-1.4 fake".into()),
        ]))
        .with_body(ok(json!({"markdown": "", "kind": "pdf"})))
        .create_async()
        .await;
    let result = client(&server).parse(ParseInput::Path(path.clone())).await;
    let _ = std::fs::remove_dir_all(&dir);
    result.unwrap();
    mock.assert_async().await;
}

#[tokio::test]
async fn parse_url_scrapes_with_the_pdf_parser_and_reshapes() {
    let mut server = Server::new_async().await;
    let mock = server
        .mock("POST", "/v1/scrape")
        .match_body(Matcher::Json(json!({
            "url": "https://x.test/report.pdf",
            "formats": ["markdown"],
            "parsers": ["pdf"]
        })))
        .with_body(ok(json!({
            "markdown": "# Report",
            "metadata": {"sourceURL": "https://x.test/report.pdf?v=2", "title": "Report"},
            "cost": {"tier": "http"}
        })))
        .create_async()
        .await;
    let out = client(&server)
        .parse(ParseInput::Url("https://x.test/report.pdf".into()))
        .await
        .unwrap();
    mock.assert_async().await;
    assert_eq!(
        out,
        json!({
            "markdown": "# Report",
            "url": "https://x.test/report.pdf?v=2",
            "kind": "url",
            "metadata": {"sourceURL": "https://x.test/report.pdf?v=2", "title": "Report"},
            "cost": {"tier": "http"}
        })
    );
}

#[tokio::test]
async fn parse_refuses_a_docx_url_and_empty_input() {
    let mut server = Server::new_async().await;
    let mock = server
        .mock("POST", Matcher::Any)
        .expect(0)
        .create_async()
        .await;
    let snoop = client(&server);

    let err = snoop
        .parse(ParseInput::Url("https://x.test/Letter.DOCX?dl=1".into()))
        .await
        .unwrap_err();
    assert_eq!(err.code(), "INVALID_REQUEST");
    assert_eq!(
        err.message(),
        "A Word document is read from a file, not a URL: download it and pass a path."
    );

    let err = snoop
        .parse(ParseInput::Url(String::new()))
        .await
        .unwrap_err();
    assert_eq!(
        err.message(),
        "parse takes exactly one of url, path or content"
    );
    mock.assert_async().await;
}

// 14
#[tokio::test]
async fn create_monitor_sends_url_or_urls() {
    let mut server = Server::new_async().await;
    let one = server
        .mock("POST", "/v1/monitor")
        .match_body(Matcher::Json(json!({
            "name": "Pricing",
            "url": "https://x.test/pricing",
            "intervalMinutes": 60
        })))
        .with_body(ok(json!({"id": "m1"})))
        .expect(1)
        .create_async()
        .await;
    let many = server
        .mock("POST", "/v1/monitor")
        .match_body(Matcher::Json(json!({
            "name": "Docs",
            "urls": ["https://x.test/a", "https://x.test/b"]
        })))
        .with_body(ok(json!({"id": "m2"})))
        .expect(1)
        .create_async()
        .await;
    let snoop = client(&server);

    let m1 = snoop
        .create_monitor(
            "Pricing",
            "https://x.test/pricing",
            json!({"intervalMinutes": 60}),
        )
        .await
        .unwrap();
    let m2 = snoop
        .create_monitor("Docs", vec!["https://x.test/a", "https://x.test/b"], None)
        .await
        .unwrap();

    one.assert_async().await;
    many.assert_async().await;
    assert_eq!(m1["id"], json!("m1"));
    assert_eq!(m2["id"], json!("m2"));
}

#[tokio::test]
async fn monitors_unwrap_and_delete_sends_delete() {
    let mut server = Server::new_async().await;
    server
        .mock("GET", "/v1/monitor")
        .with_body(ok(json!({"monitors": [{"id": "m1"}, {"id": "m2"}]})))
        .create_async()
        .await;
    let delete = server
        .mock("DELETE", "/v1/monitor/m1")
        .with_body(ok(json!({"deleted": true})))
        .expect(1)
        .create_async()
        .await;
    let checks = server
        .mock("GET", "/v1/monitor/m1/checks")
        .match_query(Matcher::UrlEncoded("limit".into(), "20".into()))
        .with_body(ok(json!({"checks": [{"id": "c1"}]})))
        .create_async()
        .await;
    let run = server
        .mock("POST", "/v1/monitor/m1/run")
        .match_body(Matcher::Json(json!({})))
        .with_body(ok(json!({"counts": {"same": 1}})))
        .create_async()
        .await;
    let snoop = client(&server);

    let monitors = snoop.monitors().await.unwrap();
    assert_eq!(monitors.len(), 2);
    assert_eq!(
        snoop.monitor_checks("m1", 20).await.unwrap()[0]["id"],
        json!("c1")
    );
    assert_eq!(
        snoop.run_monitor("m1").await.unwrap()["counts"]["same"],
        json!(1)
    );
    snoop.delete_monitor("m1").await.unwrap();

    delete.assert_async().await;
    checks.assert_async().await;
    run.assert_async().await;
}

// 15
#[tokio::test]
async fn domain_report_screen_and_snapshots_hit_their_paths() {
    let mut server = Server::new_async().await;
    let report = server
        .mock("POST", "/v1/domain/report")
        .match_body(Matcher::Json(
            json!({"domain": "acme.com", "depth": "quick"}),
        ))
        .with_body(ok(json!({"domain": "acme.com"})))
        .create_async()
        .await;
    let screen = server
        .mock("POST", "/v1/domain/screen")
        .match_body(Matcher::Json(
            json!({"domains": ["a.com", "b.com"], "dns": true}),
        ))
        .with_body(ok(json!({"results": []})))
        .create_async()
        .await;
    let snapshots = server
        .mock("POST", "/v1/domain/history/snapshots")
        .match_body(Matcher::Json(
            json!({"domain": "acme.com", "years": [2019]}),
        ))
        .with_body(ok(json!({"snapshots": []})))
        .create_async()
        .await;
    let domain = server
        .mock("POST", "/v1/domain")
        .match_body(Matcher::Json(
            json!({"domain": "acme.com", "backlinks": false}),
        ))
        .with_body(ok(json!({"domain": "acme.com"})))
        .create_async()
        .await;
    let snoop = client(&server);

    snoop
        .domain_report("acme.com", json!({"depth": "quick"}))
        .await
        .unwrap();
    snoop
        .domain_screen(["a.com", "b.com"], json!({"dns": true}))
        .await
        .unwrap();
    snoop
        .domain_snapshots("acme.com", json!({"years": [2019]}))
        .await
        .unwrap();
    snoop
        .domain("acme.com", json!({"backlinks": false}))
        .await
        .unwrap();

    report.assert_async().await;
    screen.assert_async().await;
    snapshots.assert_async().await;
    domain.assert_async().await;
}

#[tokio::test]
async fn the_other_reads_post_their_key() {
    let mut server = Server::new_async().await;
    let mut mocks = Vec::new();
    for (path, key) in [
        ("/v1/search", "query"),
        ("/v1/products", "url"),
        ("/v1/posts", "url"),
        ("/v1/company", "url"),
    ] {
        mocks.push(
            server
                .mock("POST", path)
                .match_body(Matcher::PartialJson(json!({ key: "q" })))
                .with_body(ok(json!({"ok": path})))
                .expect(1)
                .create_async()
                .await,
        );
    }
    let snoop = client(&server);
    assert_eq!(
        snoop.search("q", None).await.unwrap()["ok"],
        json!("/v1/search")
    );
    assert_eq!(
        snoop.products("q", None).await.unwrap()["ok"],
        json!("/v1/products")
    );
    assert_eq!(
        snoop.posts("q", None).await.unwrap()["ok"],
        json!("/v1/posts")
    );
    assert_eq!(
        snoop.company("q", None).await.unwrap()["ok"],
        json!("/v1/company")
    );
    for mock in mocks {
        mock.assert_async().await;
    }
}

// 16
#[tokio::test]
async fn crawl_pages_parses_the_next_cursor() {
    let mut server = Server::new_async().await;
    server
        .mock("GET", "/v1/crawl/job1/pages")
        .match_query(Matcher::Regex("^limit=10$".into()))
        .with_body(ok(json!({
            "pages": [{"markdown": "a"}],
            "next": "https://api.example.com/v1/crawl/job1/pages?cursor=eyJ%2Bx%3D&limit=10"
        })))
        .create_async()
        .await;
    server
        .mock("GET", "/v1/crawl/job1/pages")
        .match_query(Matcher::UrlEncoded("cursor".into(), "eyJ+x=".into()))
        .with_body(ok(json!({"pages": [{"markdown": "b"}]})))
        .create_async()
        .await;
    let snoop = client(&server);

    let first = snoop.crawl_pages("job1", None, 10).await.unwrap();
    assert_eq!(first.documents.len(), 1);
    assert_eq!(first.next_cursor.as_deref(), Some("eyJ+x="));

    let last = snoop
        .crawl_pages("job1", first.next_cursor.as_deref(), 10)
        .await
        .unwrap();
    assert_eq!(last.documents[0].markdown.as_deref(), Some("b"));
    assert_eq!(last.next_cursor, None);
}

#[tokio::test]
async fn crawl_errors_cancel_and_batch() {
    let mut server = Server::new_async().await;
    server
        .mock("GET", "/v1/crawl/job%2F1/errors")
        .with_body(ok(
            json!({"errors": [{"url": "https://x.test/", "code": "BLOCKED"}]}),
        ))
        .create_async()
        .await;
    server
        .mock("DELETE", "/v1/crawl/job1")
        .with_body(ok(json!({"id": "job1", "status": "cancelled"})))
        .create_async()
        .await;
    let batch = server
        .mock("POST", "/v1/batch/scrape")
        .match_body(Matcher::Json(
            json!({"urls": ["https://a.test/", "https://b.test/"]}),
        ))
        .with_body(ok(json!({"id": "b1", "status": "scraping"})))
        .create_async()
        .await;
    server
        .mock("GET", "/v1/batch/b1")
        .with_body(ok(
            json!({"id": "b1", "status": "completed", "cost": {"credits": 2}}),
        ))
        .create_async()
        .await;
    server
        .mock("GET", "/v1/batch/b1/pages")
        .match_query(Matcher::UrlEncoded("limit".into(), "50".into()))
        .with_body(ok(json!({"pages": [{"markdown": "a"}, {"markdown": "b"}]})))
        .create_async()
        .await;
    let snoop = client(&server);

    // An id is escaped as one path segment.
    let errors = snoop.crawl_errors("job/1").await.unwrap();
    assert_eq!(errors[0]["code"], json!("BLOCKED"));
    assert!(snoop.cancel_crawl("job1").await.unwrap().finished());

    let job = snoop
        .batch_scrape(["https://a.test/", "https://b.test/"], None)
        .await
        .unwrap();
    batch.assert_async().await;
    let status = snoop.batch_status(&job.id).await.unwrap();
    assert!(status.finished());
    assert_eq!(status.cost["credits"], json!(2));
    let pages = snoop.batch_pages("b1", None, 50).await.unwrap();
    assert_eq!(pages.documents.len(), 2);
    assert_eq!(pages.next_cursor, None);
}
