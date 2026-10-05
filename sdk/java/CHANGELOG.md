# Changelog

## 0.1.0 - 2026-09-27

First release.

- Synchronous client built on the JDK's `java.net.http.HttpClient`, Java 11+,
  with Gson as the only runtime dependency.
- Every endpoint: scrape, crawl (start, status, pages, errors, cancel,
  `crawlAndWait`), batch, map, search, extract and templates, parse (URL,
  file or in-memory content), products, posts, company, domain, domain
  report / screen / snapshots, and monitors.
- Typed `Document`, `Cost`, `CrawlJob`, `CrawlPage` and `MapLink`; generic
  results as `Map<String, Object>`.
- `SnoopScanException` with the API's code, message, detail, HTTP status and
  `Retry-After`.
- Retries on rate limits and gateway errors for calls that are safe to repeat.
- The HTTP deadline widens to cover an engine `timeout` in the request body.
