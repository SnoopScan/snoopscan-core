# snoopscan

Rust client for SnoopScan, the web scraping API for AI agents.

**Using SnoopScan from an AI chat?** You do not need this crate. Paste
`Read and follow https://snoopscan.com/agent-onboarding/SKILL.md` into Claude Code,
Codex, Cursor or any agent, and it sets everything up. You only sign in and
press Approve in your browser.

MIT licensed. The server is AGPL-3.0; a client library must not be, or every
application that imports it inherits the copyleft.

## Install

This crate is for your own code. Add it, and an async runtime, to your project:

```bash
cargo add snoopscan
cargo add tokio --features macros,rt-multi-thread
```

Needs Rust 1.75+. The client is async, built on `reqwest` with the system's
native TLS. Your key goes in the project's environment as `SNOOPSCAN_API_KEY`:
create one at https://snoopscan.com/app/keys, or ask your coding agent to
"get me a SnoopScan key and put it in .env".

## Quick start

```rust
use snoopscan::{json, Client, WaitOptions};

#[tokio::main]
async fn main() -> snoopscan::Result<()> {
    let snoop = Client::new()?; // reads SNOOPSCAN_API_KEY

    let page = snoop.scrape("https://example.com/", None).await?;
    println!("{}", page.markdown.as_deref().unwrap_or(""));

    for link in snoop.map("https://example.com/", json!({"limit": 100})).await? {
        println!("{}", link.url);
    }

    let pages = snoop
        .crawl_and_wait("https://example.com/", json!({"limit": 50}), WaitOptions::default())
        .await?;
    println!("{} pages", pages.len());
    Ok(())
}
```

Options are `None` or a JSON object whose keys are the API's own names
(`formats`, `onlyMainContent`, `limit`, `includeSubdomains`, `scrapeOptions`,
`maxTier` and the rest). They are merged into the request body as they are, so
an existing request body works unchanged. Anything other than an object fails
with `INVALID_REQUEST` before a request is sent. The crate re-exports
`serde_json`, `json!` and `Value`, so you need no extra dependency to build
them.

## Scrape

```rust
let page = snoop
    .scrape("https://example.com/", json!({"formats": ["markdown", "links"], "onlyMainContent": true}))
    .await?;

println!("{:?} {} words", page.title(), page.word_count());
if page.is_suspect() {
    // extraction confidence below 0.5: cross-check it
}
println!("{:?}", page.raw["metadata"]); // the payload exactly as it arrived
```

A `Document` has `markdown`, `html`, `raw_html`, `links`, `json`, `metadata`,
`cost` and `raw`, plus `title()`, `url()`, `page_type()`, `word_count()`,
`extraction_confidence()` and `is_suspect()`.

## Crawl

```rust
let job = snoop.crawl("https://example.com/", json!({"limit": 500})).await?;

let status = snoop.crawl_status(&job.id).await?;
println!("{} of {}", status.completed, status.total);

let first = snoop.crawl_pages(&job.id, None, 50).await?;
if let Some(cursor) = first.next_cursor.as_deref() {
    let second = snoop.crawl_pages(&job.id, Some(cursor), 50).await?;
}

let failures = snoop.crawl_errors(&job.id).await?;
snoop.cancel_crawl(&job.id).await?;
```

Results are paginated because a 10,000-page crawl must not arrive as one JSON
body. `crawl_and_wait` starts a crawl, polls until it finishes, and reads every
page; it fails with `TIMEOUT` past `max_wait`:

```rust
use std::time::Duration;

let pages = snoop
    .crawl_and_wait(
        "https://example.com/docs",
        json!({"limit": 200}),
        WaitOptions { poll_interval: Duration::from_secs(5), max_wait: Duration::from_secs(600) },
    )
    .await?;
```

It is a convenience. For anything large, start the crawl and read pages as they
arrive rather than holding the whole result in memory.

### Polling a crawl yourself

```rust
let mut job = snoop.crawl("https://example.com/", json!({"limit": 500})).await?;
while !job.finished() {
    // completed, failed or cancelled
    tokio::time::sleep(std::time::Duration::from_secs(5)).await;
    job = snoop.crawl_status(&job.id).await?;
}
```

## Batch

Many URLs, one job, the same lifecycle as a crawl:

```rust
let job = snoop.batch_scrape(["https://a.example/1", "https://b.example/2"], None).await?;
let status = snoop.batch_status(&job.id).await?;
let page = snoop.batch_pages(&job.id, None, 50).await?;
```

## Map

URLs on a site without fetching their bodies. Fast and cheap:

```rust
for link in snoop.map("https://example.com/", json!({"search": "pricing"})).await? {
    println!("{} {:?} {:?}", link.url, link.title, link.source); // source: sitemap, crawl or robots
}
```

