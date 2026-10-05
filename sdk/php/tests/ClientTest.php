<?php

declare(strict_types=1);

namespace SnoopScan\Tests;

use SnoopScan\Document;
use SnoopScan\SnoopScan;
use SnoopScan\SnoopScanException;
use SnoopScan\Tests\Support\ServerTestCase;

/**
 * Requests, the envelope, errors and the retry policy.
 */
final class ClientTest extends ServerTestCase
{
    public function testScrapeSendsTheBodyAndParsesADocument(): void
    {
        self::$server->ok([
            'markdown' => '# Example',
            'html' => '<h1>Example</h1>',
            'links' => ['https://example.com/a'],
            'metadata' => [
                'title' => 'Example Domain',
                'url' => 'https://example.com/',
                'pageType' => 'article',
                'wordCount' => 42,
                'extractionConfidence' => 0.3,
            ],
            'cost' => [
                'tier' => 'http',
                'tiers_attempted' => ['http'],
                'proxy_used' => false,
                'proxy_bytes' => 0,
                'browser_ms' => 0,
                'cached' => true,
            ],
            'somethingNew' => ['kept' => true],
        ]);

        $page = $this->client()->scrape('https://example.com/', ['formats' => ['markdown'], 'onlyMainContent' => true]);

        $request = self::$server->lastRequest();
        self::assertSame('POST', $request['method']);
        self::assertSame('/v1/scrape', $request['path']);
        self::assertSame('Bearer sk_test_123', $request['headers']['authorization']);
        self::assertSame('snoopscan-php/' . SnoopScan::VERSION, $request['headers']['user-agent']);
        self::assertSame('application/json', $request['headers']['accept']);
        self::assertSame('application/json', $request['headers']['content-type']);
        self::assertJsonBody([
            'url' => 'https://example.com/',
            'formats' => ['markdown'],
            'onlyMainContent' => true,
        ]);

        self::assertInstanceOf(Document::class, $page);
        self::assertSame('# Example', $page->markdown);
        self::assertSame('<h1>Example</h1>', $page->html);
        self::assertNull($page->rawHtml);
        self::assertSame(['https://example.com/a'], $page->links);
        self::assertSame('Example Domain', $page->title());
        self::assertSame('https://example.com/', $page->url());
        self::assertSame('article', $page->pageType());
        self::assertSame(42, $page->wordCount());
        self::assertSame(0.3, $page->extractionConfidence());
        self::assertTrue($page->isSuspect());
        self::assertSame('http', $page->cost->tier);
        self::assertSame(['http'], $page->cost->tiersAttempted);
        self::assertTrue($page->cost->cached);
        self::assertNull($page->cost->proxyType);
        self::assertSame(['kept' => true], $page->raw['somethingNew']);
    }

    public function testDocumentDefaultsWhenFieldsAreMissing(): void
    {
        $doc = Document::fromArray([]);
        self::assertSame('unknown', $doc->pageType());
        self::assertSame(0, $doc->wordCount());
        self::assertSame(0.0, $doc->extractionConfidence());
        self::assertTrue($doc->isSuspect());
        self::assertSame([], $doc->links);
        self::assertSame([], $doc->metadata);
        self::assertNull($doc->title());
        self::assertNull($doc->cost->tier);
        self::assertSame([], $doc->cost->tiersAttempted);
        self::assertFalse($doc->cost->proxyUsed);
        self::assertSame(0, $doc->cost->proxyBytes);
    }

    public function testAnErrorEnvelopeBecomesAnException(): void
    {
        self::$server->fail(502, 'BLOCKED', 'Target returned a challenge page', ['final_signal' => 'cf_challenge_page']);

        try {
            $this->client()->scrape('https://example.com/');
            self::fail('expected an exception');
        } catch (SnoopScanException $e) {
            self::assertSame('BLOCKED', $e->getErrorCode());
            self::assertSame('Target returned a challenge page', $e->getApiMessage());
            self::assertSame('BLOCKED: Target returned a challenge page', $e->getMessage());
            self::assertSame(['final_signal' => 'cf_challenge_page'], $e->getDetail());
            self::assertSame(502, $e->getStatus());
            self::assertSame(502, $e->getCode());
            self::assertTrue($e->isBlocked());
            self::assertFalse($e->isTargetError());
            self::assertFalse($e->isRateLimited());
        }
    }

