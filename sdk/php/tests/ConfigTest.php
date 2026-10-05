<?php

declare(strict_types=1);

namespace SnoopScan\Tests;

use PHPUnit\Framework\TestCase;
use SnoopScan\SnoopScan;

/**
 * Construction from arguments and the environment, and the HTTP deadline.
 */
final class ConfigTest extends TestCase
{
    /** @var array<string, string|false> */
    private array $saved = [];

    protected function setUp(): void
    {
        foreach (['SNOOPSCAN_API_KEY', 'SNOOPSCAN_BASE_URL'] as $name) {
            $this->saved[$name] = getenv($name);
            putenv($name);
        }
    }

    protected function tearDown(): void
    {
        foreach ($this->saved as $name => $value) {
            putenv($value === false ? $name : "{$name}={$value}");
        }
    }

    public function testTheKeyComesFromTheEnvironmentWhenNoneIsPassed(): void
    {
        putenv('SNOOPSCAN_API_KEY=sk_from_env');
        $client = new SnoopScan();

        $key = (new \ReflectionProperty(SnoopScan::class, 'apiKey'))->getValue($client);
        self::assertSame('sk_from_env', $key);
    }

    public function testAnExplicitKeyWinsOverTheEnvironment(): void
    {
        putenv('SNOOPSCAN_API_KEY=sk_from_env');
        $client = new SnoopScan(apiKey: 'sk_explicit');

        $key = (new \ReflectionProperty(SnoopScan::class, 'apiKey'))->getValue($client);
        self::assertSame('sk_explicit', $key);
    }

    public function testNoKeyAtAllFailsAtConstruction(): void
    {
        $this->expectException(\InvalidArgumentException::class);
        $this->expectExceptionMessage(
            'No API key: pass one or set SNOOPSCAN_API_KEY. Create one at https://snoopscan.com/app/keys'
        );
        new SnoopScan();
    }

    public function testTheBaseUrlDefaultsToTheHostedApi(): void
    {
        self::assertSame('https://api.snoopscan.com', (new SnoopScan(apiKey: 'k'))->baseUrl);
    }

    public function testTheBaseUrlComesFromTheEnvironmentWithoutATrailingSlash(): void
    {
        putenv('SNOOPSCAN_BASE_URL=http://localhost:8099/');
        self::assertSame('http://localhost:8099', (new SnoopScan(apiKey: 'k'))->baseUrl);
    }

    public function testAnExplicitBaseUrlWinsAndLosesItsTrailingSlashes(): void
    {
        putenv('SNOOPSCAN_BASE_URL=http://localhost:8099');
        self::assertSame(
            'https://self.example.com',
            (new SnoopScan(apiKey: 'k', baseUrl: 'https://self.example.com//'))->baseUrl,
        );
    }

    public function testALargerEngineTimeoutWidensTheHttpDeadline(): void
    {
        self::assertSame(130.0, SnoopScan::httpTimeoutFor(['timeout' => 120_000], 60.0));
    }

    public function testTheClientDeadlineIsNeverNarrowed(): void
    {
        self::assertSame(120.0, SnoopScan::httpTimeoutFor(['timeout' => 5_000], 120.0));
    }

    public function testNoEngineTimeoutFallsBackToTheClientDeadline(): void
    {
        self::assertSame(120.0, SnoopScan::httpTimeoutFor([], 120.0));
        self::assertSame(120.0, SnoopScan::httpTimeoutFor(['query' => 'widgets'], 120.0));
    }

    public function testANonNumericEngineTimeoutIsIgnored(): void
    {
        self::assertSame(120.0, SnoopScan::httpTimeoutFor(['timeout' => 'soon'], 120.0));
        self::assertSame(120.0, SnoopScan::httpTimeoutFor(['timeout' => null], 120.0));
    }

    public function testAFractionalEngineTimeoutCounts(): void
    {
        self::assertSame(140.5, SnoopScan::httpTimeoutFor(['timeout' => 130_500.0], 120.0));
    }
}
