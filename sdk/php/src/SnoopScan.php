<?php

declare(strict_types=1);

namespace SnoopScan;

/**
 * PHP client for the SnoopScan web scraping API.
 *
 * Mirrors the Python and JavaScript clients: the same methods, in PHP's own
 * camelCase, and the same option names, which are the API's own names. An
 * options array is merged into the request body as it is.
 *
 *     $snoop = new SnoopScan();                     // key from SNOOPSCAN_API_KEY
 *     $page = $snoop->scrape('https://example.com');
 *     echo $page->markdown;
 */
class SnoopScan
{
    public const VERSION = '0.1.0';

    public const DEFAULT_BASE_URL = 'https://api.snoopscan.com';

    public const DEFAULT_TIMEOUT = 120.0;

    public const DEFAULT_MAX_RETRIES = 2;

    /**
     * `timeout` (milliseconds) in a request body is the ENGINE's own budget:
     * how long it may keep trying tiers server-side. The client's timeout is
     * its own HTTP deadline for waiting on that answer. If the two were the
     * same number they would race, and a caller could get this client's
     * timeout instead of the engine's clean JSON error. The margin covers
     * connection setup and transfer, which sit outside the engine's own clock.
     */
    private const TIMEOUT_MARGIN = 10.0;

    /** A Retry-After longer than this is not waited out; the call fails instead of hanging. */
    private const RETRY_AFTER_CAP = 60.0;

    private const BACKOFF_BASE = 0.5;

    private const BACKOFF_CAP = 8.0;

    /** Statuses that mean something in front of the engine, or the engine itself, fell over. */
    private const RETRYABLE_SERVER_STATUSES = [500, 502, 503, 504];

    private const TERMINAL_WAIT_MESSAGE = 'Crawl %s did not finish within %ss';

    public readonly string $baseUrl;

    private string $apiKey;

    private float $timeout;

    private int $maxRetries;

    /** @var array<int, mixed> */
    private array $curlOptions;

    private ?\CurlHandle $curl = null;

    /**
     * @param string|null       $apiKey      Defaults to the SNOOPSCAN_API_KEY environment variable.
     * @param string|null       $baseUrl     Defaults to SNOOPSCAN_BASE_URL, else https://api.snoopscan.com.
     * @param float             $timeout     This client's HTTP deadline, in seconds.
     * @param int               $maxRetries  Retries after the first attempt; 0 disables them.
     * @param array<int, mixed> $curlOptions Extra CURLOPT_* settings applied to every request
     *                                       (a proxy, a CA bundle, an interface to bind).
     */
    public function __construct(
        ?string $apiKey = null,
        ?string $baseUrl = null,
        float $timeout = self::DEFAULT_TIMEOUT,
        int $maxRetries = self::DEFAULT_MAX_RETRIES,
        array $curlOptions = [],
    ) {
        $key = self::nonEmpty($apiKey) ?? self::nonEmpty(self::env('SNOOPSCAN_API_KEY'));
        if ($key === null) {
            throw new \InvalidArgumentException(
                'No API key: pass one or set SNOOPSCAN_API_KEY. Create one at https://snoopscan.com/app/keys'
            );
        }
        if ($timeout <= 0) {
            throw new \InvalidArgumentException('timeout must be a positive number of seconds');
        }
        if ($maxRetries < 0) {
            throw new \InvalidArgumentException('maxRetries must be 0 or more');
        }

        $base = self::nonEmpty($baseUrl) ?? self::nonEmpty(self::env('SNOOPSCAN_BASE_URL')) ?? self::DEFAULT_BASE_URL;

        $this->apiKey = $key;
        $this->baseUrl = rtrim($base, '/');
        $this->timeout = $timeout;
        $this->maxRetries = $maxRetries;
        $this->curlOptions = $curlOptions;
    }

    // -- pages ------------------------------------------------------------

