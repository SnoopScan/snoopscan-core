# snoopscan

Ruby client for SnoopScan, the web scraping API for AI agents.

**Using SnoopScan from an AI chat?** You do not need this package. Paste
`Read and follow https://snoopscan.com/agent-onboarding/SKILL.md` into Claude Code,
Codex, Cursor or any agent, and it sets everything up. You only sign in and
press Approve in your browser.

MIT licensed. The server is AGPL-3.0; a client library must not be, or every
application that imports it inherits the copyleft.

## Install

This package is for your own code. Add it to your project:

```bash
bundle add snoopscan
```

or install it directly:

```bash
gem install snoopscan
```

Needs Ruby 3.0+. No runtime dependencies: the client uses only the standard
library (`net/http` and `json`).

Your key goes in the project's environment as `SNOOPSCAN_API_KEY`: create one
at https://snoopscan.com/app/keys, or ask your coding agent to "get me a
SnoopScan key and put it in .env". The client reads it from there when you
do not pass one.

## Quick start

```ruby
require "snoopscan"

snoop = SnoopScan::Client.new # reads SNOOPSCAN_API_KEY

page = snoop.scrape("https://example.com/")
puts page.markdown

snoop.map("https://example.com/", limit: 100).each do |link|
  puts link["url"]
end

pages = snoop.crawl_and_wait("https://example.com/", limit: 50)
puts "#{pages.size} pages"
```

Options are the API's own names, camelCase included (`onlyMainContent: true`,
`includeSubdomains: true`), and go into the request body as they are. So a
request body from the API docs works unchanged. Results that are not a
`Document` or a `CrawlJob` are plain Hashes with string keys, as `JSON.parse`
gives them.

## Scrape

```ruby
page = snoop.scrape("https://example.com/", formats: %w[markdown html], onlyMainContent: true)

page.markdown               # also html, raw_html, links, json, metadata
page.title                  # metadata["title"]
page.page_type              # "article", "product", ... or "unknown"
page.word_count
page.extraction_confidence  # 0-1
page.suspect?               # confidence below 0.5: cross-check it
page.cost.tier              # how the page was fetched
page.raw                    # the payload exactly as it arrived
```

`raw` is there because the typed readers are a curated view. Anything the API
adds later is in `raw` from day one.

## Crawl

A crawl runs in the background. Start it, then read its status and its pages:

```ruby
job = snoop.crawl("https://example.com/", limit: 500)
job.id

job = snoop.crawl_status(job.id)
puts "#{job.completed} of #{job.total}, #{job.failed} failed"

documents, cursor = snoop.crawl_pages(job.id)          # 50 at a time
more, cursor = snoop.crawl_pages(job.id, cursor: cursor) if cursor

snoop.crawl_errors(job.id)   # [{"url" => ..., "code" => ...}, ...]
snoop.cancel_crawl(job.id)
```

Pages come back in pages of their own, with a cursor, because a 10,000-page
crawl must not arrive as a single JSON body. `crawl_pages` returns
`[documents, next_cursor]`; `next_cursor` is `nil` on the last page.

`crawl_and_wait` does all of that for you and returns every `Document`:

```ruby
pages = snoop.crawl_and_wait("https://example.com/docs", limit: 200,
                             poll_interval: 3, max_wait: 900)
```

It raises a `TIMEOUT` error when the crawl has not finished within `max_wait`
seconds. It is a convenience: for anything large, read pages as they arrive
rather than holding the whole result in memory.

### Polling a crawl yourself

When you want control over the wait:

```ruby
job = snoop.crawl("https://example.com/", limit: 500)
until (job = snoop.crawl_status(job.id)).finished?  # completed, failed or cancelled
  sleep 5
end
```

## Batch

A known list of URLs, scraped as one job:

```ruby
job = snoop.batch_scrape(%w[https://example.com/a https://example.com/b], formats: ["markdown"])
job = snoop.batch_status(job.id)
documents, cursor = snoop.batch_pages(job.id)
```

## Map

Which URLs a site has, without fetching their bodies. Fast and cheap:

```ruby
links = snoop.map("https://example.com/", limit: 1000, includeSubdomains: false)
links.first  # {"url" => ..., "title" => ..., "source" => ...}
```

## Search

```ruby
results = snoop.search("ruby web scraping", limit: 5)
results = snoop.search("ruby web scraping", limit: 5, scrapeOptions: { formats: ["markdown"] })
```

## Extract and templates

Specific fields from pages, validated against a JSON schema:

```ruby
schema = {
  "type" => "object",
  "properties" => { "title" => { "type" => "string" }, "price" => { "type" => "number" } }
}
rows = snoop.extract(["https://shop.example/product/123"], schema, "the sale price, not the list price")
rows.first  # {"url" => ..., "data" => {...}, "confidence" => ..., "error" => nil}
```