## Search

```rust
let results = snoop.search("rust http client", json!({"limit": 5})).await?;
```

## Extract and templates

Structured fields across one or more URLs. Give your own JSON Schema, or name a
template: `product`, `article`, `jobPosting`, `localBusiness`, `event`,
`recipe`. A template's fields are the schema.org names sites already publish,
so they usually come straight from the page's own markup, with no model call.

```rust
use snoopscan::ExtractRequest;

let rows = snoop
    .extract(ExtractRequest::template(["https://shop.example/product/123"], "product"))
    .await?;
println!("{}", rows[0]["data"]); // {"name": ..., "price": ..., "currency": ...}

let rows = snoop
    .extract(
        ExtractRequest::schema(
            ["https://example.com/"],
            json!({"type": "object", "properties": {"headline": {"type": "string"}}}),
        )
        .prompt("The page's main headline"),
    )
    .await?;

for t in snoop.templates().await? {
    println!("{} {}", t["name"], t["fields"]); // what this deployment offers
}
```

Give a `schema` **or** a `template`, never both: a template is a schema. Both,
or neither, fails with `INVALID_REQUEST` before the request is sent. Output is
validated before it is returned, so a row with an `error` means the page lacked
the fields, not that the request should be retried.

## Parse

A document to markdown: PDF, DOCX, HTML, TXT or Markdown.

```rust
use snoopscan::ParseInput;

let doc = snoop.parse(ParseInput::Path("report.pdf".into())).await?;
let doc = snoop.parse(ParseInput::bytes(pdf_bytes, "report.pdf")).await?;
let doc = snoop.parse(ParseInput::text("# Notes\n\nPlain text.")).await?;
let doc = snoop.parse(ParseInput::Url("https://example.com/paper.pdf".into())).await?;
println!("{}", doc["markdown"]);
```

A path or content is uploaded as a file. A URL is fetched by the engine and
answered in the same shape, `{markdown, url, kind, metadata, cost}`. A Word
document is read from a file, not a URL: download it and pass a path.

## Platforms

A site that publishes its data as JSON is asked, not crawled:

```rust
let catalog = snoop.products("https://store.example.com", None).await?; // Shopify, WooCommerce, Squarespace, Magento
for p in catalog["products"].as_array().into_iter().flatten() {
    println!("{} {} {}", p["title"], p["price"], p["currency"]);
}

let posts = snoop.posts("https://blog.example.com", None).await?; // WordPress, Substack, Squarespace, Discourse; else the feed
println!("{}", posts["source"]);
```

## Company & domain

```rust
let lead = snoop.company("acme.com", None).await?; // firmographics + contacts, from the site itself
println!("{} {}", lead["company"]["name"], lead["company"]["headcount"]);

let info = snoop.domain("acme.com", json!({"backlinks": false})).await?; // registration and DNS
println!("{}", info["registration"]["registrar"]);
```

`company` takes `{"contacts": false}` to return only firmographics. The three
parts of `domain` are each opt-out: `registration`, `dns`, `backlinks`.

## Domain report, screen and snapshots

**Hosted API only.** A self-hosted engine has `/v1/domain` but not these.

```rust
let report = snoop.domain_report("acme.com", json!({"depth": "buyer"})).await?;
let screen = snoop.domain_screen(["acme.com", "acme.io"], json!({"dns": true})).await?;
let history = snoop.domain_snapshots("acme.com", json!({"years": [2019, 2020]})).await?;
```

Screen a drop list of up to 500 names first, then send the shortlist to
`domain_report`.

## Monitors

```rust
let m = snoop
    .create_monitor(
        "Pricing",
        vec!["https://example.com/pricing"],
        json!({"intervalMinutes": 60, "webhook": "https://hooks.example.com/snoop"}),
    )
    .await?;
let id = m["id"].as_str().unwrap_or_default();

let check = snoop.run_monitor(id).await?; // a check now: {"counts": ..., "pages": [...]}
let recent = snoop.monitor_checks(id, 20).await?;
let all = snoop.monitors().await?;
snoop.delete_monitor(id).await?;
```

One URL (`&str` or `String`) is sent as `url`; a list is sent as `urls`. Each
page in a check is `same`, `changed` (with a git diff), `new` or `error`. The
webhook `monitor.check.completed` fires only when a check has something to say.

## Configuration

```rust
use std::time::Duration;

let snoop = snoopscan::Client::builder()
    .api_key("sk_...")                     // default: SNOOPSCAN_API_KEY
    .base_url("http://localhost:8099")     // default: SNOOPSCAN_BASE_URL, else https://api.snoopscan.com
    .timeout(Duration::from_secs(60))      // default: 120 seconds
    .max_retries(2)                        // default: 2; 0 disables
    .http_client(snoopscan::reqwest::Client::new()) // default: a fresh one
    .build()?;
```

