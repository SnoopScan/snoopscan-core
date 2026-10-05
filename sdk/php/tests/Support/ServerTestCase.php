<?php

declare(strict_types=1);

namespace SnoopScan\Tests\Support;

use PHPUnit\Framework\TestCase;
use SnoopScan\SnoopScan;

/**
 * Base for tests that talk to the mock server. One server per test class;
 * its queue and request log are cleared before every test.
 */
abstract class ServerTestCase extends TestCase
{
    protected static MockServer $server;

    public static function setUpBeforeClass(): void
    {
        self::$server = new MockServer();
        self::$server->start();
    }

    public static function tearDownAfterClass(): void
    {
        self::$server->stop();
    }

    protected function setUp(): void
    {
        self::$server->reset();
    }

    protected function client(int $maxRetries = 2, float $timeout = 10.0): SnoopScan
    {
        return new SnoopScan(
            apiKey: 'sk_test_123',
            baseUrl: self::$server->url(),
            timeout: $timeout,
            maxRetries: $maxRetries,
        );
    }

    /**
     * @param array<string, mixed> $body
     */
    protected static function assertJsonBody(array $body): void
    {
        self::assertSame($body, json_decode(self::$server->lastRequest()['body'], true));
    }
}
