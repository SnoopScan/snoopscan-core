# snoopscan

Java client for SnoopScan, the web scraping API for AI agents.

**Using SnoopScan from an AI chat?** You do not need this package. Paste
`Read and follow https://snoopscan.com/agent-onboarding/SKILL.md` into Claude Code,
Codex, Cursor or any agent, and it sets everything up. You only sign in and
press Approve in your browser.

MIT licensed. The server is AGPL-3.0; a client library must not be, or every
application that imports it inherits the copyleft.

## Install

This package is for your own code. Add it to your project.

Maven:

```xml
<dependency>
  <groupId>com.snoopscan</groupId>
  <artifactId>snoopscan</artifactId>
  <version>0.1.0</version>
</dependency>
```

Gradle:

```kotlin
implementation("com.snoopscan:snoopscan:0.1.0")
```

Needs Java 11+. HTTP is the JDK's own `java.net.http.HttpClient`; the one
runtime dependency is Gson, for JSON.

Your key goes in the project's environment as `SNOOPSCAN_API_KEY`: create one
at https://snoopscan.com/app/keys, or ask your coding agent to "get me a
SnoopScan key and put it in .env".

## Quick start

```java
import com.snoopscan.Document;
import com.snoopscan.MapLink;
import com.snoopscan.SnoopScan;
import java.util.List;
import java.util.Map;

SnoopScan snoop = SnoopScan.fromEnv(); // reads SNOOPSCAN_API_KEY

Document page = snoop.scrape("https://example.com/");
System.out.println(page.getMarkdown());

for (MapLink link : snoop.map("https://example.com/", Map.of("limit", 100))) {
    System.out.println(link.getUrl());
}

List<Document> pages = snoop.crawlAndWait("https://example.com/", Map.of("limit", 50));
System.out.println(pages.size() + " pages");
```

Or configure it explicitly:

```java
SnoopScan snoop = SnoopScan.builder()
    .apiKey(System.getenv("SNOOPSCAN_API_KEY"))
    .build();
```

Every call is synchronous and a client is safe to share between threads.
Options are plain `Map<String, Object>`s whose keys are the API's own names
(`formats`, `onlyMainContent`, `limit`, `scrapeOptions` ...), merged into the
request body as given, so an existing request body works unchanged. Every
method also has a form without options. Generic results are
`Map<String, Object>`; whole numbers in them are `Long`.

## Scrape

```java
Document page = snoop.scrape("https://example.com/pricing", Map.of(
    "formats", List.of("markdown", "links"),
    "onlyMainContent", true));

page.getMarkdown();
page.getTitle();          // metadata.title
page.getPageType();       // "article", "product" ... or "unknown"
page.getWordCount();
page.getCost().getTier(); // how the page was fetched
page.getRaw();            // the whole payload, untouched
```

`getExtractionConfidence()` runs from 0 to 1. `isSuspect()` is true below
0.5: cross-check that content before you trust it.

## Crawl

A crawl runs in the background. `crawlAndWait` starts one, waits for it and
returns every page:

```java
List<Document> pages = snoop.crawlAndWait(
    "https://example.com/docs",
    Map.of("limit", 200),
    Duration.ofSeconds(5),    // poll interval, default 3 s
    Duration.ofMinutes(30));  // give up after this, default 15 min
```

It is a convenience. For anything large, start the crawl and read pages as
they arrive rather than holding the whole result in memory:

```java
CrawlJob job = snoop.crawl("https://example.com/", Map.of("limit", 500));

while (!(job = snoop.crawlStatus(job.getId())).isFinished()) { // completed, failed or cancelled
    Thread.sleep(5_000);
}

String cursor = null;
do {
    CrawlPage page = snoop.crawlPages(job.getId(), cursor, 50);
    for (Document doc : page.getDocuments()) {
        System.out.println(doc.getUrl());
    }
    cursor = page.getNextCursor(); // null on the last page
} while (cursor != null);

snoop.crawlErrors(job.getId()); // the pages it could not fetch, and why
snoop.cancelCrawl(job.getId());
```

Results are paginated rather than inlined because a 10,000-page crawl must
not arrive as a single JSON body.

## Batch

Scrape a known list of URLs as one background job. It reads like a crawl:

```java
CrawlJob batch = snoop.batchScrape(
    List.of("https://example.com/a", "https://example.com/b"),
    Map.of("formats", List.of("markdown")));

snoop.batchStatus(batch.getId());
CrawlPage results = snoop.batchPages(batch.getId());
```

## Map

Discover the URLs on a site without fetching page bodies. Fast and cheap:

```java
for (MapLink link : snoop.map("https://example.com/", Map.of("search", "pricing"))) {
    System.out.println(link.getUrl() + " " + link.getTitle() + " (" + link.getSource() + ")");
}
```

