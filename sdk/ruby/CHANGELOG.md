# Changelog

## 0.1.0 - 2026-09-27

First release. Standard library only, Ruby 3.0+.

- `SnoopScan::Client` with scrape, crawl (start, status, pages, errors, cancel, `crawl_and_wait`), batch scrape, map, search, extract and templates, parse (URL, file path or content), products, posts, company, domain, domain report, screen and snapshots, and monitors.
- `Document`, `Cost` and `CrawlJob` types; every other result is a Hash with string keys.
- `SnoopScan::Error` with the API's code, message, detail, HTTP status and `Retry-After`, plus `blocked?`, `target_error?` and `rate_limited?`.
- API key from `SNOOPSCAN_API_KEY` and base URL from `SNOOPSCAN_BASE_URL` by default.
- Retries on 429 always, and on 5xx gateway or `INTERNAL` failures for calls that are safe to repeat.
- A request's engine `timeout` widens the client's HTTP deadline.
