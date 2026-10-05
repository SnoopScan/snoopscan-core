# SnoopScan

.NET client for SnoopScan, the web scraping API for AI agents.

**Using SnoopScan from an AI chat?** You do not need this package. Paste
`Read and follow https://snoopscan.com/agent-onboarding/SKILL.md` into Claude Code,
Codex, Cursor or any agent, and it sets everything up. You only sign in and
press Approve in your browser.

MIT licensed. The server is AGPL-3.0; a client library must not be, or every
application that imports it inherits the copyleft.

## Install

This package is for your own code. Add it to your project:

```bash
dotnet add package SnoopScan
```

Needs .NET 8 or later. It has no dependencies beyond the framework itself:
`HttpClient` and `System.Text.Json`.

Your key goes in the project's environment as `SNOOPSCAN_API_KEY`: create one
at https://snoopscan.com/app/keys, or ask your coding agent to "get me a
SnoopScan key and put it in .env".

## Quick start

```csharp
using SnoopScan;

using var snoop = new SnoopScanClient(); // reads SNOOPSCAN_API_KEY

var page = await snoop.ScrapeAsync("https://example.com/");
Console.WriteLine(page.Markdown);

foreach (var link in await snoop.MapAsync("https://example.com/",
             new Dictionary<string, object?> { ["limit"] = 100 }))
{
    Console.WriteLine(link.Url);
}

var pages = await snoop.CrawlAndWaitAsync("https://example.com/",
    new Dictionary<string, object?> { ["limit"] = 50 });
Console.WriteLine($"{pages.Count} pages");
```

Every call is async, returns a `Task`, and takes a trailing
`CancellationToken`. Options are a dictionary keyed by the API's own
camelCase names (`formats`, `onlyMainContent`, `limit`, `scrapeOptions`,
`maxTier`, `intervalMinutes`, `webhook` ...) and are merged into the request
body as they are, so a request body from the API docs works unchanged. Values
are serialized with `System.Text.Json`: strings, numbers, booleans, arrays,
nested dictionaries and `JsonNode` values all work.

Generic results are `JsonObject` (from `System.Text.Json.Nodes`), or
`IReadOnlyList<JsonObject>` for lists. Pages come back as a typed `Document`.

## Scrape

```csharp
var page = await snoop.ScrapeAsync("https://example.com/pricing", new Dictionary<string, object?>
{
    ["formats"] = new[] { "markdown", "links" },
    ["onlyMainContent"] = true,
});

Console.WriteLine(page.Title);
Console.WriteLine(page.PageType);   // "article", "product", ... or "unknown"
Console.WriteLine(page.Cost.Tier);  // how the page was fetched
if (page.IsSuspect)                 // extraction confidence below 0.5
{
    // cross-check it before relying on it
}
```

A `Document` has `Markdown`, `Html`, `RawHtml`, `Links`, `Json`, `Metadata`,
`Cost` and `Raw`. `Raw` is the payload exactly as it arrived, so a field the
API adds later is never lost to parsing.

## Crawl

```csharp
var job = await snoop.CrawlAsync("https://example.com/", new Dictionary<string, object?> { ["limit"] = 500 });
var status = await snoop.CrawlStatusAsync(job.Id);       // Total, Completed, Failed, IsFinished

string? cursor = null;
do
{
    var page = await snoop.CrawlPagesAsync(job.Id, cursor); // 50 documents per page by default
    foreach (var doc in page.Documents) Console.WriteLine(doc.Url);
    cursor = page.NextCursor;
} while (cursor is not null);

var errors = await snoop.CrawlErrorsAsync(job.Id);       // URLs that could not be fetched, and why
await snoop.CancelCrawlAsync(job.Id);
```

Results are paginated rather than returned inline because a 10,000-page
crawl must not arrive as a single JSON body.

`CrawlAndWaitAsync` starts a crawl, waits for it, and reads every page. It
polls every 3 seconds and gives up after 900 seconds with a `TIMEOUT` error;
both are parameters. It is a convenience: for anything large, read pages as
they arrive rather than holding the whole result in memory.

```csharp
var docs = await snoop.CrawlAndWaitAsync("https://example.com/docs/",
    new Dictionary<string, object?> { ["limit"] = 200 },
    pollInterval: TimeSpan.FromSeconds(5),
    maxWait: TimeSpan.FromMinutes(30));
```