Or skip the schema. A template names a kind of page (`product`, `article`,
`jobPosting`, `localBusiness`, `event`, `recipe`) and its fields are the
schema.org names sites already publish, so they usually come straight from
the page's own markup, with no model call:

```ruby
rows = snoop.extract(["https://shop.example/product/123"], template: "product")

snoop.templates.each { |t| puts t["name"], t["fields"] }  # what this deployment offers
```

Give a schema **or** a template, never both: a template *is* a schema.
Passing both, or neither, raises `ArgumentError` before the request is sent.

A row with an `error` means the page genuinely lacked the fields, not that
the request should be retried.

## Parse

A document to markdown: PDF, DOCX, HTML, TXT or Markdown. Exactly one input:

```ruby
snoop.parse(path: "report.pdf")                          # a file on disk
snoop.parse(content: File.binread("a.pdf"), filename: "a.pdf")  # bytes in memory
snoop.parse(content: "# Notes\n\nplain text")            # a string: document.txt
snoop.parse(url: "https://example.com/annual-report.pdf")  # a document on the web
```

Each returns `{"markdown", "url", "kind", "metadata", "cost"}`. Files and
content go up as a multipart upload. A Word document must be uploaded: a
`.docx` URL raises `ArgumentError`, so download it and pass `path:`.

## Platforms

A site that publishes its data as JSON is asked, not crawled:

```ruby
catalog = snoop.products("https://store.example.com")  # Shopify, WooCommerce, Squarespace, Magento
catalog["products"].each { |p| puts p["title"], p["price"], p["currency"], p["available"] }

posts = snoop.posts("https://blog.example.com")  # WordPress, Substack, Squarespace, Discourse; else the feed
puts posts["source"], posts["posts"].size
```

## Company & domain

Two lookups that answer questions a single page can't:

```ruby
lead = snoop.company("acme.com")  # firmographics + contacts, from the site itself
puts lead["company"]["name"], lead["company"]["headcount"]

info = snoop.domain("acme.com")   # registration, DNS, backlinks; not a page fetch
puts info["registration"]["registrar"]
```

`company` takes `contacts: false` to skip contact discovery and return only
firmographics. `domain`'s three lookups are each opt-out: `registration: false`,
`dns: false`, `backlinks: false`.

## Domain report, screen and snapshots

**Hosted API only.** A self-hosted engine has `/v1/domain` but not these.

```ruby
report = snoop.domain_report("acme.com", depth: "buyer", verifyLinks: true)

screen = snoop.domain_screen(%w[acme.com acme.net acme.io], dns: true)  # availability, up to 500

# Read the archived snapshots a report left pending:
snaps = snoop.domain_snapshots("acme.com", years: [2019, 2020])
```

## Monitors

Watch pages for changes on a schedule:

```ruby
m = snoop.create_monitor("Pricing", ["https://example.com/pricing"],
                         intervalMinutes: 60, webhook: "https://hooks.example.com/snoop")
snoop.create_monitor("Home", "https://example.com/")  # one URL is fine too

check = snoop.run_monitor(m["id"])       # a check now: {"counts" => {...}, "pages" => [...]}
snoop.monitor_checks(m["id"], limit: 20) # recent checks
snoop.monitors                           # every monitor
snoop.monitor(m["id"])
snoop.delete_monitor(m["id"])
```

Each page in a check is `same`, `changed` (with a git diff), `new` or `error`.
The webhook `monitor.check.completed` fires only when a check has something to
say.

## Configuration

```ruby
snoop = SnoopScan::Client.new(
  api_key: "sk_...",                   # default: ENV["SNOOPSCAN_API_KEY"]
  base_url: "http://localhost:8099",   # default: ENV["SNOOPSCAN_BASE_URL"], else https://api.snoopscan.com
  timeout: 120,                        # seconds
  max_retries: 2                       # retries after the first attempt; 0 disables
)
```

With no key passed and none in the environment, `Client.new` raises
`ArgumentError` at once, rather than failing on the first request.

**Base URL.** The hosted API is the default. If you run the engine yourself,
set `SNOOPSCAN_BASE_URL=http://localhost:8099` (or wherever it listens), or
pass `base_url:`. Trailing slashes are stripped.

**Timeout.** `timeout` is this client's own HTTP deadline. A `timeout` option
on a request (milliseconds) is the engine's own budget for that request, so
the client widens its deadline to match: the request waits at least the
engine's budget plus 10 seconds, and never less than the client's `timeout`.
Without that, the client could give up just before the engine answered.

