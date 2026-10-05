# snoopscan/snoopscan

PHP client for SnoopScan, the web scraping API for AI agents.

**Using SnoopScan from an AI chat?** You do not need this package. Paste
`Read and follow https://snoopscan.com/agent-onboarding/SKILL.md` into Claude Code,
Codex, Cursor or any agent, and it sets everything up. You only sign in and
press Approve in your browser.

MIT licensed. The server is AGPL-3.0; a client library must not be, or every
application that imports it inherits the copyleft.

## Install

This package is for your own code. Add it to your project:

```bash
composer require snoopscan/snoopscan
```

Needs PHP 8.1+ with the `curl` and `json` extensions, which almost every PHP
build has. There are no other runtime dependencies.

Your key goes in the project's environment as `SNOOPSCAN_API_KEY`: create one
at https://snoopscan.com/app/keys, or ask your coding agent to "get me a
SnoopScan key and put it in .env". The client reads it from there, so
`new SnoopScan()` is enough.

## Quick start

```php
<?php

require 'vendor/autoload.php';

use SnoopScan\SnoopScan;

$snoop = new SnoopScan(); // key from SNOOPSCAN_API_KEY

$page = $snoop->scrape('https://example.com/');
echo $page->markdown;

foreach ($snoop->map('https://example.com/', ['limit' => 100]) as $link) {
    echo $link['url'], "\n";
}

$pages = $snoop->crawlAndWait('https://example.com/', ['limit' => 50]);
echo count($pages), " pages\n";
```

Options are plain arrays whose keys are the API's own names (`formats`,
`onlyMainContent`, `limit`, `scrapeOptions`, `maxTier` ...). They are merged
into the request body as they are, so a request body you already have works
unchanged.

## Scrape

One URL, as clean markdown:

```php
$page = $snoop->scrape('https://example.com/pricing', [
    'formats' => ['markdown', 'html'],
    'onlyMainContent' => true,
]);

echo $page->title(), "\n";           // metadata.title
echo $page->pageType(), "\n";        // "article", "product" ... or "unknown"
echo $page->wordCount(), "\n";
if ($page->isSuspect()) {            // extractionConfidence below 0.5
    // cross-check before you rely on it
}
echo $page->cost->tier, "\n";        // how the page was fetched
print_r($page->raw);                 // the payload exactly as it arrived
```

`Document` has `markdown`, `html`, `rawHtml`, `links`, `json`, `metadata`,
`cost` and `raw`. `raw` keeps everything, including fields the API adds after
this release.

## Crawl

A crawl runs in the background. Start it, check it, read its pages:

```php
$job = $snoop->crawl('https://example.com/docs', ['limit' => 500]);

$job = $snoop->crawlStatus($job->id);
echo "{$job->completed} of {$job->total}\n";

$cursor = null;
do {
    ['documents' => $docs, 'nextCursor' => $cursor] = $snoop->crawlPages($job->id, $cursor);
    foreach ($docs as $doc) {
        echo $doc->url(), "\n";
    }
} while ($cursor !== null);

$errors = $snoop->crawlErrors($job->id); // the pages that failed, and why
$snoop->cancelCrawl($job->id);
```

Pages come in pages rather than one body because a 10,000-page crawl must not
arrive as a single JSON response.

`crawlAndWait()` does all of that in one call and returns every `Document`.
It is a convenience: for anything large, read pages as they arrive instead of
holding the whole result in memory.

```php
$docs = $snoop->crawlAndWait('https://example.com/', ['limit' => 50], pollInterval: 3.0, maxWait: 900.0);
```

It fails with `TIMEOUT` if the crawl has not finished within `maxWait` seconds.

### Polling a crawl yourself

When you want control over the wait:

```php
$job = $snoop->crawl('https://example.com/', ['limit' => 500]);
while (!($job = $snoop->crawlStatus($job->id))->finished) { // completed, failed or cancelled
    sleep(5);
}
```

## Batch

Many URLs, one job, with the same lifecycle as a crawl:

```php
$job = $snoop->batchScrape(['https://a.example/1', 'https://b.example/2'], ['maxConcurrency' => 10]);
$job = $snoop->batchStatus($job->id);
['documents' => $docs, 'nextCursor' => $cursor] = $snoop->batchPages($job->id);
```

## Map

Which URLs a site has, without fetching their bodies. Fast and cheap:

```php
foreach ($snoop->map('https://example.com/', ['search' => 'pricing']) as $link) {
    echo $link['url'], ' ', $link['title'] ?? '', ' ', $link['source'], "\n";
}
```

## Search

```php
$results = $snoop->search('open source web scraping api', ['limit' => 5]);
```

## Extract and templates

Structured fields across one or more URLs. Give your own `schema`:

```php
$rows = $snoop->extract(
    ['https://shop.example/product/123'],
    schema: ['type' => 'object', 'properties' => ['price' => ['type' => 'number']]],
    prompt: 'The current sale price',
);
```