### Polling a crawl yourself

```csharp
var job = await snoop.CrawlAsync("https://example.com/", new Dictionary<string, object?> { ["limit"] = 500 });
while (!(job = await snoop.CrawlStatusAsync(job.Id)).IsFinished) // completed, failed or cancelled
{
    await Task.Delay(TimeSpan.FromSeconds(5));
}
```

## Batch

Scrape a known list of URLs as one job:

```csharp
var job = await snoop.BatchScrapeAsync(new[] { "https://a.example/", "https://b.example/" });
var status = await snoop.BatchStatusAsync(job.Id);
var first = await snoop.BatchPagesAsync(job.Id);         // same paging as CrawlPagesAsync
```

## Map

Discover which URLs a site has without fetching page bodies. Fast and cheap:

```csharp
var links = await snoop.MapAsync("https://example.com/", new Dictionary<string, object?> { ["search"] = "pricing" });
foreach (var link in links) Console.WriteLine($"{link.Url} {link.Title} ({link.Source})");
```

## Search

```csharp
var results = await snoop.SearchAsync("web scraping api", new Dictionary<string, object?> { ["limit"] = 5 });
```

## Extract and templates

Structured fields across pages. Give your own JSON schema **or** a named
template, never both: a template *is* a schema. Passing both, or neither,
throws `ArgumentException` before the request is sent.

```csharp
var schema = new JsonObject
{
    ["type"] = "object",
    ["properties"] = new JsonObject { ["price"] = new JsonObject { ["type"] = "number" } },
};
var rows = await snoop.ExtractAsync(new[] { "https://shop.example/p/1" }, schema, prompt: "the sale price");

var products = await snoop.ExtractAsync(new[] { "https://shop.example/p/1" }, template: "product");
Console.WriteLine(products[0]["data"]);  // { name, price, currency, ... }

foreach (var t in await snoop.TemplatesAsync())       // what this deployment offers
    Console.WriteLine($"{t["name"]} {t["fields"]}");
```

A template names a kind of page (`product`, `article`, `jobPosting`,
`localBusiness`, `event`, `recipe`), and its fields are the schema.org names
sites already publish, so they usually come straight from the page's own
markup with no model call. Each row is `{url, data, confidence, error}`; a row
with an `error` means the page lacked the fields, not that the call should be
retried.

## Parse

Turn a document into markdown: PDF, DOCX, XLSX, HTML or text. There are three
methods rather than one method with three optional inputs, so the compiler
catches a call that gives none or two:

```csharp
var fromWeb  = await snoop.ParseUrlAsync("https://example.com/report.pdf");
var fromDisk = await snoop.ParseFileAsync("contract.docx");
var fromMem  = await snoop.ParseContentAsync(pdfBytes, "report.pdf");   // byte[]
var fromText = await snoop.ParseContentAsync("<h1>Hi</h1>", "page.html"); // string

Console.WriteLine(fromDisk["markdown"]);
```

A file or in-memory document is uploaded as it is (binary-safe). A URL is
fetched like any scrape and comes back in the same
shape. A Word document is read from a file, not a URL: `ParseUrlAsync`
refuses a `.docx` URL, so download it and use `ParseFileAsync`. The default
filename is `document.txt` for a string and `document` for bytes; pass a name
so the engine knows the format.

## Platforms

A site that publishes its data as JSON is asked, not crawled:

```csharp
var catalog = await snoop.ProductsAsync("https://store.example.com"); // Shopify, WooCommerce, Squarespace, Magento
foreach (var p in catalog["products"]!.AsArray())
    Console.WriteLine($"{p!["title"]} {p["price"]} {p["currency"]}");

var posts = await snoop.PostsAsync("https://blog.example.com"); // WordPress, Substack, Squarespace, Discourse; else the feed
Console.WriteLine(posts["source"]);
```

## Company & domain

Two lookups that answer questions a single page can't:

```csharp
var lead = await snoop.CompanyAsync("acme.com"); // firmographics + contacts, from the site itself
Console.WriteLine(lead["company"]?["name"]);

var info = await snoop.DomainAsync("acme.com");  // registration, DNS, backlinks: not a page fetch
Console.WriteLine(info["registration"]?["registrar"]);
```

