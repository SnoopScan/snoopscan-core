# Changelog

## 0.1.0 - 2026-09-27

First release. Covers the whole API:

- `scrape`, with a `Document` struct and its cost.
- Crawls: `crawl`, `crawl_status`, `crawl_pages`, `crawl_errors`, `cancel_crawl` and `crawl_and_wait`.
- Batches: `batch_scrape`, `batch_status`, `batch_pages`.
- `map`, `search`, `extract` (schema or template), `templates` and `parse` (URL, path or content).
- `products`, `posts`, `company`, `domain`, and the hosted-only `domain_report`, `domain_screen` and `domain_snapshots`.
- Monitors: `create_monitor`, `monitors`, `monitor`, `delete_monitor`, `run_monitor`, `monitor_checks`.
- `{:ok, _}` / `{:error, %SnoopScan.Error{}}` results, with bang variants that raise.
- Retries on 429, and on 5xx for calls that are safe to repeat; an engine `timeout` widens the HTTP deadline.
