# snoopscan

Elixir client for SnoopScan, the web scraping API for AI agents.

**Using SnoopScan from an AI chat?** You do not need this package. Paste
`Read and follow https://snoopscan.com/agent-onboarding/SKILL.md` into Claude Code,
Codex, Cursor or any agent, and it sets everything up. You only sign in and
press Approve in your browser.

MIT licensed. The server is AGPL-3.0; a client library must not be, or every
application that imports it inherits the copyleft.

## Install

This package is for your own code. Add it to the deps in `mix.exs`:

```elixir
def deps do
  [
    {:snoopscan, "~> 0.1"}
  ]
end
```

Then run `mix deps.get`. Needs Elixir 1.15+. The only runtime dependency is
[Req](https://hex.pm/packages/req).

Your key goes in the project's environment as `SNOOPSCAN_API_KEY`: create one
at https://snoopscan.com/app/keys, or ask your coding agent to "get me a
SnoopScan key and put it in .env".

## Quick start

```elixir
client = SnoopScan.new()  # reads SNOOPSCAN_API_KEY

{:ok, page} = SnoopScan.scrape(client, "https://example.com/")
IO.puts(page.markdown)

{:ok, links} = SnoopScan.map(client, "https://example.com/", limit: 100)
for link <- links, do: IO.puts(link["url"])

{:ok, pages} = SnoopScan.crawl_and_wait(client, "https://example.com/", limit: 50)
IO.puts("#{length(pages)} pages")
```

Every function takes the client first and returns `{:ok, result}` or
`{:error, %SnoopScan.Error{}}`, so it fits a `with` chain. Each one also has a
bang variant that returns the result or raises the error:

```elixir
page = SnoopScan.scrape!(client, "https://example.com/")
```

Options use the API's own names, camelCase included, as a keyword list or a
map: `onlyMainContent: true`, `includeSubdomains: true`,
`%{"maxTier" => "browser"}`. They go into the request body as they are.
Generic results are maps with string keys.

## Scrape

```elixir
{:ok, page} =
  SnoopScan.scrape(client, "https://example.com/pricing",
    formats: ["markdown", "html"],
    onlyMainContent: true
  )

page.markdown
SnoopScan.Document.title(page)
SnoopScan.Document.page_type(page)   # "article", "product", ... or "unknown"
SnoopScan.Document.suspect?(page)    # extraction confidence below 0.5
page.cost.tier                       # how the page was fetched
page.raw                             # the payload exactly as it arrived
```

A `SnoopScan.Document` has `markdown`, `html`, `raw_html`, `links`, `json`,
`metadata`, `cost` (a `SnoopScan.Cost`) and `raw`. `raw` keeps anything the
API adds later, so nothing is lost to the typed view.

## Crawl

Start a crawl, check on it, read its pages, list its failures, or cancel it:

```elixir
{:ok, job} = SnoopScan.crawl(client, "https://example.com/", limit: 500)
{:ok, job} = SnoopScan.crawl_status(client, job.id)
job.finished   # true once completed, failed or cancelled

{:ok, {docs, next_cursor}} = SnoopScan.crawl_pages(client, job.id, limit: 50)
{:ok, more} = SnoopScan.crawl_pages(client, job.id, cursor: next_cursor)

{:ok, errors} = SnoopScan.crawl_errors(client, job.id)
{:ok, _job} = SnoopScan.cancel_crawl(client, job.id)
```

Results are paginated rather than inlined because a 10,000-page crawl must
not arrive as one JSON body. `next_cursor` is `nil` on the last page.

`crawl_and_wait/3` does all of it for you: it starts the crawl, polls until
it finishes, and reads every page. `:poll_interval` (default 3 000 ms) and
`:max_wait` (default 900 000 ms) control the wait; past `:max_wait` you get a
`TIMEOUT` error.

```elixir
{:ok, docs} =
  SnoopScan.crawl_and_wait(client, "https://example.com/docs",
    limit: 200,
    poll_interval: 5_000
  )
```

It holds the whole result in memory, so for anything large, poll yourself and
read pages as they arrive:

```elixir
defp wait(client, id) do
  case SnoopScan.crawl_status!(client, id) do
    %{finished: true} = job -> job
    _running -> Process.sleep(5_000); wait(client, id)
  end
end
```

## Batch

Scrape a known list of URLs as one job:

```elixir
{:ok, job} = SnoopScan.batch_scrape(client, ["https://a.example", "https://b.example"])
{:ok, job} = SnoopScan.batch_status(client, job.id)
{:ok, {docs, next_cursor}} = SnoopScan.batch_pages(client, job.id)
```

## Map

Discover which URLs a site has without fetching page bodies. Fast and cheap.

```elixir
{:ok, links} = SnoopScan.map(client, "https://example.com/", includeSubdomains: true)
# [%{"url" => ..., "title" => ..., "source" => ...}, ...]
```

## Search

```elixir
{:ok, results} = SnoopScan.search(client, "elixir http clients", limit: 5)
```

## Extract and templates

Pull the same fields out of several pages. Give your own JSON `:schema`, or
a named `:template` (`product`, `article`, `jobPosting`, `localBusiness`,
`event`, `recipe`). A template's fields are the schema.org names sites already
publish, so they usually come straight from the page's own markup, with no
model call.

```elixir
{:ok, rows} = SnoopScan.extract(client, ["https://shop.example/product/123"], template: "product")
hd(rows)["data"]   # %{"name" => ..., "price" => ..., "currency" => ...}

schema = %{"type" => "object", "properties" => %{"price" => %{"type" => "number"}}}
{:ok, rows} = SnoopScan.extract(client, urls, schema: schema, prompt: "the list price")

{:ok, templates} = SnoopScan.templates(client)   # what this deployment offers
```

Give a schema **or** a template, never both: a template *is* a schema.
Passing both, or neither, returns an `INVALID_REQUEST` error before anything
is sent. A row with an `"error"` means the page genuinely lacked the fields,
not that the request should be retried.

## Parse

Turn a document into markdown: PDF, DOCX, HTML, TXT or Markdown. Give exactly
one of `url:`, `path:` or `content:`.

```elixir
{:ok, doc} = SnoopScan.parse(client, path: "report.pdf")
{:ok, doc} = SnoopScan.parse(client, content: File.read!("notes.docx"), filename: "notes.docx")
{:ok, doc} = SnoopScan.parse(client, url: "https://example.com/paper.pdf")
doc["markdown"]
```

`path:` and `content:` upload the file itself. `url:` has the engine fetch
the document, and answers in the same shape. A Word document is read from a
file, not a URL: download it and pass `path:`.

## Platforms

A site that publishes its data as JSON is asked, not crawled:

```elixir
# Shopify, WooCommerce, Squarespace, Magento
{:ok, catalog} = SnoopScan.products(client, "https://store.example.com")
for p <- catalog["products"], do: IO.puts("#{p["title"]} #{p["price"]}")

# WordPress, Substack, Squarespace, Discourse; else the RSS/Atom feed
{:ok, posts} = SnoopScan.posts(client, "https://blog.example.com")
length(posts["posts"])
```

## Company and domain

Two lookups that answer questions a single page can't:

```elixir
{:ok, lead} = SnoopScan.company(client, "acme.com")
lead["company"]["name"]

{:ok, info} = SnoopScan.domain(client, "acme.com")
info["registration"]["registrar"]
```

`company/3` takes `contacts: false` to skip contact discovery and return only
firmographics. `domain/3`'s three lookups are each opt-out
(`registration: false`, `dns: false`, `backlinks: false`), since a caller
asking about a domain usually wants all of it.

## Domain report, screen and snapshots

**Hosted API only.** A self-hosted engine has `/v1/domain` but not these.

```elixir
{:ok, report} = SnoopScan.domain_report(client, "acme.com", depth: 2, verifyLinks: true)
{:ok, screen} = SnoopScan.domain_screen(client, ["acme.com", "example.org"], dns: true)
{:ok, snaps} = SnoopScan.domain_snapshots(client, "acme.com", years: 5)
```

## Monitors

Watch pages for changes on a schedule:

```elixir
{:ok, m} =
  SnoopScan.create_monitor(client, "Pricing", ["https://example.com/pricing"],
    intervalMinutes: 60,
    webhook: "https://hooks.example.com/snoop"
  )

{:ok, check} = SnoopScan.run_monitor(client, m["id"])      # a check now
{:ok, checks} = SnoopScan.monitor_checks(client, m["id"])  # recent checks
{:ok, all} = SnoopScan.monitors(client)
{:ok, one} = SnoopScan.monitor(client, m["id"])
:ok = SnoopScan.delete_monitor(client, m["id"])
```

Pass one URL as a string or several as a list. Each page in a check is
`same`, `changed` (with a diff), `new` or `error`. The webhook
`monitor.check.completed` fires only when a check has something to say.

## Configuration

```elixir
client =
  SnoopScan.new(
    api_key: "sk_...",                   # default: SNOOPSCAN_API_KEY
    base_url: "http://localhost:8099",   # default: SNOOPSCAN_BASE_URL, else https://api.snoopscan.com
    timeout: 120_000,                    # ms, the client's HTTP deadline
    max_retries: 2,                      # retries after the first attempt; 0 disables
    req_options: []                      # extra Req options
  )
```

**Base URL.** The hosted API, `https://api.snoopscan.com`, unless
`SNOOPSCAN_BASE_URL` says otherwise. If you run the engine yourself, it is
usually `http://localhost:8099`.

**Timeout.** The client waits up to `timeout` milliseconds for a response. A
request that gives the engine its own `timeout` (in milliseconds, how long
the API may spend on the page) widens that deadline to the engine's
timeout plus 10 seconds, so the client never gives up before the engine
answers. It is never narrowed.

**Retries.** A `429` is retried on every call: the rate limiter refused
before anything ran, so repeating is safe. The client waits `Retry-After`
seconds (at most 60), else backs off. A `500`, `502`, `503` or `504` is
retried only when the call is safe to repeat and the failure is not the
engine's own answer. Safe calls are every GET and DELETE and the POSTs that
read (scrape, map, search, extract, parse, products, posts, company and the
domain calls); `crawl`, `batch_scrape`, `create_monitor` and `run_monitor`
are never retried on a 5xx, since that could start a second job. An engine
answer such as `BLOCKED` or `TARGET_ERROR` is not retried either: the same
work would give the same answer. Backoff is 0.5 s doubling per retry, capped
at 8 s, with up to 25% jitter. When retries run out you get the last error.

**Custom HTTP client.** `req_options` are merged into every request, so you
can pass your own Finch pool, connect options, or a test plug:

```elixir
client = SnoopScan.new(api_key: "test", req_options: [plug: {Req.Test, MyApp.SnoopScan}])
```

## Errors

Every failure is a `SnoopScan.Error` carrying the API's machine-readable code,
so you can branch on what actually happened. Its fields are `code`,
`message`, `detail` (a map), `status` (the HTTP status, `nil` when there was
no response) and `retry_after` (seconds, when the response said). Its message
reads `"CODE: message"`.

```elixir
case SnoopScan.scrape(client, url) do
  {:ok, page} ->
    page

  {:error, %SnoopScan.Error{code: "BLOCKED"}} ->
    # the site blocked the request; retrying at once rarely helps
    nil

  {:error, %SnoopScan.Error{code: "FETCH_FAILED"}} ->
    # the target could not be reached; retrying later may help
    nil

  {:error, %SnoopScan.Error{code: "INVALID_REQUEST", message: message}} ->
    # our request was wrong; fix it, do not retry
    raise ArgumentError, message
end
```

`SnoopScan.Error.blocked?/1`, `target_error?/1` and `rate_limited?/1` test for
the three codes you most often branch on.

| Code | HTTP | Meaning |
|---|---|---|
| `INVALID_REQUEST` | 400 | The request was wrong. Also returned by the client for bad arguments, before any request |
| `UNAUTHORIZED` | 401 | Missing or invalid key |
| `INSUFFICIENT_CREDITS` | 402 | The balance is empty; nothing was fetched or charged |
| `ROBOTS_DENIED` | 403 | robots.txt disallows the page |
| `FORBIDDEN_SCOPE` | 403 | The key lacks the scope this endpoint needs |
| `JOB_NOT_FOUND` | 404 | Unknown job id |
| `RATE_LIMITED` | 429 | Too many requests |
| `EXTRACTION_FAILED` | 500 | The fetch worked, extraction produced nothing usable |
| `INTERNAL` | 500 | Something went wrong on our side, or something other than the API answered |
| `BLOCKED` | 502 | The site blocked the request |
| `FETCH_FAILED` | 502 | Network-level failure reaching the target |
| `TARGET_ERROR` | 502 | The target answered with an error; its status is in `detail` |
| `ENGINE_REFUSED` | 503 | The engine declined to try; `detail.signal` says why |
| `PROXY_UNAVAILABLE` | 503 | The requested `proxy` mode is not available |
| `SEARCH_UNAVAILABLE` | 503 | Search could not answer |
| `PLATFORMS_UNAVAILABLE` | 503 | Platform shortcuts are not part of this deployment |
| `COMPANY_UNAVAILABLE` | 503 | Company enrichment is not part of this deployment |
| `TIMEOUT` | 504 | The fetch took too long. Also the client's own deadline, and `crawl_and_wait`'s |
| `NETWORK_ERROR` | none | The client could not reach the API |

## Cost

Every response carries a `cost` object: how the page was fetched, and whether
it came from cache. Failed requests carry no cost.

## Development

From `sdk/elixir` in a checkout of the engine repo:

```bash
mix deps.get
mix test
```

The tests use `Req.Test` stubs and never touch the network.