    /**
     * Fetch and extract one URL.
     *
     * @param array<string, mixed> $options formats, onlyMainContent, maxTier, timeout (ms) ...
     */
    public function scrape(string $url, array $options = []): Document
    {
        $data = $this->post('/v1/scrape', array_merge(['url' => $url], $options), true);

        return Document::fromArray(self::asArray($data));
    }

    /**
     * Start a crawl. Returns at once with a job id.
     *
     * @param array<string, mixed> $options limit, includePaths, scrapeOptions ...
     */
    public function crawl(string $url, array $options = []): CrawlJob
    {
        $data = $this->post('/v1/crawl', array_merge(['url' => $url], $options), false);

        return CrawlJob::fromArray(self::asArray($data));
    }

    public function crawlStatus(string $id): CrawlJob
    {
        return CrawlJob::fromArray(self::asArray($this->get('/v1/crawl/' . rawurlencode($id))));
    }

    /**
     * One page of a crawl's results, plus the cursor for the next.
     *
     * Results are paginated rather than inlined because a 10,000-page crawl
     * must not arrive as a single JSON body.
     *
     * @return array{documents: list<Document>, nextCursor: ?string}
     */
    public function crawlPages(string $id, ?string $cursor = null, int $limit = 50): array
    {
        return $this->pages('/v1/crawl/' . rawurlencode($id) . '/pages', $cursor, $limit);
    }

    /**
     * @return list<array<string, mixed>>
     */
    public function crawlErrors(string $id): array
    {
        return self::listAt($this->get('/v1/crawl/' . rawurlencode($id) . '/errors'), 'errors');
    }

    public function cancelCrawl(string $id): CrawlJob
    {
        return CrawlJob::fromArray(self::asArray($this->delete('/v1/crawl/' . rawurlencode($id))));
    }

    /**
     * Start a crawl, wait until it finishes, then return every page.
     *
     * Convenience only. For anything large, start the crawl and read pages as
     * they arrive rather than holding the whole result in memory.
     *
     * @param array<string, mixed> $options      Crawl options, as for crawl().
     * @param float                $pollInterval Seconds between status checks.
     * @param float                $maxWait      Seconds before giving up with TIMEOUT.
     *
     * @return list<Document>
     */
    public function crawlAndWait(string $url, array $options = [], float $pollInterval = 3.0, float $maxWait = 900.0): array
    {
        $job = $this->crawl($url, $options);
        $deadline = microtime(true) + $maxWait;
        $finished = false;

        while (microtime(true) < $deadline) {
            if ($this->crawlStatus($job->id)->finished) {
                $finished = true;
                break;
            }
            self::sleep(min($pollInterval, max(0.0, $deadline - microtime(true))));
        }
        if (!$finished) {
            throw new SnoopScanException(
                'TIMEOUT',
                sprintf(self::TERMINAL_WAIT_MESSAGE, $job->id, self::formatSeconds($maxWait))
            );
        }

        $documents = [];
        $cursor = null;
        do {
            $page = $this->crawlPages($job->id, $cursor);
            array_push($documents, ...$page['documents']);
            $cursor = $page['nextCursor'];
        } while ($cursor !== null && $cursor !== '');

        return $documents;
    }

    // -- batch ------------------------------------------------------------

    /**
     * Many URLs, one job, with the same lifecycle as a crawl.
     *
     * @param list<string>         $urls
     * @param array<string, mixed> $options maxConcurrency, scrapeOptions ...
     */
    public function batchScrape(array $urls, array $options = []): CrawlJob
    {
        $data = $this->post('/v1/batch/scrape', array_merge(['urls' => array_values($urls)], $options), false);

        return CrawlJob::fromArray(self::asArray($data));
    }

    public function batchStatus(string $id): CrawlJob
    {
        return CrawlJob::fromArray(self::asArray($this->get('/v1/batch/' . rawurlencode($id))));
    }

