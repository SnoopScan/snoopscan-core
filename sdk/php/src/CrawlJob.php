<?php

declare(strict_types=1);

namespace SnoopScan;

/**
 * A crawl or batch job: what it is doing and how far it has got.
 *
 * `finished` is true once the job has stopped (completed, failed or
 * cancelled), so a caller polling it need not hard-code the three statuses.
 */
final class CrawlJob
{
    private const TERMINAL = ['completed', 'failed', 'cancelled'];

    public readonly bool $finished;

    /**
     * @param array<string, mixed> $cost
     * @param array<string, mixed> $raw
     */
    public function __construct(
        public readonly string $id,
        public readonly string $status,
        public readonly int $total = 0,
        public readonly int $completed = 0,
        public readonly int $failed = 0,
        public readonly array $cost = [],
        public readonly array $raw = [],
    ) {
        $this->finished = in_array($status, self::TERMINAL, true);
    }

    /**
     * @param array<string, mixed> $data
     */
    public static function fromArray(array $data): self
    {
        return new self(
            id: (string) ($data['id'] ?? ''),
            status: (string) ($data['status'] ?? ''),
            total: (int) ($data['total'] ?? 0),
            completed: (int) ($data['completed'] ?? 0),
            failed: (int) ($data['failed'] ?? 0),
            cost: is_array($data['cost'] ?? null) ? $data['cost'] : [],
            raw: $data,
        );
    }
}
