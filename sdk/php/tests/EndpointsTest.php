<?php

declare(strict_types=1);

namespace SnoopScan\Tests;

use SnoopScan\CrawlJob;
use SnoopScan\Document;
use SnoopScan\Tests\Support\ServerTestCase;

/**
 * Each method sends the right request and returns the right shape.
 */
final class EndpointsTest extends ServerTestCase
{
    // -- extract ----------------------------------------------------------

    public function testExtractWithATemplateSendsNoSchema(): void
    {
        self::$server->ok([['url' => 'https://shop.example/p/1', 'data' => ['name' => 'Mug'], 'confidence' => 0.9, 'error' => null]]);

        $rows = $this->client()->extract(['https://shop.example/p/1'], template: 'product');

        self::assertSame('/v1/extract', self::$server->lastRequest()['path']);
        self::assertJsonBody(['urls' => ['https://shop.example/p/1'], 'template' => 'product']);
        self::assertSame('Mug', $rows[0]['data']['name']);
    }

    public function testExtractWithASchemaAndPrompt(): void
    {
        self::$server->ok([]);
        $schema = ['type' => 'object', 'properties' => ['price' => ['type' => 'number']]];

        $this->client()->extract(['https://a.example/'], $schema, 'The sale price', options: ['maxTier' => 'http']);

        self::assertJsonBody([
            'urls' => ['https://a.example/'],
            'maxTier' => 'http',
            'schema' => $schema,
            'prompt' => 'The sale price',
        ]);
    }

    public function testAnEmptySchemaIsSentAsAnObject(): void
    {
        self::$server->ok([]);

        $this->client()->extract(['https://a.example/'], []);

        $body = self::$server->lastJsonBody();
        self::assertInstanceOf(\stdClass::class, $body->schema);
        self::assertStringContainsString('"schema":{}', self::$server->lastRequest()['body']);
    }

    public function testExtractWithBothSchemaAndTemplateIsRefusedBeforeAnyRequest(): void
    {
        try {
            $this->client()->extract(['https://a.example/'], ['type' => 'object'], template: 'product');
            self::fail('expected an exception');
        } catch (\InvalidArgumentException $e) {
            self::assertSame(
                'give either schema or template, not both and not neither: a template IS a schema',
                $e->getMessage(),
            );
        }
        self::assertCount(0, self::$server->requests());
    }

    public function testExtractWithNeitherSchemaNorTemplateIsRefusedBeforeAnyRequest(): void
    {
        $this->expectException(\InvalidArgumentException::class);
        try {
            $this->client()->extract(['https://a.example/'], prompt: 'anything');
        } finally {
            self::assertCount(0, self::$server->requests());
        }
    }

    public function testTemplatesUnwrapsTheList(): void
    {
        self::$server->ok(['templates' => [['name' => 'product', 'fields' => ['name', 'price']]]]);

        $templates = $this->client()->templates();

        self::assertSame('GET', self::$server->lastRequest()['method']);
        self::assertSame('/v1/templates', self::$server->lastRequest()['path']);
        self::assertSame('product', $templates[0]['name']);
    }

    // -- crawl ------------------------------------------------------------

    public function testCrawlAndWaitPollsThenFollowsTheCursor(): void
    {
        self::$server->ok(['id' => 'crawl_1', 'status' => 'queued']);
        self::$server->ok(['id' => 'crawl_1', 'status' => 'scraping', 'total' => 3, 'completed' => 1]);
        self::$server->ok(['id' => 'crawl_1', 'status' => 'completed', 'total' => 3, 'completed' => 3]);
        self::$server->ok([
            'pages' => [
                ['markdown' => 'one', 'metadata' => ['url' => 'https://example.com/1']],
                ['markdown' => 'two', 'metadata' => ['url' => 'https://example.com/2']],
            ],
            'next' => 'https://api.snoopscan.com/v1/crawl/crawl_1/pages?cursor=abc%2B%3D&limit=50',
        ]);
        self::$server->ok([
            'pages' => [['markdown' => 'three', 'metadata' => ['url' => 'https://example.com/3']]],
        ]);

        $docs = $this->client()->crawlAndWait('https://example.com/', ['limit' => 3], pollInterval: 0.01);

        self::assertCount(3, $docs);
        self::assertContainsOnlyInstancesOf(Document::class, $docs);
        self::assertSame(['one', 'two', 'three'], array_map(static fn (Document $d): ?string => $d->markdown, $docs));

        $requests = self::$server->requests();
        self::assertCount(5, $requests);
        self::assertSame(['POST', '/v1/crawl'], [$requests[0]['method'], $requests[0]['path']]);
        self::assertSame(['url' => 'https://example.com/', 'limit' => 3], json_decode($requests[0]['body'], true));
        self::assertSame(['GET', '/v1/crawl/crawl_1'], [$requests[1]['method'], $requests[1]['path']]);
        self::assertSame('/v1/crawl/crawl_1', $requests[2]['path']);
        self::assertSame('/v1/crawl/crawl_1/pages', $requests[3]['path']);
        self::assertSame(['limit' => '50'], $requests[3]['query']);
        self::assertSame(['limit' => '50', 'cursor' => 'abc+='], $requests[4]['query']);
        self::assertStringContainsString('cursor=', $requests[4]['uri']);
    }

