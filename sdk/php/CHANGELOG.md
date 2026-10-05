# Changelog

## 0.1.0 - 2026-09-27

First release. Covers the whole API:

- Scrape, crawl (start, status, pages, errors, cancel, `crawlAndWait`), batch scrape and map.
- Search, extract (your own schema or a named template), templates and parse (URL, file or content).
- Platforms (`products`, `posts`), company, domain, and the hosted-only domain report, screen and snapshots.
- Monitors: create, list, read, run, checks and delete.
- Typed `Document`, `Cost` and `CrawlJob`; generic results as arrays.
- `SnoopScanException` with the API's code, detail, HTTP status and `Retry-After`.
- Retries for rate limits and gateway failures on calls that are safe to repeat; the engine's `timeout` widens the HTTP deadline.
- API key and base URL from `SNOOPSCAN_API_KEY` and `SNOOPSCAN_BASE_URL`. No runtime dependencies beyond the curl and json extensions.