Without a key anywhere, construction fails with a message saying where to get
one. `Client` is cheap to clone; clones share one connection pool.

**Base URL.** The hosted API is the default. A self-hosted engine usually runs
at `http://localhost:8099`: set `SNOOPSCAN_BASE_URL` or pass `base_url`.
Trailing slashes are removed.

**Timeout.** The client's own HTTP deadline. A `timeout` in the options is
the engine's budget in milliseconds, a different clock: when it is set, that
request's deadline widens to the engine's budget plus 10 seconds, so the engine
always answers first with its own clean error. It never narrows below the
client's deadline.

**Retries.** A 429 is retried on every call, since the rate limiter refused
before anything ran; the wait is `Retry-After` (capped at 60 seconds) or the
backoff. A 500, 502, 503 or 504 is retried only on a call that is safe to
repeat (every read, but not `crawl`, `batch_scrape`, `create_monitor` or
`run_monitor`, which could start a second job or a duplicate monitor), and only
when a gateway answered or the API said `INTERNAL`. `BLOCKED`, `TARGET_ERROR`
and the other engine codes are answers: asking again repeats the same work for
the same answer. Backoff is 0.5 s, doubling, capped at 8 s, with up to 25%
jitter. When retries run out, the last error is returned.

**HTTP client.** Pass your own `reqwest::Client` for a proxy, custom TLS or a
shared pool. The crate re-exports `reqwest`, so the versions always match.
This client sets its deadline per request, over the one you built.

## Errors

Every failure is a `snoopscan::Error` carrying the API's machine-readable code,
so callers can branch on what actually happened. It has `code()`, `message()`,
`detail()` (the API's detail object, empty when absent), `status()` (the HTTP
status, `None` when there was no response) and `retry_after()`, plus
`is_blocked()`, `is_target_error()` and `is_rate_limited()`. It displays as
`CODE: message`.

```rust
match snoop.scrape(url, None).await {
    Ok(page) => { /* ... */ }
    Err(err) if err.is_blocked() => {
        // BLOCKED: the target refused us; retrying as-is will not help
    }
    Err(err) if err.code() == "FETCH_FAILED" => {
        // the target could not be reached; retrying later may help
    }
    Err(err) if err.code() == "INVALID_REQUEST" => {
        // our request was wrong; fix it, do not retry
    }
    Err(err) => return Err(err),
}
```

| code | HTTP | meaning |
|---|---|---|
| `INVALID_REQUEST` | 400 | Bad arguments, schema violation, unknown field, bad URL. Also returned before sending, for arguments the client can check |
| `UNAUTHORIZED` | 401 | Missing or invalid key |
| `INSUFFICIENT_CREDITS` | 402 | The balance is empty. Nothing was fetched or charged |
| `ROBOTS_DENIED` | 403 | robots.txt disallows and `respectRobots` is true |
| `FORBIDDEN_SCOPE` | 403 | The key is valid but lacks the scope this endpoint needs |
| `JOB_NOT_FOUND` | 404 | Unknown job id |
| `RATE_LIMITED` | 429 | This key exceeded its rate limit |
| `EXTRACTION_FAILED` | 500 | The fetch worked, extraction produced nothing usable |
| `INTERNAL` | 500 | Something went wrong on our side, or a non-API response (with `detail.status_code`) |
| `BLOCKED` | 502 | The site blocked the request |
| `FETCH_FAILED` | 502 | Network-level failure reaching the target (DNS, TLS, connection refused) |
| `TARGET_ERROR` | 502 | The target returned 4xx/5xx. Its status is in `detail.status_code` |
| `ENGINE_REFUSED` | 503 | The engine declined the request |
| `PROXY_UNAVAILABLE` | 503 | The requested `proxy` mode is not available. Nothing was fetched |
| `SEARCH_UNAVAILABLE` | 503 | No search source could answer |
| `PLATFORMS_UNAVAILABLE` | 503 | The platform lookup could not answer |
| `COMPANY_UNAVAILABLE` | 503 | The company lookup could not answer |
| `TIMEOUT` | 504 | The fetch exceeded `timeout`; client-side, the HTTP deadline passed or `crawl_and_wait` ran out of time |
| `NETWORK_ERROR` | none | Client-side: the API itself could not be reached |

## Cost

Every response carries a `cost` object: how the page was fetched, and whether
it came from cache. Failed requests carry no cost.

## Development

From `sdk/rust` in a checkout of the engine repo:

```bash
cargo test                              # every test runs against a local mock server, no network
cargo clippy --all-targets -- -D warnings
cargo fmt --check
```