`CompanyAsync` takes `["contacts"] = false` to return only firmographics.
`DomainAsync`'s three lookups are each opt-out (`registration`, `dns`,
`backlinks` set to `false`), since a caller asking about a domain usually wants
all of it.

## Domain report, screen and snapshots

**Hosted API only.** A self-hosted engine has `/v1/domain` but not these.

```csharp
var report = await snoop.DomainReportAsync("example.com",
    new Dictionary<string, object?> { ["depth"] = "buyer", ["snapshots"] = 6, ["verifyLinks"] = 20 });

var screen = await snoop.DomainScreenAsync(new[] { "a.com", "b.net" },
    new Dictionary<string, object?> { ["dns"] = true });

var snaps = await snoop.DomainSnapshotsAsync("example.com",
    new Dictionary<string, object?> { ["years"] = new[] { 2014, 2019 } });
```

## Monitors

Watch pages for changes on a schedule:

```csharp
var m = await snoop.CreateMonitorAsync("Pricing", new[] { "https://example.com/pricing" },
    new Dictionary<string, object?> { ["intervalMinutes"] = 60, ["webhook"] = "https://hooks.example.com/snoop" });
var id = (string)m["id"]!;

var check = await snoop.RunMonitorAsync(id);   // a check now: {counts, pages}
var recent = await snoop.MonitorChecksAsync(id);
var all = await snoop.MonitorsAsync();
var one = await snoop.MonitorAsync(id);
await snoop.DeleteMonitorAsync(id);
```

`CreateMonitorAsync` also takes a single URL string. Each page in a check is
`same`, `changed` (with a git diff), `new` or `error`. The webhook
`monitor.check.completed` fires only when a check has something to say.

## Configuration

```csharp
using var snoop = new SnoopScanClient(new SnoopScanOptions
{
    ApiKey = "sk_...",                       // else SNOOPSCAN_API_KEY
    BaseUrl = "http://localhost:8099",       // else SNOOPSCAN_BASE_URL, else https://api.snoopscan.com
    Timeout = TimeSpan.FromSeconds(120),
    MaxRetries = 2,
});
```

`new SnoopScanClient("sk_...")` is the short form for a key and every other
default. With no key passed and none in the environment, the constructor
throws `ArgumentException`.

**Base URL.** Defaults to the hosted API, `https://api.snoopscan.com`. Set
`SNOOPSCAN_BASE_URL` or `BaseUrl` to point elsewhere; a self-hosted engine is
usually `http://localhost:8099`. Trailing slashes are removed.

**Timeout.** The client's own deadline for one request, 120 seconds by
default. The `timeout` option in a request body is a different clock: the
engine's own budget, in milliseconds. When a request carries one, that
request's deadline becomes the larger of the client timeout and the engine
timeout plus 10 seconds, so the client never gives up before the engine's own
answer arrives. It is never narrower than the client timeout.

**Retries.** Up to `MaxRetries` retries after the first attempt (2 by
default, 0 disables them):

- HTTP 429 is retried on every call. The rate limiter refused before anything
  ran, so repeating is always safe. The client waits `Retry-After` seconds
  (capped at 60) when the response gives it.
- HTTP 500, 502, 503 and 504 are retried only when the call is safe to repeat
  and the failure is not the engine's answer. Safe means every GET and DELETE
  and the POSTs that read; `CrawlAsync`, `BatchScrapeAsync`,
  `CreateMonitorAsync` and `RunMonitorAsync` are never retried on a 5xx,
  because repeating them could start a second crawl or create a duplicate
  monitor. And only a gateway's non-JSON answer or an `INTERNAL` error is
  retried: `BLOCKED`, `TARGET_ERROR`, `FETCH_FAILED` and the rest are the
  engine's verdict, and repeating them repeats the same work for the same
  answer.
- Other 4xx errors, network failures and timeouts are never retried.

Backoff is 0.5 s, 1 s, 2 s ... capped at 8 s, plus up to 25% jitter. When the
retries run out, the last error is thrown.