    /**
     * @return array{documents: list<Document>, nextCursor: ?string}
     */
    public function batchPages(string $id, ?string $cursor = null, int $limit = 50): array
    {
        return $this->pages('/v1/batch/' . rawurlencode($id) . '/pages', $cursor, $limit);
    }

    // -- discovery and search ---------------------------------------------

    /**
     * Discover URLs without fetching page bodies. Fast and cheap.
     *
     * @param array<string, mixed> $options limit, search, includeSubdomains ...
     *
     * @return list<array<string, mixed>> Each link is {url, title, source}.
     */
    public function map(string $url, array $options = []): array
    {
        return self::listAt($this->post('/v1/map', array_merge(['url' => $url], $options), true), 'links');
    }

    /**
     * @param array<string, mixed> $options limit, scrapeOptions ...
     *
     * @return array<string, mixed>
     */
    public function search(string $query, array $options = []): array
    {
        return self::asArray($this->post('/v1/search', array_merge(['query' => $query], $options), true));
    }

    // -- structured -------------------------------------------------------

    /**
     * Schema-constrained extraction.
     *
     * Give either your own `schema` or a named `template` (product, article,
     * jobPosting ... which templates() lists). A template IS a schema, so
     * passing both, or neither, is refused before any request is sent.
     *
     * Output is validated before it is returned, so a row with an `error`
     * means the page genuinely lacked the fields, not that the request
     * should be retried.
     *
     * @param list<string>              $urls
     * @param array<string, mixed>|null $schema
     * @param array<string, mixed>      $options
     *
     * @return list<array<string, mixed>> Rows of {url, data, confidence, error}.
     */
    public function extract(
        array $urls,
        ?array $schema = null,
        ?string $prompt = null,
        ?string $template = null,
        array $options = [],
    ): array {
        if (($schema === null) === ($template === null)) {
            throw new \InvalidArgumentException(
                'give either schema or template, not both and not neither: a template IS a schema'
            );
        }
        $body = array_merge(['urls' => array_values($urls)], $options);
        if ($schema !== null) {
            // An empty PHP array would encode as a JSON list; a schema is an object.
            $body['schema'] = $schema === [] ? new \stdClass() : $schema;
        }
        if ($template !== null) {
            $body['template'] = $template;
        }
        if ($prompt !== null && $prompt !== '') {
            $body['prompt'] = $prompt;
        }

        return self::asList($this->post('/v1/extract', $body, true));
    }

    /**
     * The named templates this deployment offers, with their fields.
     *
     * @return list<array<string, mixed>>
     */
    public function templates(): array
    {
        return self::listAt($this->get('/v1/templates'), 'templates');
    }

    /**
     * Turn a document into markdown: PDF, DOCX, HTML, TXT or Markdown.
     *
     * Exactly one of:
     *  - `url`: a document on the web, fetched by the engine and answered in
     *    the same shape as an upload;
     *  - `path`: a local file, uploaded as it is;
     *  - `content`: a document already in memory; `filename` says what kind
     *    it is (default `document.txt` for text, `document` for binary data).
     *
     * @return array<string, mixed> {markdown, url?, kind, metadata, cost}
     */
    public function parse(
        ?string $url = null,
        ?string $path = null,
        ?string $content = null,
        ?string $filename = null,
    ): array {
        $given = array_filter(
            ['url' => $url, 'path' => $path, 'content' => $content],
            static fn (?string $value): bool => $value !== null && $value !== '',
        );
        if (count($given) !== 1) {
            throw new \InvalidArgumentException('parse takes exactly one of url, path or content');
        }

        if ($url !== null && $url !== '') {
            $urlPath = strtolower((string) (parse_url($url, PHP_URL_PATH) ?? ''));
            if (str_ends_with($urlPath, '.docx')) {
                throw new \InvalidArgumentException(
                    'A Word document is read from a file, not a URL: download it and pass a path.'
                );
            }
            $data = self::asArray($this->post(
                '/v1/scrape',
                ['url' => $url, 'formats' => ['markdown'], 'parsers' => ['pdf']],
                true,
            ));
            $meta = is_array($data['metadata'] ?? null) ? $data['metadata'] : [];

            return [
                'markdown' => isset($data['markdown']) ? (string) $data['markdown'] : '',
                'url' => self::nonEmpty($meta['sourceURL'] ?? null) ?? self::nonEmpty($meta['url'] ?? null) ?? $url,
                'kind' => 'url',
                'metadata' => $meta,
                'cost' => $data['cost'] ?? null,
            ];
        }

        if ($path !== null && $path !== '') {
            if (!is_file($path) || !is_readable($path)) {
                throw new \InvalidArgumentException("parse cannot read the file at {$path}");
            }
            $file = new \CURLFile($path, 'application/octet-stream', $filename ?? basename($path));
        } else {
            $content = (string) $content;
            $isText = preg_match('//u', $content) === 1;
            $file = new \CURLStringFile(
                $content,
                $filename ?? ($isText ? 'document.txt' : 'document'),
                'application/octet-stream',
            );
        }

        return self::asArray($this->request('POST', '/v1/parse', null, null, ['file' => $file], true));
    }