    public function testCrawlAndWaitGivesUpAfterMaxWait(): void
    {
        self::$server->ok(['id' => 'crawl_9', 'status' => 'queued']);
        self::$server->queue(200, ['success' => true, 'data' => ['id' => 'crawl_9', 'status' => 'scraping']], [], true);

        try {
            $this->client()->crawlAndWait('https://example.com/', [], pollInterval: 0.05, maxWait: 0.2);
            self::fail('expected an exception');
        } catch (\SnoopScan\SnoopScanException $e) {
            self::assertSame('TIMEOUT', $e->getErrorCode());
            self::assertSame('Crawl crawl_9 did not finish within 0.2s', $e->getApiMessage());
        }
    }

    public function testCrawlPagesParsesTheNextCursor(): void
    {
        self::$server->ok([
            'pages' => [['markdown' => 'a']],
            'next' => 'https://api.snoopscan.com/v1/crawl/c%201/pages?cursor=eyJwIjoy&limit=10',
        ]);

        $page = $this->client()->crawlPages('c 1', limit: 10);

        self::assertSame('/v1/crawl/c%201/pages', parse_url(self::$server->lastRequest()['uri'], PHP_URL_PATH));
        self::assertSame(['limit' => '10'], self::$server->lastRequest()['query']);
        self::assertSame('eyJwIjoy', $page['nextCursor']);
        self::assertCount(1, $page['documents']);
    }

    public function testCrawlPagesHasNoCursorWithoutNext(): void
    {
        self::$server->ok(['pages' => []]);

        $page = $this->client()->crawlPages('crawl_1', 'given');

        self::assertSame(['limit' => '50', 'cursor' => 'given'], self::$server->lastRequest()['query']);
        self::assertNull($page['nextCursor']);
        self::assertSame([], $page['documents']);
    }

    public function testCrawlErrorsAndCancel(): void
    {
        self::$server->ok(['errors' => [['url' => 'https://example.com/x', 'code' => 'TARGET_ERROR']]]);
        self::$server->ok(['id' => 'crawl_1', 'status' => 'cancelled']);

        $errors = $this->client()->crawlErrors('crawl_1');
        self::assertSame('/v1/crawl/crawl_1/errors', self::$server->lastRequest()['path']);
        self::assertSame('TARGET_ERROR', $errors[0]['code']);

        $job = $this->client()->cancelCrawl('crawl_1');
        self::assertSame('DELETE', self::$server->lastRequest()['method']);
        self::assertSame('/v1/crawl/crawl_1', self::$server->lastRequest()['path']);
        self::assertTrue($job->finished);
    }

    public function testCrawlErrorsIsEmptyWhenAbsent(): void
    {
        self::$server->ok([]);
        self::assertSame([], $this->client()->crawlErrors('crawl_1'));
    }

