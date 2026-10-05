# Changelog

## 0.1.0 - 2026-09-27

First release. An async client for the whole API:

- Scrape, crawl (start, status, pages, errors, cancel, and `crawl_and_wait`), batch, map and search.
- Extract with a schema or a named template, and the template list.
- Parse from a URL, a file path or bytes in memory.
- Products and posts from a site's own platform endpoint.
- Company, domain, and the hosted-only domain report, screen and snapshots.
- Monitors: create, list, read, run, checks and delete.
- One `Error` type with the API's code, message, detail, HTTP status and `Retry-After`.
- Retries for rate limits and gateway failures on calls that are safe to repeat.
- The engine's `timeout` widens the client's HTTP deadline for that request.