    // -- platforms --------------------------------------------------------

    /**
     * Every product a store publishes, from its own catalog endpoint
     * (Shopify, WooCommerce, Squarespace, Magento).
     *
     * @param array<string, mixed> $options
     *
     * @return array<string, mixed>
     */
    public function products(string $url, array $options = []): array
    {
        return self::asArray($this->post('/v1/products', array_merge(['url' => $url], $options), true));
    }

    /**
     * A site's posts from its API (WordPress, Substack, Squarespace,
     * Discourse) or its RSS/Atom feed.
     *
     * @param array<string, mixed> $options
     *
     * @return array<string, mixed>
     */
    public function posts(string $url, array $options = []): array
    {
        return self::asArray($this->post('/v1/posts', array_merge(['url' => $url], $options), true));
    }

    // -- company and domain -----------------------------------------------

    /**
     * What a company's own site says about itself: firmographics, plus the
     * contacts it publishes unless `contacts` is false.
     *
     * @param array<string, mixed> $options
     *
     * @return array<string, mixed>
     */
    public function company(string $url, array $options = []): array
    {
        return self::asArray($this->post('/v1/company', array_merge(['url' => $url], $options), true));
    }

    /**
     * Registration, DNS and backlinks for a domain. Each part is opt-out:
     * `registration`, `dns` or `backlinks` set to false skips it.
     *
     * @param array<string, mixed> $options
     *
     * @return array<string, mixed>
     */
    public function domain(string $domain, array $options = []): array
    {
        return self::asArray($this->post('/v1/domain', array_merge(['domain' => $domain], $options), true));
    }

    /**
     * A buyer's report on a domain. Hosted API only.
     *
     * @param array<string, mixed> $options depth, snapshots, verifyLinks
     *
     * @return array<string, mixed>
     */
    public function domainReport(string $domain, array $options = []): array
    {
        return self::asArray($this->post('/v1/domain/report', array_merge(['domain' => $domain], $options), true));
    }

    /**
     * Availability for a list of names. Hosted API only.
     *
     * @param list<string>         $domains
     * @param array<string, mixed> $options dns
     *
     * @return array<string, mixed>
     */
    public function domainScreen(array $domains, array $options = []): array
    {
        return self::asArray($this->post(
            '/v1/domain/screen',
            array_merge(['domains' => array_values($domains)], $options),
            true,
        ));
    }

    /**
     * Read the archived snapshots a report marked pending. Hosted API only.
     *
     * @param array<string, mixed> $options years, snapshots
     *
     * @return array<string, mixed>
     */
    public function domainSnapshots(string $domain, array $options = []): array
    {
        return self::asArray($this->post(
            '/v1/domain/history/snapshots',
            array_merge(['domain' => $domain], $options),
            true,
        ));
    }