or a named `template`. A template names a kind of page (`product`, `article`,
`jobPosting`, `localBusiness`, `event`, `recipe`) and its fields are the
schema.org names sites already publish, so they usually come straight from
the page's own markup, with no model call:

```php
$rows = $snoop->extract(['https://shop.example/product/123'], template: 'product');
print_r($rows[0]['data']); // name, price, currency ...

foreach ($snoop->templates() as $t) { // what this deployment offers
    echo $t['name'], "\n";
}
```

Give a `schema` **or** a `template`, never both: a template *is* a schema.
Passing both, or neither, throws `InvalidArgumentException` before the request
is sent. Each row is `{url, data, confidence, error}`; a row with an `error`
means the page genuinely lacked the fields, not that the request should be
retried.

## Parse

A document to markdown: PDF, DOCX, HTML, TXT or Markdown. Exactly one input:

```php
$doc = $snoop->parse(path: '/path/to/report.pdf');            // a local file, uploaded
$doc = $snoop->parse(content: $bytes, filename: 'report.pdf'); // already in memory
$doc = $snoop->parse(url: 'https://example.com/report.pdf');   // on the web
echo $doc['markdown'];
```

`content` without a `filename` is sent as `document.txt` when it is UTF-8 text
and `document` otherwise. A Word document is read from a file, not a URL:
download it and pass a `path`.

## Platforms

A site that publishes its data as JSON is asked, not crawled:

```php
$catalog = $snoop->products('https://store.example.com'); // Shopify, WooCommerce, Squarespace, Magento
foreach ($catalog['products'] as $p) {
    echo $p['title'], ' ', $p['price'], "\n";
}

$posts = $snoop->posts('https://blog.example.com'); // WordPress, Substack, Squarespace, Discourse; else the feed
echo $posts['source'], ' ', count($posts['posts']), "\n";
```

## Company & domain

Two lookups that answer questions a single page can't:

```php
$lead = $snoop->company('acme.com'); // firmographics + contacts, from the site itself
echo $lead['company']['name'], "\n";

$info = $snoop->domain('acme.com'); // registration, DNS, backlinks; not a page fetch
echo $info['registration']['registrar'], "\n";
```

`company()` takes `['contacts' => false]` to return only firmographics.
`domain()`'s three lookups are each opt-out: `registration`, `dns` or
`backlinks` set to `false`.

## Domain report, screen and snapshots

**Hosted API only.** A self-hosted engine has `/v1/domain` but not these.

```php
$report = $snoop->domainReport('example.com', ['depth' => 'buyer', 'snapshots' => 6, 'verifyLinks' => 20]);

$screen = $snoop->domainScreen(['example.com', 'example-shop.io'], ['dns' => true]);

$snaps = $snoop->domainSnapshots('example.com', ['years' => [2014, 2019], 'snapshots' => 6]);
```

`domainScreen()` checks availability for up to 500 names at once; send the
shortlist to `domainReport()`. `domainSnapshots()` reads the archived
snapshots a `buyer` report marked pending.

## Monitors

Watch pages for changes on a schedule:

```php
$m = $snoop->createMonitor('Pricing', ['https://example.com/pricing'], [
    'intervalMinutes' => 60,
    'webhook' => 'https://hooks.example.com/snoop',
]);
$check = $snoop->runMonitor($m['id']);  // a check now: counts and pages
$snoop->monitorChecks($m['id']);         // recent checks
$snoop->monitors();                      // every monitor
$snoop->monitor($m['id']);
$snoop->deleteMonitor($m['id']);
```

Pass one URL as a string or several as a list. Each page in a check is
`same`, `changed` (with a diff), `new` or `error`. The webhook
`monitor.check.completed` fires only when a check has something to say.

## Configuration

```php
$snoop = new SnoopScan(
    apiKey: 'sk_...',                       // default: SNOOPSCAN_API_KEY
    baseUrl: 'http://localhost:8099',       // default: SNOOPSCAN_BASE_URL, else https://api.snoopscan.com
    timeout: 120.0,                         // seconds
    maxRetries: 2,                          // retries after the first attempt; 0 disables them
);
```

**Base URL.** The hosted API, `https://api.snoopscan.com`, unless
`SNOOPSCAN_BASE_URL` says otherwise. If you run the engine yourself, set it to
`http://localhost:8099`. A trailing slash is dropped.

**Timeout.** The client's own HTTP deadline, 120 seconds by default. A
`timeout` in the options (milliseconds) is the engine's budget, not this one.
When you ask the engine for longer, that request's deadline widens to the
engine budget plus 10 seconds, so you get the engine's own answer rather than
the client giving up first. It never narrows below the client's timeout.

**Retries.** Up to `maxRetries` more attempts, with backoff of 0.5s, 1s, 2s ...
(capped at 8s, plus some jitter):