    public function testBatchScrapeStatusAndPages(): void
    {
        self::$server->ok(['id' => 'batch_1', 'status' => 'queued']);
        self::$server->ok(['id' => 'batch_1', 'status' => 'completed', 'total' => 2, 'completed' => 2, 'cost' => ['credits' => 2]]);
        self::$server->ok(['pages' => [['markdown' => 'x']], 'next' => '/v1/batch/batch_1/pages?cursor=n2']);

        $client = $this->client();
        $job = $client->batchScrape(['https://a.example/', 'https://b.example/'], ['maxConcurrency' => 2]);
        self::assertInstanceOf(CrawlJob::class, $job);
        self::assertSame('/v1/batch/scrape', self::$server->lastRequest()['path']);
        self::assertJsonBody(['urls' => ['https://a.example/', 'https://b.example/'], 'maxConcurrency' => 2]);

        $status = $client->batchStatus('batch_1');
        self::assertSame('/v1/batch/batch_1', self::$server->lastRequest()['path']);
        self::assertTrue($status->finished);
        self::assertSame(['credits' => 2], $status->cost);

        $page = $client->batchPages('batch_1');
        self::assertSame('/v1/batch/batch_1/pages', self::$server->lastRequest()['path']);
        self::assertSame('n2', $page['nextCursor']);
    }

    // -- parse ------------------------------------------------------------

    public function testParseContentUploadsAMultipartFile(): void
    {
        self::$server->ok(['markdown' => '# Notes', 'kind' => 'txt', 'metadata' => [], 'cost' => null]);

        $result = $this->client()->parse(content: "# Notes\nhello", filename: 'notes.md');

        $request = self::$server->lastRequest();
        self::assertSame('POST', $request['method']);
        self::assertSame('/v1/parse', $request['path']);
        self::assertStringStartsWith('multipart/form-data; boundary=', $request['headers']['content-type']);
        self::assertSame('Bearer sk_test_123', $request['headers']['authorization']);
        self::assertCount(1, $request['files']);
        self::assertSame('file', $request['files'][0]['field']);
        self::assertSame('notes.md', $request['files'][0]['filename']);
        self::assertSame("# Notes\nhello", $request['files'][0]['content']);
        self::assertSame('# Notes', $result['markdown']);
    }

    public function testParseContentDefaultFilenames(): void
    {
        self::$server->ok(['markdown' => '']);
        self::$server->ok(['markdown' => '']);
        $client = $this->client();

        $client->parse(content: 'plain text');
        self::assertSame('document.txt', self::$server->lastRequest()['files'][0]['filename']);

        $client->parse(content: "%PDF-1.7\x00\xff\xfe binary");
        self::assertSame('document', self::$server->lastRequest()['files'][0]['filename']);
        self::assertSame("%PDF-1.7\x00\xff\xfe binary", self::$server->lastRequest()['files'][0]['content']);
    }

    public function testParsePathUploadsTheFileByItsBasename(): void
    {
        $path = tempnam(sys_get_temp_dir(), 'snoopscan-php-test');
        $named = $path . '.pdf';
        rename($path, $named);
        file_put_contents($named, "%PDF-1.4\n\x00\x01binary");
        self::$server->ok(['markdown' => 'pdf text', 'kind' => 'pdf']);

        try {
            $this->client()->parse(path: $named);
        } finally {
            unlink($named);
        }

        $file = self::$server->lastRequest()['files'][0];
        self::assertSame(basename($named), $file['filename']);
        self::assertSame("%PDF-1.4\n\x00\x01binary", $file['content']);
    }

    public function testParseUrlScrapesWithThePdfParserAndReshapes(): void
    {
        self::$server->ok([
            'markdown' => 'Report text',
            'metadata' => ['sourceURL' => 'https://example.com/r.pdf', 'title' => 'Report'],
            'cost' => ['tier' => 'http'],
        ]);

        $result = $this->client()->parse(url: 'https://example.com/r.pdf');

        self::assertSame('/v1/scrape', self::$server->lastRequest()['path']);
        self::assertJsonBody(['url' => 'https://example.com/r.pdf', 'formats' => ['markdown'], 'parsers' => ['pdf']]);
        self::assertSame([
            'markdown' => 'Report text',
            'url' => 'https://example.com/r.pdf',
            'kind' => 'url',
            'metadata' => ['sourceURL' => 'https://example.com/r.pdf', 'title' => 'Report'],
            'cost' => ['tier' => 'http'],
        ], $result);
    }

    public function testParseUrlFallsBackToTheGivenUrl(): void
    {
        self::$server->ok([]);

        $result = $this->client()->parse(url: 'https://example.com/page');

        self::assertSame('', $result['markdown']);
        self::assertSame('https://example.com/page', $result['url']);
        self::assertSame([], $result['metadata']);
        self::assertNull($result['cost']);
    }