    // -- monitors ---------------------------------------------------------

    /**
     * Watch pages for changes on a schedule.
     *
     * @param list<string>|string  $urls    One URL, or a list of them.
     * @param array<string, mixed> $options intervalMinutes (>= 5, default 60), goal, webhook
     *
     * @return array<string, mixed> The monitor.
     */
    public function createMonitor(string $name, array|string $urls, array $options = []): array
    {
        $body = array_merge(['name' => $name], $options);
        if (is_array($urls)) {
            $body['urls'] = array_values($urls);
        } else {
            $body['url'] = $urls;
        }

        return self::asArray($this->post('/v1/monitor', $body, false));
    }

    /**
     * @return list<array<string, mixed>>
     */
    public function monitors(): array
    {
        return self::listAt($this->get('/v1/monitor'), 'monitors');
    }

    /**
     * @return array<string, mixed>
     */
    public function monitor(string $id): array
    {
        return self::asArray($this->get('/v1/monitor/' . rawurlencode($id)));
    }

    public function deleteMonitor(string $id): void
    {
        $this->delete('/v1/monitor/' . rawurlencode($id));
    }

    /**
     * Run a check right now and return it.
     *
     * @return array<string, mixed>
     */
    public function runMonitor(string $id): array
    {
        return self::asArray($this->post('/v1/monitor/' . rawurlencode($id) . '/run', [], false));
    }

    /**
     * @return list<array<string, mixed>>
     */
    public function monitorChecks(string $id, int $limit = 20): array
    {
        return self::listAt(
            $this->get('/v1/monitor/' . rawurlencode($id) . '/checks', ['limit' => $limit]),
            'checks',
        );
    }

    // -- plumbing ---------------------------------------------------------

    /**
     * The HTTP deadline for one request, in seconds: the client's own,
     * widened when the body asks the engine for a longer budget (`timeout`,
     * in milliseconds). Never narrower than the client's own.
     *
     * @internal
     *
     * @param array<string, mixed> $body
     */
    public static function httpTimeoutFor(array $body, float $clientTimeout): float
    {
        $engine = $body['timeout'] ?? null;
        if (!is_int($engine) && !is_float($engine)) {
            return $clientTimeout;
        }

        return max($clientTimeout, $engine / 1000 + self::TIMEOUT_MARGIN);
    }

    /**
     * @return array{documents: list<Document>, nextCursor: ?string}
     */
    private function pages(string $path, ?string $cursor, int $limit): array
    {
        $query = ['limit' => $limit];
        if ($cursor !== null && $cursor !== '') {
            $query['cursor'] = $cursor;
        }
        $data = self::asArray($this->get($path, $query));
        $rows = is_array($data['pages'] ?? null) ? $data['pages'] : [];
        $documents = [];
        foreach ($rows as $row) {
            $documents[] = Document::fromArray(self::asArray($row));
        }

        return [
            'documents' => $documents,
            'nextCursor' => self::cursorFrom($data['next'] ?? null),
        ];
    }

    private static function cursorFrom(mixed $next): ?string
    {
        if (!is_string($next) || $next === '') {
            return null;
        }
        $query = parse_url($next, PHP_URL_QUERY);
        if (!is_string($query) || $query === '') {
            return null;
        }
        parse_str($query, $params);
        $cursor = $params['cursor'] ?? null;

        return is_string($cursor) && $cursor !== '' ? $cursor : null;
    }

    /**
     * @param array<string, mixed> $body
     */
    private function post(string $path, array $body, bool $safeToRepeat): mixed
    {
        return $this->request('POST', $path, null, $body, null, $safeToRepeat);
    }

    /**
     * @param array<string, scalar>|null $query
     */
    private function get(string $path, ?array $query = null): mixed
    {
        return $this->request('GET', $path, $query, null, null, true);
    }