## Search

```java
Map<String, Object> results = snoop.search("site:example.com pricing", Map.of("limit", 10));
```

Add `scrapeOptions` to get each result's content too.

## Extract and templates

Structured fields across one or more URLs. Give your own JSON `schema`:

```java
List<Map<String, Object>> rows = snoop.extract(ExtractRequest.builder()
    .urls("https://shop.example/product/123")
    .schema(Map.of(
        "type", "object",
        "properties", Map.of(
            "name", Map.of("type", "string"),
            "price", Map.of("type", "number"))))
    .prompt("Extract product details")
    .build());

rows.get(0).get("data"); // each row is {url, data, confidence, error}
```

Or name a template. A template names a kind of page (`product`, `article`,
`jobPosting`, `localBusiness`, `event`, `recipe`) and its fields are the
schema.org names sites already publish, so they usually come straight from
the page's own markup, with no model call:

```java
snoop.extract(ExtractRequest.builder()
    .urls("https://shop.example/product/123")
    .template("product")
    .build());

for (Map<String, Object> t : snoop.templates()) { // what this deployment offers
    System.out.println(t.get("name") + " " + t.get("fields"));
}
```

Give a `schema` **or** a `template`, never both: a template *is* a schema.
Passing both, or neither, throws `IllegalArgumentException` before the request
is sent. Output is validated before it is returned, so a row with an `error`
means the page genuinely lacked the fields, not that the request should be
retried.

## Parse

Turn a document into markdown: PDF, DOCX, HTML, TXT or Markdown. Exactly one
input:

```java
snoop.parse(ParseInput.path(Paths.get("contract.docx")));          // a file, uploaded as it is
snoop.parse(ParseInput.content(pdfBytes, "invoice.pdf"));           // bytes in memory
snoop.parse(ParseInput.content("# Notes\n...", "notes.md"));       // text in memory
Map<String, Object> doc = snoop.parse(ParseInput.url("https://example.com/report.pdf"));
doc.get("markdown");
```

Every form answers `{markdown, url, kind, metadata, cost}`. A Word document on
the web must be downloaded and passed as a path or content; `parse` refuses a
`.docx` URL.

## Platforms

A site that publishes its data as JSON is asked, not crawled:

```java
Map<String, Object> catalog = snoop.products("https://store.example.com"); // Shopify, WooCommerce, Squarespace, Magento
Map<String, Object> posts = snoop.posts("https://blog.example.com");         // WordPress, Substack, Squarespace, Discourse; else the feed
```

Every page's `metadata.platform` says what built it.

## Company & domain

Two lookups that answer questions a single page can't:

```java
Map<String, Object> lead = snoop.company("acme.com"); // firmographics + contacts, from the site itself
Map<String, Object> info = snoop.domain("acme.com");  // registration, DNS, backlinks: not a page fetch
```

`company` takes `Map.of("contacts", false)` to return only firmographics.
`domain`'s three lookups are each opt-out: `registration`, `dns` and
`backlinks` set to `false`.

## Domain report, screen and snapshots

**Hosted API only.** A self-hosted engine has `/v1/domain` but not these.

```java
Map<String, Object> report = snoop.domainReport("acme.com", Map.of("depth", "buyer"));
Map<String, Object> screen = snoop.domainScreen(List.of("acme.com", "acme.io"), Map.of("dns", true));
Map<String, Object> history = snoop.domainSnapshots("acme.com", Map.of("years", List.of(2019, 2020)));
```

Screen a list of names first (up to 500), then send the shortlist to
`domainReport`. `domainSnapshots` reads the archived snapshots a report left
pending.

## Monitors

Watch pages for changes on a schedule:

```java
Map<String, Object> m = snoop.createMonitor(
    "Pricing",
    List.of("https://example.com/pricing"),   // or one URL as a String
    Map.of("intervalMinutes", 60, "webhook", "https://hooks.example.com/snoop"));
String id = (String) m.get("id");

snoop.runMonitor(id);       // a check now: {counts, pages}
snoop.monitorChecks(id);    // recent checks (20 by default)
snoop.monitors();
snoop.monitor(id);
snoop.deleteMonitor(id);
```

Each page in a check is `same`, `changed` (with a git diff), `new` or `error`.
The webhook `monitor.check.completed` fires only when a check has something to
say.

## Configuration

```java
SnoopScan snoop = SnoopScan.builder()
    .apiKey("sk_...")                     // default: SNOOPSCAN_API_KEY
    .baseUrl("http://localhost:8099")     // default: SNOOPSCAN_BASE_URL, else https://api.snoopscan.com
    .timeout(Duration.ofSeconds(60))      // default: 120 s
    .maxRetries(2)                        // default: 2
    .httpClient(HttpClient.newBuilder().proxy(ProxySelector.of(addr)).build())
    .build();
```

