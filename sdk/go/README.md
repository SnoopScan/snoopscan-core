# snoopscan

Go client for SnoopScan, the web scraping API for AI agents.

**Using SnoopScan from an AI chat?** You do not need this package. Paste
`Read and follow https://snoopscan.com/agent-onboarding/SKILL.md` into Claude Code,
Codex, Cursor or any agent, and it sets everything up. You only sign in and
press Approve in your browser.

MIT licensed. The server is AGPL-3.0; a client library must not be, or every
application that imports it inherits the copyleft.

## Install

This package is for your own code. Add it to your module:

```bash
go get github.com/SnoopScan/snoopscan-core/sdk/go
```

Needs Go 1.22+. Standard library only: no dependencies to audit. The import
path ends in `go`, but the package name is `snoopscan`, so import it with that
name:

```go
import snoopscan "github.com/SnoopScan/snoopscan-core/sdk/go"
```

Your key goes in the project's environment as `SNOOPSCAN_API_KEY`: create one
at https://snoopscan.com/app/keys, or ask your coding agent to "get me a
SnoopScan key and put it in .env".

## Quick start

```go
ctx := context.Background()

client, err := snoopscan.NewClient() // reads SNOOPSCAN_API_KEY
if err != nil {
	log.Fatal(err)
}

page, err := client.Scrape(ctx, "https://example.com/", nil)
if err != nil {
	log.Fatal(err)
}
fmt.Println(page.Markdown)

links, err := client.Map(ctx, "https://example.com/", snoopscan.Options{"limit": 100})
for _, link := range links {
	fmt.Println(link.URL)
}

pages, err := client.CrawlAndWait(ctx, "https://example.com/", snoopscan.Options{"limit": 50}, nil)
fmt.Println(len(pages), "pages")
```

Every method takes a `context.Context` first. Optional fields go in
`snoopscan.Options`, a `map[string]any` whose keys are the API's own names
(`formats`, `onlyMainContent`, `limit`, `scrapeOptions`, `maxTier` ...), so an
existing request body works unchanged. `nil` is fine when there are none.
Generic results come back as `map[string]any`.

## Scrape

```go
page, err := client.Scrape(ctx, "https://example.com/pricing", snoopscan.Options{
	"formats":         []string{"markdown", "html"},
	"onlyMainContent": true,
})
fmt.Println(page.Title(), page.PageType(), page.WordCount())
if page.IsSuspect() { // ExtractionConfidence() below 0.5: cross-check it
	fmt.Println("low confidence")
}
fmt.Println(page.Raw["metadata"]) // the payload exactly as it arrived
```

A `Document` has `Markdown`, `HTML`, `RawHTML`, `Links`, `JSON`, `Metadata`,
`Cost` and `Raw`, plus the accessors `Title()`, `URL()`, `PageType()`
(`"unknown"` when absent), `WordCount()`, `ExtractionConfidence()` and
`IsSuspect()`.

## Crawl

```go
job, err := client.Crawl(ctx, "https://example.com/docs", snoopscan.Options{"limit": 500})
job, err = client.CrawlStatus(ctx, job.ID)                   // Total, Completed, Failed, Finished
docs, next, err := client.CrawlPages(ctx, job.ID, "", 50)    // next is "" on the last page
docs, next, err = client.CrawlPages(ctx, job.ID, next, 50)
failures, err := client.CrawlErrors(ctx, job.ID)             // the URLs it could not fetch, and why
job, err = client.CancelCrawl(ctx, job.ID)
```

`CrawlAndWait` starts a crawl, waits for it and reads every page:

```go
pages, err := client.CrawlAndWait(ctx, "https://example.com/", snoopscan.Options{"limit": 50},
	&snoopscan.WaitOptions{PollInterval: 5 * time.Second, MaxWait: 10 * time.Minute})
```

`nil` wait options mean a 3 second poll and a 900 second limit. Past the limit
it returns a `TIMEOUT` error and the crawl keeps running. It is a convenience:
for anything large, read pages as they arrive rather than holding the whole
result in memory.

### Polling a crawl yourself

When you want control over the wait:

```go
job, err := client.Crawl(ctx, "https://example.com/", snoopscan.Options{"limit": 500})
for err == nil && !job.Finished { // completed, failed or cancelled
	time.Sleep(5 * time.Second)
	job, err = client.CrawlStatus(ctx, job.ID)
}
```

## Batch

Many URLs, one job, with the same lifecycle as a crawl:

```go
job, err := client.BatchScrape(ctx, []string{"https://a.example/1", "https://b.example/2"},
	snoopscan.Options{"maxConcurrency": 10})
job, err = client.BatchStatus(ctx, job.ID)
docs, next, err := client.BatchPages(ctx, job.ID, "", 50)
```

## Map

Discover which URLs a site has without fetching page bodies. Fast and cheap.

```go
links, err := client.Map(ctx, "https://example.com/", snoopscan.Options{"search": "pricing"})
for _, link := range links {
	fmt.Println(link.URL, link.Title, link.Source) // Source: sitemap, links, platform ...
}
```