    private function delete(string $path): mixed
    {
        return $this->request('DELETE', $path, null, null, null, true);
    }

    /**
     * Send one call, retrying when the policy allows, and unwrap the envelope.
     *
     * Retried: a 429 on every call (the rate limiter refused before anything
     * ran), and a 500/502/503/504 on a call that is safe to repeat when the
     * answer was not the engine's verdict (a non-envelope body, or INTERNAL).
     * Never retried: other 4xx, transport errors, client timeouts, and the
     * POSTs that create something or start a paid job.
     *
     * @param array<string, scalar>|null $query
     * @param array<string, mixed>|null  $json
     * @param array<string, \CURLFile>|null $multipart
     */
    private function request(
        string $method,
        string $path,
        ?array $query,
        ?array $json,
        ?array $multipart,
        bool $safeToRepeat,
    ): mixed {
        $deadline = $json !== null ? self::httpTimeoutFor($json, $this->timeout) : $this->timeout;

        for ($attempt = 0; ; $attempt++) {
            [$status, $raw, $retryAfter] = $this->send($method, $path, $query, $json, $multipart, $deadline);

            $payload = json_decode($raw, true);
            $isEnvelope = is_array($payload) && array_key_exists('success', $payload);

            if ($isEnvelope && $payload['success'] === true) {
                return $payload['data'] ?? null;
            }

            if ($isEnvelope) {
                $err = is_array($payload['error'] ?? null) ? $payload['error'] : [];
                $error = new SnoopScanException(
                    is_string($err['code'] ?? null) ? $err['code'] : 'INTERNAL',
                    is_string($err['message'] ?? null) ? $err['message'] : 'Unknown error',
                    is_array($err['detail'] ?? null) ? $err['detail'] : [],
                    $status,
                    $retryAfter,
                );
            } else {
                // Something in front of the API answered: a gateway, a load
                // balancer, an error page. Reported as INTERNAL with the status.
                $error = new SnoopScanException(
                    'INTERNAL',
                    "Non-JSON response from the API (HTTP {$status})",
                    ['status_code' => $status],
                    $status,
                    $retryAfter,
                );
            }

            if ($attempt >= $this->maxRetries) {
                throw $error;
            }
            if ($status === 429) {
                $wait = $retryAfter !== null ? min($retryAfter, self::RETRY_AFTER_CAP) : self::backoff($attempt);
            } elseif (
                $safeToRepeat
                && in_array($status, self::RETRYABLE_SERVER_STATUSES, true)
                && (!$isEnvelope || $error->getErrorCode() === 'INTERNAL')
            ) {
                $wait = self::backoff($attempt);
            } else {
                throw $error;
            }
            self::sleep($wait);
        }
    }

