<?php

declare(strict_types=1);

namespace SnoopScan;

/**
 * What a request actually cost. Failed requests carry no cost.
 *
 * The API's keys are snake_case (tiers_attempted, proxy_bytes); the
 * properties here are camelCase. Anything missing reads as null, 0, false or
 * an empty list.
 */
final class Cost
{
    /**
     * @param list<string> $tiersAttempted
     */
    public function __construct(
        public readonly ?string $tier = null,
        public readonly array $tiersAttempted = [],
        public readonly bool $proxyUsed = false,
        public readonly ?string $proxyType = null,
        public readonly int $proxyBytes = 0,
        public readonly int $browserMs = 0,
        public readonly ?string $extractionPath = null,
        public readonly bool $cached = false,
    ) {
    }

    /**
     * @param array<string, mixed>|null $data The API's `cost` object.
     */
    public static function fromArray(?array $data): self
    {
        $data ??= [];

        return new self(
            tier: isset($data['tier']) ? (string) $data['tier'] : null,
            tiersAttempted: is_array($data['tiers_attempted'] ?? null)
                ? array_values(array_map('strval', $data['tiers_attempted']))
                : [],
            proxyUsed: (bool) ($data['proxy_used'] ?? false),
            proxyType: isset($data['proxy_type']) ? (string) $data['proxy_type'] : null,
            proxyBytes: (int) ($data['proxy_bytes'] ?? 0),
            browserMs: (int) ($data['browser_ms'] ?? 0),
            extractionPath: isset($data['extraction_path']) ? (string) $data['extraction_path'] : null,
            cached: (bool) ($data['cached'] ?? false),
        );
    }
}
