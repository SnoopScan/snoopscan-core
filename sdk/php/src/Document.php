<?php

declare(strict_types=1);

namespace SnoopScan;

/**
 * A fetched, extracted page: from a scrape, or one row of a crawl or batch.
 *
 * The typed properties are a curated view. `raw` keeps the payload exactly as
 * it arrived, so anything the API adds later, or anything a caller wants to
 * dump verbatim, is never lost to parsing.
 */
final class Document
{
    /**
     * @param list<mixed>               $links
     * @param array<string, mixed>|null $json
     * @param array<string, mixed>      $metadata
     * @param array<string, mixed>      $raw
     */
    public function __construct(
        public readonly ?string $markdown = null,
        public readonly ?string $html = null,
        public readonly ?string $rawHtml = null,
        public readonly array $links = [],
        public readonly ?array $json = null,
        public readonly array $metadata = [],
        public readonly Cost $cost = new Cost(),
        public readonly array $raw = [],
    ) {
    }

    /**
     * @param array<string, mixed> $data A scrape payload or a crawl page row.
     */
    public static function fromArray(array $data): self
    {
        return new self(
            markdown: isset($data['markdown']) ? (string) $data['markdown'] : null,
            html: isset($data['html']) ? (string) $data['html'] : null,
            rawHtml: isset($data['rawHtml']) ? (string) $data['rawHtml'] : null,
            links: is_array($data['links'] ?? null) ? array_values($data['links']) : [],
            json: is_array($data['json'] ?? null) ? $data['json'] : null,
            metadata: is_array($data['metadata'] ?? null) ? $data['metadata'] : [],
            cost: Cost::fromArray(is_array($data['cost'] ?? null) ? $data['cost'] : null),
            raw: $data,
        );
    }

    public function title(): ?string
    {
        return isset($this->metadata['title']) ? (string) $this->metadata['title'] : null;
    }

    public function url(): ?string
    {
        return isset($this->metadata['url']) ? (string) $this->metadata['url'] : null;
    }

    public function pageType(): string
    {
        return isset($this->metadata['pageType']) ? (string) $this->metadata['pageType'] : 'unknown';
    }

    public function wordCount(): int
    {
        return (int) ($this->metadata['wordCount'] ?? 0);
    }

    /** 0-1. Treat anything below 0.5 as suspect and cross-check it. */
    public function extractionConfidence(): float
    {
        return (float) ($this->metadata['extractionConfidence'] ?? 0.0);
    }

    public function isSuspect(): bool
    {
        return $this->extractionConfidence() < 0.5;
    }
}