    public function testErrorPredicates(): void
    {
        $target = new SnoopScanException('TARGET_ERROR', 'The site said 404', ['status_code' => 404], 502);
        self::assertTrue($target->isTargetError());
        self::assertFalse($target->isBlocked());

        $limited = new SnoopScanException('RATE_LIMITED', 'Slow down', [], 429, 3.0);
        self::assertTrue($limited->isRateLimited());
        self::assertSame(3.0, $limited->getRetryAfter());

        $bare = new SnoopScanException('INVALID_REQUEST', 'Bad URL');
        self::assertSame([], $bare->getDetail());
        self::assertSame(0, $bare->getStatus());
        self::assertNull($bare->getRetryAfter());
    }

    public function testAMissingDetailIsAnEmptyArray(): void
    {
        self::$server->fail(400, 'INVALID_REQUEST', 'Bad URL');

        try {
            $this->client()->scrape('not a url');
            self::fail('expected an exception');
        } catch (SnoopScanException $e) {
            self::assertSame('INVALID_REQUEST', $e->getErrorCode());
            self::assertSame([], $e->getDetail());
            self::assertSame(400, $e->getStatus());
        }
        self::assertCount(1, self::$server->requests());
    }

    public function testANonJsonBodyIsInternalAndACreateIsNotRetried(): void
    {
        self::$server->queue(502, '<html><body>Bad gateway</body></html>');

        try {
            $this->client()->crawl('https://example.com/');
            self::fail('expected an exception');
        } catch (SnoopScanException $e) {
            self::assertSame('INTERNAL', $e->getErrorCode());
            self::assertSame('Non-JSON response from the API (HTTP 502)', $e->getApiMessage());
            self::assertSame(['status_code' => 502], $e->getDetail());
            self::assertSame(502, $e->getStatus());
        }
        self::assertCount(1, self::$server->requests());
    }

    public function testJsonWithoutASuccessFieldIsInternal(): void
    {
        self::$server->queue(200, ['hello' => 'world']);

        $this->expectException(SnoopScanException::class);
        $this->expectExceptionMessage('INTERNAL: Non-JSON response from the API (HTTP 200)');
        $this->client()->crawlStatus('job_1');
    }

    public function testA429WithRetryAfterIsRetried(): void
    {
        self::$server->fail(429, 'RATE_LIMITED', 'Slow down', [], ['Retry-After' => '0']);
        self::$server->ok(['url' => 'https://example.com/', 'markdown' => 'ok']);

        $page = $this->client()->scrape('https://example.com/');

        self::assertSame('ok', $page->markdown);
        self::assertCount(2, self::$server->requests());
    }

    public function testA429IsRetriedEvenOnACreate(): void
    {
        self::$server->fail(429, 'RATE_LIMITED', 'Slow down', [], ['Retry-After' => '0']);
        self::$server->ok(['id' => 'crawl_1', 'status' => 'queued']);

        $job = $this->client()->crawl('https://example.com/');

        self::assertSame('crawl_1', $job->id);
        self::assertCount(2, self::$server->requests());
    }

    public function testA503NonJsonOnAGetIsRetried(): void
    {
        self::$server->queue(503, 'Service Unavailable');
        self::$server->ok(['id' => 'crawl_1', 'status' => 'scraping', 'total' => 10, 'completed' => 4]);

        $job = $this->client()->crawlStatus('crawl_1');

        self::assertSame('scraping', $job->status);
        self::assertSame(10, $job->total);
        self::assertSame(4, $job->completed);
        self::assertFalse($job->finished);
        self::assertCount(2, self::$server->requests());
    }