    /**
     * One HTTP exchange. Returns [status, body, retryAfterSeconds].
     *
     * @param array<string, scalar>|null    $query
     * @param array<string, mixed>|null     $json
     * @param array<string, \CURLFile>|null $multipart
     *
     * @return array{0: int, 1: string, 2: ?float}
     */
    private function send(
        string $method,
        string $path,
        ?array $query,
        ?array $json,
        ?array $multipart,
        float $deadline,
    ): array {
        $url = $this->baseUrl . $path;
        if ($query !== null && $query !== []) {
            $url .= '?' . http_build_query($query, '', '&', PHP_QUERY_RFC3986);
        }

        $headers = [
            'Authorization: Bearer ' . $this->apiKey,
            'User-Agent: snoopscan-php/' . self::VERSION,
            'Accept: application/json',
            // Stops curl from pausing on "Expect: 100-continue" before a body.
            'Expect:',
        ];

        if ($this->curl === null) {
            $this->curl = curl_init();
        } else {
            curl_reset($this->curl);
        }
        $ch = $this->curl;

        $options = [
            CURLOPT_URL => $url,
            CURLOPT_CUSTOMREQUEST => $method,
            CURLOPT_RETURNTRANSFER => true,
            CURLOPT_FOLLOWLOCATION => false,
            CURLOPT_NOSIGNAL => true,
            CURLOPT_TIMEOUT_MS => (int) ceil($deadline * 1000),
            CURLOPT_ENCODING => '',
        ];
        if ($json !== null) {
            $headers[] = 'Content-Type: application/json';
            $options[CURLOPT_POSTFIELDS] = self::encodeJson($json);
        } elseif ($multipart !== null) {
            // No Content-Type of our own: curl writes the multipart boundary.
            $options[CURLOPT_POSTFIELDS] = $multipart;
        }

        $retryAfter = null;
        $options[CURLOPT_HEADERFUNCTION] = static function ($handle, string $line) use (&$retryAfter): int {
            if (str_starts_with($line, 'HTTP/')) {
                $retryAfter = null; // a fresh status line starts a fresh set of headers
            } elseif (stripos($line, 'retry-after:') === 0) {
                $value = trim(substr($line, strlen('retry-after:')));
                if (is_numeric($value)) {
                    $retryAfter = max(0.0, (float) $value);
                }
            }

            return strlen($line);
        };
        $options[CURLOPT_HTTPHEADER] = $headers;

        // Caller settings first, then ours for the parts the client relies on.
        curl_setopt_array($ch, $this->curlOptions);
        curl_setopt_array($ch, $options);

        $body = curl_exec($ch);
        if ($body === false) {
            $errno = curl_errno($ch);
            $message = curl_error($ch);
            if ($errno === CURLE_OPERATION_TIMEDOUT) {
                throw new SnoopScanException(
                    'TIMEOUT',
                    "Request to {$path} timed out after " . self::formatSeconds($deadline) . 's'
                );
            }
            throw new SnoopScanException('NETWORK_ERROR', "Could not reach {$this->baseUrl}: {$message}");
        }

        return [(int) curl_getinfo($ch, CURLINFO_RESPONSE_CODE), (string) $body, $retryAfter];
    }

    /**
     * JSON for a request body. The body itself is always an object, so an
     * empty one is `{}` rather than PHP's `[]`.
     *
     * @param array<string, mixed> $body
     */
    private static function encodeJson(array $body): string
    {
        if ($body === []) {
            return '{}';
        }

        return json_encode(
            $body,
            JSON_THROW_ON_ERROR | JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE | JSON_PRESERVE_ZERO_FRACTION,
        );
    }

    private static function backoff(int $attempt): float
    {
        $delay = min(self::BACKOFF_CAP, self::BACKOFF_BASE * (2 ** $attempt));

        return $delay + $delay * 0.25 * (mt_rand() / mt_getrandmax());
    }

    private static function sleep(float $seconds): void
    {
        if ($seconds > 0) {
            usleep((int) round($seconds * 1_000_000));
        }
    }

    private static function formatSeconds(float $seconds): string
    {
        $rounded = round($seconds, 3);
        if ($rounded === floor($rounded)) {
            return (string) (int) $rounded;
        }

        return rtrim(rtrim(sprintf('%.3f', $rounded), '0'), '.');
    }

    private static function env(string $name): ?string
    {
        $value = getenv($name);

        return $value === false ? null : $value;
    }

    private static function nonEmpty(mixed $value): ?string
    {
        return is_string($value) && $value !== '' ? $value : null;
    }

    /**
     * @return array<string, mixed>
     */
    private static function asArray(mixed $data): array
    {
        return is_array($data) ? $data : [];
    }

    /**
     * @return list<mixed>
     */
    private static function asList(mixed $data): array
    {
        return is_array($data) ? array_values($data) : [];
    }

    /**
     * @return list<mixed>
     */
    private static function listAt(mixed $data, string $key): array
    {
        return is_array($data) && is_array($data[$key] ?? null) ? array_values($data[$key]) : [];
    }
}
