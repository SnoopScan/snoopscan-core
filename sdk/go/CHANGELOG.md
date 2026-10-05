# Changelog

## 0.1.0 - 2026-09-27

First release. The whole SnoopScan API from Go, standard library only:

- Scrape, crawl (start, status, pages, errors, cancel, and a blocking `CrawlAndWait`), batch scrape, map and search.
- Extract with your own schema or a named template, and the template list.
- Parse a document from a URL, a file path or bytes in memory.
- Products, posts, company and domain lookups, plus the hosted-only domain report, screen and snapshots.
- Monitors: create, list, get, run, read checks and delete.
- One `*snoopscan.Error` type with the API's code, message, detail, HTTP status and `Retry-After`.
- Safe retries: 429 on every call, gateway and `INTERNAL` 5xx only on calls that are safe to repeat, with capped exponential backoff.
- An engine `timeout` in the request widens the client's own deadline.
- Configuration from options or `SNOOPSCAN_API_KEY` / `SNOOPSCAN_BASE_URL`, with an injectable `*http.Client`.