**Retries.** A `429` is retried on every call: the rate limiter refused
before anything ran, so repeating is always safe. The client waits the
`Retry-After` seconds (at most 60), else backs off from 0.5 seconds, doubling
up to 8, with a little jitter. A `500`, `502`, `503` or `504` is retried only
when the call is safe to repeat and the engine did not give an answer:

- Safe to repeat: every GET and DELETE, and the POSTs that only read (scrape,
  map, search, extract, parse, products, posts, company and the domain calls).
  Never `crawl`, `batch_scrape`, `create_monitor` or `run_monitor`: repeating
  those could start a second crawl or a duplicate monitor.
- No answer: the body was not the API's JSON envelope (a gateway answered), or
  its code was `INTERNAL`. `BLOCKED`, `TARGET_ERROR` and the like are the
  engine's answer, and asking again repeats the same work for the same answer.

Other 4xx errors, connection failures and timeouts are never retried. When
retries run out, the last error is raised.

**HTTP.** The client uses `Net::HTTP` from the standard library. Extra
`Net::HTTP.start` options (for example `ca_file` or `local_host`) go in
`http_options:`:

```ruby
snoop = SnoopScan::Client.new(http_options: { ca_file: "/etc/ssl/corp-ca.pem" })
```

## Errors

Every failure from the API raises `SnoopScan::Error`, carrying the API's
machine-readable code, so you can branch on what actually happened:

| reader | |
|---|---|
| `code` | the API's code, e.g. `"BLOCKED"` |
| `message` / `to_s` | `"BLOCKED: <message>"` |
| `api_message` | the message alone |
| `detail` | a Hash, empty when the API sent none |
| `status` | the HTTP status, `nil` when there was no response |
| `retry_after` | seconds from `Retry-After`, when the response had one |

Predicates: `blocked?`, `target_error?`, `rate_limited?`.

```ruby
begin
  page = snoop.scrape(url)
rescue SnoopScan::Error => e
  if e.blocked?
    # BLOCKED: the target refused us; retrying as-is will not help
  elsif e.code == "FETCH_FAILED"
    # the target could not be reached; retrying may help
  elsif e.code == "INVALID_REQUEST"
    # our request was wrong; fix it, do not retry
  end
end
```

Bad arguments (both a schema and a template, a `.docx` URL to `parse`, no API
key) raise `ArgumentError` instead, before any request is sent.

| code | HTTP | meaning |
|---|---|---|
| `INVALID_REQUEST` | 400 | schema violation, unknown field, bad URL |
| `UNAUTHORIZED` | 401 | missing or invalid key |
| `INSUFFICIENT_CREDITS` | 402 | the balance is empty; nothing was fetched or charged |
| `ROBOTS_DENIED` | 403 | robots.txt disallows the URL and `respectRobots` is true |
| `FORBIDDEN_SCOPE` | 403 | the key is valid but lacks the scope this endpoint needs |
| `JOB_NOT_FOUND` | 404 | unknown job id |
| `RATE_LIMITED` | 429 | you exceeded your rate limit |
| `EXTRACTION_FAILED` | 500 | the fetch succeeded, extraction produced nothing usable |
| `INTERNAL` | 500 | a server error, or a non-JSON response (see `detail["status_code"]`) |
| `BLOCKED` | 502 | the site blocked the request |
| `FETCH_FAILED` | 502 | network-level failure at the target (DNS, TLS, connection refused) |
| `TARGET_ERROR` | 502 | the target returned 4xx/5xx; its status is in `detail["status_code"]` |
| `ENGINE_REFUSED` | 503 | the engine declined to try; `detail["signal"]` says why; nothing was charged |
| `PROXY_UNAVAILABLE` | 503 | the requested `proxy` mode is not available; nothing was fetched |
| `SEARCH_UNAVAILABLE` | 503 | search could not answer, or cannot honor a requested parameter |
| `PLATFORMS_UNAVAILABLE` | 503 | platform shortcuts are not part of this deployment |
| `COMPANY_UNAVAILABLE` | 503 | company enrichment is not part of this deployment |
| `TIMEOUT` | 504 | the fetch exceeded `timeout`; also this client's own deadline |
| `NETWORK_ERROR` | none | client side: the API could not be reached |

## Cost

Every response carries a `cost` object: how the page was fetched, and whether
it came from cache. Failed requests carry no cost.

On a `Document`, `cost` is a `SnoopScan::Cost`.

## Development

From `sdk/ruby` in a checkout of the engine repo, with Ruby 3.0 or later:

```bash
rake test
```

or, without Rake:

```bash
ruby -Ilib -Itest -e 'Dir["test/**/*_test.rb"].each { |f| require_relative f }'
```

The tests run against a small HTTP server on `127.0.0.1` started by the tests
themselves. They need no network and no API key.