**Base URL.** The hosted API is the default. A self-hosted engine usually
runs at `http://localhost:8099`: set `SNOOPSCAN_BASE_URL` or pass `baseUrl`.
Trailing slashes are stripped. No key at all fails at `build()` with
`IllegalStateException`.

**Timeout.** The client's own HTTP deadline for each request. A request body
can also carry `timeout` in milliseconds, which is how long the API may
spend on the page. The client then waits that long plus 10 seconds, never less
than its own timeout, so the engine's clean error arrives instead of a client
timeout racing it.

**Retries.** A request is retried up to `maxRetries` times after the first
attempt (0 disables):

- HTTP 429 on any call. The rate limiter refused before anything ran, so
  repeating is always safe. The client waits `Retry-After` (up to 60 s).
- HTTP 500, 502, 503 or 504 when the call is safe to repeat (every read, and
  every GET and DELETE) and the answer came from a gateway or was an
  `INTERNAL` error. `crawl`, `batchScrape`, `createMonitor` and `runMonitor`
  are not retried, since a repeat could start a second job or a duplicate
  monitor. `BLOCKED`, `TARGET_ERROR` and the like are the engine's answer:
  asking again repeats the same work for the same answer.

Backoff is 0.5 s, doubling, capped at 8 s, with some jitter. When retries run
out, the last error is thrown.

**HTTP client.** Pass your own `java.net.http.HttpClient` for a proxy, custom
TLS or your own executor.

## Errors

Every failure throws `com.snoopscan.SnoopScanException`, an unchecked
exception carrying the API's machine-readable code, so callers can branch on
what actually happened. (The Python and JavaScript clients call it
`SnoopScanError`; Java names exceptions `...Exception`.)

| getter | |
|---|---|
| `getCode()` | the machine code, e.g. `BLOCKED` |
| `getApiMessage()` | the message alone; `getMessage()` is `"CODE: message"` |
| `getDetail()` | structured detail, empty when absent |
| `getStatus()` | the HTTP status, 0 when there was no response |
| `getRetryAfter()` | a `Duration` from `Retry-After`, or `null` |
| `isBlocked()`, `isTargetError()`, `isRateLimited()` | code checks |

```java
try {
    Document page = snoop.scrape(url);
} catch (SnoopScanException e) {
    if (e.isBlocked()) {
        // BLOCKED: the target refused us; retrying as-is will not help
    } else if ("FETCH_FAILED".equals(e.getCode())) {
        // the target could not be reached; retrying may help
    } else if ("INVALID_REQUEST".equals(e.getCode())) {
        // our request was wrong; fix it, do not retry
    }
}
```

Invalid arguments (an extract with both or neither of schema and template, a
bad parse input) throw `IllegalArgumentException` before anything is sent.

| code | HTTP | meaning |
|---|---|---|
| `INVALID_REQUEST` | 400 | the request was malformed |
| `UNAUTHORIZED` | 401 | missing or wrong API key |
| `INSUFFICIENT_CREDITS` | 402 | the account is out of credits |
| `ROBOTS_DENIED` | 403 | the site's robots.txt forbids it |
| `FORBIDDEN_SCOPE` | 403 | the key may not use this endpoint |
| `JOB_NOT_FOUND` | 404 | no such crawl, batch or monitor |
| `RATE_LIMITED` | 429 | too many requests; see `getRetryAfter()` |
| `EXTRACTION_FAILED` | 500 | extraction could not produce valid output |
| `INTERNAL` | 500 | an unexpected server error, or a non-JSON answer |
| `BLOCKED` | 502 | the target refused us |
| `FETCH_FAILED` | 502 | the target could not be reached |
| `TARGET_ERROR` | 502 | the target answered with its own error |
| `ENGINE_REFUSED` | 503 | the engine declined the work |
| `PROXY_UNAVAILABLE` | 503 | the requested `proxy` mode is not available |
| `SEARCH_UNAVAILABLE` | 503 | search is not available |
| `PLATFORMS_UNAVAILABLE` | 503 | platform lookups are not available |
| `COMPANY_UNAVAILABLE` | 503 | company lookups are not available |
| `TIMEOUT` | 504 | the work did not finish in time (also the client's own deadline) |
| `NETWORK_ERROR` | none | the client could not reach the API at all |

## Cost

Every response carries a `cost` object: how the page was fetched, and whether
it came from cache. Failed requests carry no cost.

## Development

From `sdk/java` in a checkout of the engine repo:

```bash
mvn -B verify
```

The tests run against a local mock server; nothing touches the network.