- `429` is retried on every call, waiting out `Retry-After` (up to 60s). The
  rate limiter refused before anything ran, so repeating is always safe.
- `500`, `502`, `503` and `504` are retried only when the call is safe to
  repeat and the failure was not the engine's answer: the body was not the
  API's JSON envelope (a gateway answered), or its code was `INTERNAL`. Calls
  that start something (`crawl`, `batchScrape`, `createMonitor`,
  `runMonitor`) are never retried on these, since a second attempt could
  start a second crawl or a duplicate monitor. `BLOCKED`, `TARGET_ERROR` and
  the other codes are answers; repeating them repeats the work for the same
  answer.
- Other 4xx, network failures and client timeouts are not retried.

When the retries run out you get the last error.

**Custom HTTP settings.** The client uses PHP's curl extension. Pass extra
`CURLOPT_*` settings (an outbound proxy, a CA bundle, an interface to bind)
and they apply to every request:

```php
$snoop = new SnoopScan(curlOptions: [
    CURLOPT_PROXY => 'http://proxy.internal:3128',
    CURLOPT_CAINFO => '/etc/ssl/certs/company-ca.pem',
]);
```

## Errors

Every failure throws `SnoopScan\SnoopScanException` (a `RuntimeException`).
The Python and JavaScript clients call it `SnoopScanError`; PHP names
exceptions `...Exception`. It carries the API's machine-readable code, so you
can branch on what actually happened:

| method | |
|---|---|
| `getErrorCode()` | the code, e.g. `BLOCKED` |
| `getApiMessage()` | the message alone; `getMessage()` is `"CODE: message"` |
| `getDetail()` | the error's detail array, empty when there is none |
| `getStatus()` | the HTTP status; `0` when there was no response (also `getCode()`) |
| `getRetryAfter()` | seconds from `Retry-After`, or `null` |
| `isBlocked()`, `isTargetError()`, `isRateLimited()` | shortcuts for the common codes |

```php
use SnoopScan\SnoopScanException;

try {
    $page = $snoop->scrape($url);
} catch (SnoopScanException $e) {
    if ($e->isBlocked()) {
        // BLOCKED: the target refused us; retrying as-is will not help
    } elseif ($e->getErrorCode() === 'FETCH_FAILED') {
        // the target could not be reached; retrying later may help
    } elseif ($e->getErrorCode() === 'INVALID_REQUEST') {
        // our request was wrong; fix it, do not retry
    }
}
```

Wrong arguments (both or neither of `schema` and `template`, not exactly one
`parse` input, no API key) throw `InvalidArgumentException` instead, before
anything is sent.

| code | HTTP | meaning |
|---|---|---|
| `INVALID_REQUEST` | 400 | Schema violation, unknown field, bad URL |
| `UNAUTHORIZED` | 401 | Missing or invalid key |
| `INSUFFICIENT_CREDITS` | 402 | The balance is empty. Nothing was fetched or charged |
| `ROBOTS_DENIED` | 403 | robots.txt disallows and `respectRobots` is true |
| `FORBIDDEN_SCOPE` | 403 | The key is valid but lacks the scope this endpoint needs |
| `JOB_NOT_FOUND` | 404 | Unknown job id |
| `RATE_LIMITED` | 429 | Too many requests; see `getRetryAfter()` |
| `EXTRACTION_FAILED` | 500 | The fetch worked, extraction produced nothing usable |
| `INTERNAL` | 500 | Unhandled on our side, or a non-JSON answer from something in front of the API |
| `BLOCKED` | 502 | The site blocked the request |
| `FETCH_FAILED` | 502 | Network-level failure reaching the target (DNS, TLS, refused) |
| `TARGET_ERROR` | 502 | The target answered 4xx/5xx; its status is in `detail.status_code` |
| `ENGINE_REFUSED` | 503 | We declined to try; `detail.signal` says why. Nothing was charged |
| `PROXY_UNAVAILABLE` | 503 | The requested `proxy` mode is not available. Nothing was fetched |
| `SEARCH_UNAVAILABLE` | 503 | Search could not answer |
| `PLATFORMS_UNAVAILABLE` | 503 | Platform shortcuts are not part of this deployment |
| `COMPANY_UNAVAILABLE` | 503 | Company enrichment is not part of this deployment |
| `TIMEOUT` | 504 | The fetch took longer than `timeout`; also the client's own deadline, and `crawlAndWait`'s `maxWait` |
| `NETWORK_ERROR` | - | The client could not reach the API at all |

## Cost

Every response carries a `cost` object: how the page was fetched, and whether
it came from cache. Failed requests carry no cost.

## Development

From a checkout of the engine repo:

```bash
cd sdk/php
composer install
composer test        # or vendor/bin/phpunit
```

The tests run against a local mock server (PHP's built-in one, on
127.0.0.1) and never touch the network.