## Search

```go
results, err := client.Search(ctx, "open source web scraping", snoopscan.Options{"limit": 5})
```

## Extract and Templates

Structured fields across one or more pages. Give your own schema:

```go
rows, err := client.Extract(ctx, snoopscan.ExtractParams{
	URLs: []string{"https://shop.example/product/123"},
	Schema: map[string]any{
		"type":       "object",
		"properties": map[string]any{"price": map[string]any{"type": "number"}},
	},
	Prompt: "the sale price, not the list price",
})
```

Or a named template. A template names a kind of page (`product`, `article`,
`jobPosting`, `localBusiness`, `event`, `recipe`), and its fields are the
schema.org names sites already publish, so they usually come straight from
the page's own markup, with no model call.

```go
rows, err := client.Extract(ctx, snoopscan.ExtractParams{
	URLs:     []string{"https://shop.example/product/123"},
	Template: "product",
})
fmt.Println(rows[0]["data"]) // {name, price, currency, ...}

templates, err := client.Templates(ctx) // what this deployment offers
```

Give a `Schema` **or** a `Template`, never both: a template *is* a schema.
Passing both, or neither, returns an `INVALID_REQUEST` error before the
request is sent. Each row is `{url, data, confidence, error}`; a row with an
`error` means the page genuinely lacked the fields, not that the request
should be retried.

## Parse

Turn a document into markdown: PDF, DOCX, HTML, TXT or Markdown. Set exactly
one of `URL`, `Path` or `Content`:

```go
out, err := client.Parse(ctx, snoopscan.ParseInput{Path: "report.pdf"})
out, err = client.Parse(ctx, snoopscan.ParseInput{Content: data, Filename: "notes.txt"})
out, err = client.Parse(ctx, snoopscan.ParseInput{URL: "https://example.com/paper.pdf"})
fmt.Println(out["markdown"])
```

A file is uploaded as it is, so a PDF survives the trip. `Filename` says what
kind of document `Content` is (default `document`). A URL is fetched by the
engine and answers in the same shape as an upload. A Word document (`.docx`)
is read from a file, not a URL: download it and pass a path.

## Platforms

A site that publishes its data as JSON is asked, not crawled:

```go
catalog, err := client.Products(ctx, "https://store.example.com", nil) // Shopify, WooCommerce, Squarespace, Magento
posts, err := client.Posts(ctx, "https://blog.example.com", nil)         // WordPress, Substack, Squarespace, Discourse; else the feed
```

## Company & domain

Two lookups that answer questions a single page cannot:

```go
lead, err := client.Company(ctx, "acme.com", nil) // firmographics + contacts, from the site itself
info, err := client.Domain(ctx, "acme.com", nil)  // registration, DNS, backlinks: not a page fetch
```

`Company` takes `{"contacts": false}` to skip contact discovery. `Domain`'s
three lookups are each opt-out: `"registration": false`, `"dns": false`,
`"backlinks": false`.

## Domain report, screen and snapshots

**Hosted API only.** A self-hosted engine has `/v1/domain` but not these.

```go
report, err := client.DomainReport(ctx, "example.com", snoopscan.Options{"depth": "buyer"})
screen, err := client.DomainScreen(ctx, []string{"example.com", "example-shop.io"}, snoopscan.Options{"dns": true})
more, err := client.DomainSnapshots(ctx, "example.com", snoopscan.Options{"years": []int{2014, 2019}})
```

A report marks archived snapshots it has not read yet as pending;
`DomainSnapshots` reads them.

## Monitors

Watch pages for changes on a schedule:

```go
m, err := client.CreateMonitor(ctx, "Pricing", []string{"https://example.com/pricing"}, snoopscan.Options{
	"intervalMinutes": 60,
	"webhook":         "https://hooks.example.com/snoop",
})
id := m["id"].(string)
check, err := client.RunMonitor(ctx, id)        // a check now: {counts, pages}
checks, err := client.MonitorChecks(ctx, id, 20) // recent checks
all, err := client.Monitors(ctx)
one, err := client.Monitor(ctx, id)
err = client.DeleteMonitor(ctx, id)
```

`CreateMonitor` always sends the pages as a `urls` list, even for one page.
Each page in a check is `same`, `changed` (with a diff), `new` or `error`.
The webhook `monitor.check.completed` fires only when a check has something
to say.

## Configuration

```go
client, err := snoopscan.NewClient(
	snoopscan.WithAPIKey("sk_..."),                     // default: SNOOPSCAN_API_KEY
	snoopscan.WithBaseURL("http://localhost:8099"),     // default: SNOOPSCAN_BASE_URL, else https://api.snoopscan.com
	snoopscan.WithTimeout(60*time.Second),              // default: 120s
	snoopscan.WithMaxRetries(2),                        // default: 2; 0 disables
	snoopscan.WithHTTPClient(&http.Client{Transport: t}), // default: a plain http.Client
)
```