    public function testParseRefusesAWordDocumentUrl(): void
    {
        try {
            $this->client()->parse(url: 'https://example.com/Files/Brief.DOCX?download=1');
            self::fail('expected an exception');
        } catch (\InvalidArgumentException $e) {
            self::assertSame(
                'A Word document is read from a file, not a URL: download it and pass a path.',
                $e->getMessage(),
            );
        }
        self::assertCount(0, self::$server->requests());
    }

    public function testParseTakesExactlyOneInput(): void
    {
        foreach ([[], ['url' => 'https://a.example/', 'content' => 'x'], ['path' => '/tmp/a', 'content' => 'x']] as $args) {
            try {
                $this->client()->parse(...$args);
                self::fail('expected an exception');
            } catch (\InvalidArgumentException $e) {
                self::assertSame('parse takes exactly one of url, path or content', $e->getMessage());
            }
        }
        self::assertCount(0, self::$server->requests());
    }

    // -- monitors ---------------------------------------------------------

    public function testCreateMonitorWithOneUrlSendsUrl(): void
    {
        self::$server->ok(['id' => 'mon_1']);

        $monitor = $this->client()->createMonitor('Pricing', 'https://example.com/pricing', ['intervalMinutes' => 60]);

        self::assertSame('/v1/monitor', self::$server->lastRequest()['path']);
        self::assertJsonBody(['name' => 'Pricing', 'intervalMinutes' => 60, 'url' => 'https://example.com/pricing']);
        self::assertSame('mon_1', $monitor['id']);
    }

    public function testCreateMonitorWithAListSendsUrls(): void
    {
        self::$server->ok(['id' => 'mon_2']);

        $this->client()->createMonitor('Jobs', ['https://a.example/jobs', 'https://b.example/jobs']);

        self::assertJsonBody(['name' => 'Jobs', 'urls' => ['https://a.example/jobs', 'https://b.example/jobs']]);
    }

    public function testCreateMonitorIsNotRetriedOnA503(): void
    {
        self::$server->fail(503, 'INTERNAL', 'Unhandled');
        self::$server->ok(['id' => 'mon_dup']);

        $this->expectException(\SnoopScan\SnoopScanException::class);
        try {
            $this->client()->createMonitor('Once', 'https://a.example/');
        } finally {
            self::assertCount(1, self::$server->requests());
        }
    }

    public function testMonitorReadsAndDeletes(): void
    {
        self::$server->ok(['monitors' => [['id' => 'mon_1'], ['id' => 'mon_2']]]);
        self::$server->ok(['id' => 'mon_1', 'name' => 'Pricing']);
        self::$server->ok(['checks' => [['id' => 'chk_1']]]);
        self::$server->ok(null);
        $client = $this->client();

        $monitors = $client->monitors();
        self::assertSame(['GET', '/v1/monitor'], [self::$server->lastRequest()['method'], self::$server->lastRequest()['path']]);
        self::assertSame(['mon_1', 'mon_2'], array_column($monitors, 'id'));

        self::assertSame('Pricing', $client->monitor('mon_1')['name']);
        self::assertSame('/v1/monitor/mon_1', self::$server->lastRequest()['path']);

        $checks = $client->monitorChecks('mon_1', 5);
        self::assertSame('/v1/monitor/mon_1/checks', self::$server->lastRequest()['path']);
        self::assertSame(['limit' => '5'], self::$server->lastRequest()['query']);
        self::assertSame('chk_1', $checks[0]['id']);

        $client->deleteMonitor('mon_1');
        self::assertSame('DELETE', self::$server->lastRequest()['method']);
        self::assertSame('/v1/monitor/mon_1', self::$server->lastRequest()['path']);
    }

    public function testRunMonitorPostsAnEmptyObject(): void
    {
        self::$server->ok(['counts' => ['same' => 1]]);

        $check = $this->client()->runMonitor('mon/1');

        $request = self::$server->lastRequest();
        self::assertSame('POST', $request['method']);
        self::assertSame('/v1/monitor/mon%2F1/run', parse_url($request['uri'], PHP_URL_PATH));
        self::assertSame('{}', $request['body']);
        self::assertSame(['same' => 1], $check['counts']);
    }

    // -- domain -----------------------------------------------------------