    public function testAnInternalEnvelopeOnASafePostIsRetried(): void
    {
        self::$server->fail(500, 'INTERNAL', 'Unhandled');
        self::$server->ok(['links' => [['url' => 'https://example.com/a', 'title' => 'A', 'source' => 'sitemap']]]);

        $links = $this->client()->map('https://example.com/');

        self::assertSame('https://example.com/a', $links[0]['url']);
        self::assertCount(2, self::$server->requests());
    }

    public function testABlockedVerdictIsNotRetried(): void
    {
        self::$server->fail(502, 'BLOCKED', 'Blocked at every tier');
        self::$server->ok(['markdown' => 'never reached']);

        try {
            $this->client()->scrape('https://example.com/');
            self::fail('expected an exception');
        } catch (SnoopScanException $e) {
            self::assertTrue($e->isBlocked());
        }
        self::assertCount(1, self::$server->requests());
    }

    public function testA503OnACrawlIsNotRetried(): void
    {
        self::$server->queue(503, 'Service Unavailable');
        self::$server->ok(['id' => 'crawl_1', 'status' => 'queued']);

        try {
            $this->client()->crawl('https://example.com/');
            self::fail('expected an exception');
        } catch (SnoopScanException $e) {
            self::assertSame('INTERNAL', $e->getErrorCode());
            self::assertSame(503, $e->getStatus());
        }
        self::assertCount(1, self::$server->requests());
    }

    public function testRateLimitedAfterRetriesRunOut(): void
    {
        self::$server->fail(429, 'RATE_LIMITED', 'Slow down', [], ['Retry-After' => '0'], true);

        try {
            $this->client(maxRetries: 2)->scrape('https://example.com/');
            self::fail('expected an exception');
        } catch (SnoopScanException $e) {
            self::assertTrue($e->isRateLimited());
            self::assertSame(429, $e->getStatus());
            self::assertSame(0.0, $e->getRetryAfter());
        }
        self::assertCount(3, self::$server->requests());
    }

    public function testZeroRetriesMeansOneAttempt(): void
    {
        self::$server->fail(429, 'RATE_LIMITED', 'Slow down', [], ['Retry-After' => '0'], true);

        try {
            $this->client(maxRetries: 0)->scrape('https://example.com/');
            self::fail('expected an exception');
        } catch (SnoopScanException $e) {
            self::assertTrue($e->isRateLimited());
        }
        self::assertCount(1, self::$server->requests());
    }

    public function testA4xxIsNotRetried(): void
    {
        self::$server->fail(401, 'UNAUTHORIZED', 'Missing or invalid key');

        try {
            $this->client()->templates();
            self::fail('expected an exception');
        } catch (SnoopScanException $e) {
            self::assertSame('UNAUTHORIZED', $e->getErrorCode());
        }
        self::assertCount(1, self::$server->requests());
    }

    public function testTheClientDeadlineIsATimeoutError(): void
    {
        self::$server->queue(200, ['success' => true, 'data' => []], [], false, 1.0);

        try {
            $this->client(timeout: 0.2)->monitors();
            self::fail('expected an exception');
        } catch (SnoopScanException $e) {
            self::assertSame('TIMEOUT', $e->getErrorCode());
            self::assertSame('Request to /v1/monitor timed out after 0.2s', $e->getApiMessage());
            self::assertSame(0, $e->getStatus());
        }
        // Let the server finish its delayed answer before the next test.
        usleep(900_000);
        self::assertCount(1, self::$server->requests());
    }

    public function testNothingListeningIsANetworkError(): void
    {
        $socket = stream_socket_server('tcp://127.0.0.1:0');
        self::assertNotFalse($socket);
        $name = (string) stream_socket_get_name($socket, false);
        fclose($socket);

        $client = new SnoopScan(apiKey: 'sk_test', baseUrl: 'http://' . $name, maxRetries: 2);
        try {
            $client->scrape('https://example.com/');
            self::fail('expected an exception');
        } catch (SnoopScanException $e) {
            self::assertSame('NETWORK_ERROR', $e->getErrorCode());
            self::assertStringStartsWith('Could not reach http://' . $name . ': ', $e->getApiMessage());
            self::assertSame(0, $e->getStatus());
        }
    }
}