With no key given and `SNOOPSCAN_API_KEY` unset, `NewClient` returns an error
saying so.

**Base URL.** The hosted API is the default. A self-hosted engine usually runs
at `http://localhost:8099`: set `SNOOPSCAN_BASE_URL` or pass `WithBaseURL`.
Trailing slashes are stripped.

**Timeout.** The client's own deadline for one request, applied through the
request's context. A request body's `timeout` field is a different clock: the
engine's own budget, in milliseconds. When you pass one, that request's
deadline widens to the engine's budget plus 10 seconds, so the client never
gives up before the engine answers. It is never narrowed below the client
timeout.

**Retries.** A rate-limited request (HTTP 429) is retried on every call,
since the limiter refused before anything ran; a numeric `Retry-After` is
honored, up to 60 seconds. A 500, 502, 503 or 504 is retried only on a call
that is safe to repeat (every GET and DELETE, and the POSTs that only read),
and only when a gateway answered instead of the API, or the API said
`INTERNAL`. `Crawl`, `BatchScrape`, `CreateMonitor` and `RunMonitor` are
never retried on a 5xx: a repeat could start a second crawl or a duplicate
monitor. Engine answers such as `BLOCKED` or `TARGET_ERROR` are not retried
either, since the same work would give the same answer. Waits back off from
0.5 seconds, doubling to at most 8, with a little jitter. When retries run
out you get the last error.

**HTTP client.** `WithHTTPClient` takes any `*http.Client`: a custom
transport, an outbound proxy, a test double. Its own `Timeout` can stay zero.

## Errors

Every failure is a `*snoopscan.Error` carrying the API's machine-readable
code, so callers can branch on what actually happened. It has `Code`,
`Message`, `Detail` (never nil), `Status` (the HTTP status, 0 when there was
no response) and `RetryAfter`, plus `IsBlocked()`, `IsTargetError()` and
`IsRateLimited()`. `Error()` reads `CODE: message`.

```go
page, err := client.Scrape(ctx, url, nil)
var apiErr *snoopscan.Error
if errors.As(err, &apiErr) {
	switch {
	case apiErr.IsBlocked():
		// BLOCKED: the target refused us; retrying as-is will not help
	case apiErr.Code == snoopscan.CodeFetchFailed:
		// the target could not be reached; retrying may help
	case apiErr.Code == snoopscan.CodeInvalidRequest:
		// our request was wrong; fix it, do not retry
	}
}
```

Arguments the client can check itself (an extract with both schema and
template, a parse with two inputs, an empty id) return `INVALID_REQUEST`
before any request is sent. Cancelling your own context returns the
context's error (`context.Canceled` or `context.DeadlineExceeded`).

| code | HTTP | meaning |
|---|---|---|
| `INVALID_REQUEST` | 400 | Schema violation, unknown field, bad URL. Fix it, do not retry |
| `UNAUTHORIZED` | 401 | Missing or invalid key |
| `INSUFFICIENT_CREDITS` | 402 | The balance is empty. Nothing was fetched or charged |
| `ROBOTS_DENIED` | 403 | robots.txt disallows the URL and `respectRobots` is true |
| `FORBIDDEN_SCOPE` | 403 | The key is valid but lacks the scope this endpoint needs |
| `JOB_NOT_FOUND` | 404 | Unknown job id |
| `RATE_LIMITED` | 429 | You exceeded your rate limit; see `RetryAfter` |
| `EXTRACTION_FAILED` | 500 | The fetch succeeded, extraction produced nothing usable |
| `INTERNAL` | 500 | Unhandled server error, or a non-JSON answer from a gateway (`detail.status_code`) |
| `BLOCKED` | 502 | The site blocked the request |
| `FETCH_FAILED` | 502 | Network-level failure reaching the target (DNS, TLS, connection refused) |
| `TARGET_ERROR` | 502 | The target returned a 4xx or 5xx; its status is in `detail.status_code` |
| `ENGINE_REFUSED` | 503 | The engine declined to try; `detail.signal` says why. Nothing was charged |
| `PROXY_UNAVAILABLE` | 503 | The requested `proxy` mode is not available. Nothing was fetched |
| `SEARCH_UNAVAILABLE` | 503 | No search source could answer, or none can honor a requested parameter |
| `PLATFORMS_UNAVAILABLE` | 503 | Platform shortcuts are not part of this deployment |
| `COMPANY_UNAVAILABLE` | 503 | Company enrichment is not part of this deployment |
| `TIMEOUT` | 504 | The fetch exceeded `timeout`, or this client's own deadline passed |
| `NETWORK_ERROR` | none | Client-side: the API itself could not be reached (DNS, connection, TLS) |

## Cost

Every response carries a `cost` object: how the page was fetched, and whether
it came from cache. Failed requests carry no cost.

## Development

From a checkout of the engine repo:

```bash
cd sdk/go
go vet ./...
go test ./... -race
```

The tests run against a local mock server and never touch the network.
