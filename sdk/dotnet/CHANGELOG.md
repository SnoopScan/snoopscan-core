# Changelog

## 0.1.0 - 2026-09-27

First release. Targets .NET 8 and .NET 10, with no dependencies beyond the framework.

- Scrape, crawl (start, status, pages, errors, cancel, `CrawlAndWaitAsync`), batch scrape, map and search.
- Extract with a JSON schema or a named template, and the template list.
- Parse from a URL, a file or in-memory content (`ParseUrlAsync`, `ParseFileAsync`, `ParseContentAsync`).
- Products, posts, company and domain lookups; domain report, screen and snapshots (hosted API only).
- Monitors: create, list, get, run, checks and delete.
- `SnoopScanException` with the API's code, message, detail, HTTP status and `Retry-After`.
- Retries for rate limits and gateway failures on calls that are safe to repeat.
- An engine `timeout` in the request body widens that request's HTTP deadline.
- Every call is async and takes a `CancellationToken`; an `HttpClient` can be injected.