**Custom HTTP client.** Pass your own `HttpClient` for a proxy, a custom
handler or a test double. The SnoopScan client does not dispose an
`HttpClient` you pass. Its own `HttpClient.Timeout` (100 seconds by default)
still applies, so set it to `Timeout.InfiniteTimeSpan` and let the SnoopScan
deadline govern:

```csharp
var http = new HttpClient(myHandler) { Timeout = Timeout.InfiniteTimeSpan };
using var snoop = new SnoopScanClient(new SnoopScanOptions { ApiKey = key }, http);
```

**Cancellation.** Cancelling your `CancellationToken` throws
`OperationCanceledException`, as usual in .NET. Only the client's own deadline
is reported as a `TIMEOUT` error.

## Errors

Every API failure throws `SnoopScanException`. The Python and JavaScript
clients call it `SnoopScanError`; .NET names exception types with an
`Exception` suffix. It carries:

- `Code`: the API's machine-readable code, such as `BLOCKED`
- `ApiMessage`: the message alone (`Message` is `"CODE: message"`)
- `Detail`: a `JsonObject`, empty when the API sent none
- `Status`: the HTTP status, or null when no response arrived
- `RetryAfter`: the `Retry-After` wait, when the response had one
- `IsBlocked`, `IsTargetError`, `IsRateLimited`

Invalid arguments (both or neither of schema and template, an empty parse
input, a `.docx` URL) throw `ArgumentException` before any request is sent.

```csharp
try
{
    var page = await snoop.ScrapeAsync(url);
}
catch (SnoopScanException e) when (e.IsBlocked)
{
    // BLOCKED: the target refused us; retrying as-is will not help
}
catch (SnoopScanException e) when (e.Code == "FETCH_FAILED")
{
    // the target could not be reached; retrying later may help
}
catch (SnoopScanException e) when (e.Code == "INVALID_REQUEST")
{
    // our request was wrong; fix it, do not retry
}
```

| Code | HTTP | Meaning |
|---|---|---|
| `INVALID_REQUEST` | 400 | Schema violation, unknown field, bad URL |
| `UNAUTHORIZED` | 401 | Missing or invalid key |
| `INSUFFICIENT_CREDITS` | 402 | The balance is empty. Nothing was fetched or charged |
| `ROBOTS_DENIED` | 403 | robots.txt disallows the URL and `respectRobots` is true |
| `FORBIDDEN_SCOPE` | 403 | The key is valid but lacks the scope this endpoint needs |
| `JOB_NOT_FOUND` | 404 | Unknown job id |
| `RATE_LIMITED` | 429 | You exceeded your rate limit; see `RetryAfter` |
| `EXTRACTION_FAILED` | 500 | The fetch succeeded, but extraction produced nothing usable |
| `INTERNAL` | 500 | Unhandled on our side, or a non-JSON answer from something in front of the API |
| `BLOCKED` | 502 | The site blocked the request |
| `FETCH_FAILED` | 502 | Network-level failure reaching the target (DNS, TLS, connection refused) |
| `TARGET_ERROR` | 502 | The target returned a 4xx or 5xx; its status is in `Detail["status_code"]` |
| `ENGINE_REFUSED` | 503 | The engine declined to try; `Detail["signal"]` says why. Nothing was charged |
| `PROXY_UNAVAILABLE` | 503 | The requested `proxy` mode is not available. Nothing was fetched |
| `SEARCH_UNAVAILABLE` | 503 | No search source could answer, or none can honor a requested parameter |
| `PLATFORMS_UNAVAILABLE` | 503 | Products and posts are not part of this deployment |
| `COMPANY_UNAVAILABLE` | 503 | Company lookup is not part of this deployment |
| `TIMEOUT` | 504 | The fetch exceeded its `timeout`; also the client's own deadline and `CrawlAndWaitAsync`'s `maxWait` |
| `NETWORK_ERROR` | none | Client-side: the API could not be reached (connection, DNS or TLS failure) |

## Cost

Every response carries a `cost` object: how the page was fetched, and whether
it came from cache. Failed requests carry no cost.

## Development

From a checkout of the engine repo:

```bash
cd sdk/dotnet
dotnet build -c Release
dotnet test -c Release
```

The tests run against a mocked `HttpMessageHandler`, so they need no key and
no network.