    public function testDomainReportScreenAndSnapshots(): void
    {
        self::$server->ok(['domain' => 'example.com']);
        self::$server->ok(['results' => []]);
        self::$server->ok(['snapshots' => []]);
        $client = $this->client();

        $client->domainReport('example.com', ['depth' => 'buyer', 'snapshots' => 6, 'verifyLinks' => 20]);
        self::assertSame('/v1/domain/report', self::$server->lastRequest()['path']);
        self::assertJsonBody(['domain' => 'example.com', 'depth' => 'buyer', 'snapshots' => 6, 'verifyLinks' => 20]);

        $client->domainScreen(['example.com', 'example-shop.io'], ['dns' => true]);
        self::assertSame('/v1/domain/screen', self::$server->lastRequest()['path']);
        self::assertJsonBody(['domains' => ['example.com', 'example-shop.io'], 'dns' => true]);

        $client->domainSnapshots('example.com', ['years' => [2014, 2019], 'snapshots' => 6]);
        self::assertSame('/v1/domain/history/snapshots', self::$server->lastRequest()['path']);
        self::assertJsonBody(['domain' => 'example.com', 'years' => [2014, 2019], 'snapshots' => 6]);
    }

    public function testDomainAndCompany(): void
    {
        self::$server->ok(['domain' => 'acme.com', 'dns' => ['mx' => []]]);
        self::$server->ok(['domain' => 'acme.com', 'company' => ['name' => 'Acme']]);
        $client = $this->client();

        self::assertSame('acme.com', $client->domain('acme.com', ['backlinks' => false])['domain']);
        self::assertSame('/v1/domain', self::$server->lastRequest()['path']);
        self::assertJsonBody(['domain' => 'acme.com', 'backlinks' => false]);

        self::assertSame('Acme', $client->company('acme.com', ['contacts' => false])['company']['name']);
        self::assertSame('/v1/company', self::$server->lastRequest()['path']);
        self::assertJsonBody(['url' => 'acme.com', 'contacts' => false]);
    }

    // -- the rest ---------------------------------------------------------

    public function testMapSearchProductsAndPosts(): void
    {
        self::$server->ok(['links' => [['url' => 'https://example.com/a', 'title' => 'A', 'source' => 'sitemap']]]);
        self::$server->ok(['results' => [['url' => 'https://example.com/']]]);
        self::$server->ok(['platform' => 'shopify', 'products' => []]);
        self::$server->ok(['platform' => 'wordpress', 'posts' => []]);
        $client = $this->client();

        $links = $client->map('https://example.com/', ['limit' => 100, 'includeSubdomains' => false]);
        self::assertSame('/v1/map', self::$server->lastRequest()['path']);
        self::assertJsonBody(['url' => 'https://example.com/', 'limit' => 100, 'includeSubdomains' => false]);
        self::assertSame('sitemap', $links[0]['source']);

        $results = $client->search('web scraping api', ['limit' => 5]);
        self::assertSame('/v1/search', self::$server->lastRequest()['path']);
        self::assertJsonBody(['query' => 'web scraping api', 'limit' => 5]);
        self::assertSame('https://example.com/', $results['results'][0]['url']);

        self::assertSame('shopify', $client->products('https://store.example.com')['platform']);
        self::assertSame('/v1/products', self::$server->lastRequest()['path']);

        self::assertSame('wordpress', $client->posts('https://blog.example.com', ['limit' => 10])['platform']);
        self::assertSame('/v1/posts', self::$server->lastRequest()['path']);
        self::assertJsonBody(['url' => 'https://blog.example.com', 'limit' => 10]);
    }

    public function testMapIsEmptyWhenLinksAreAbsent(): void
    {
        self::$server->ok([]);
        self::assertSame([], $this->client()->map('https://example.com/'));
    }

    public function testAnEngineTimeoutWidensTheDeadlineOfARealRequest(): void
    {
        // The client alone would give up after 0.2s; the engine budget of
        // 1s widens this request's deadline to 11s, so the slow answer lands.
        self::$server->queue(200, ['success' => true, 'data' => ['markdown' => 'slow but fine']], [], false, 0.5);

        $page = $this->client(timeout: 0.2)->scrape('https://example.com/', ['timeout' => 1000]);

        self::assertSame('slow but fine', $page->markdown);
        self::assertJsonBody(['url' => 'https://example.com/', 'timeout' => 1000]);
    }
}
