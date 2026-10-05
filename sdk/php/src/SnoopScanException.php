<?php

declare(strict_types=1);

namespace SnoopScan;

/**
 * An error returned by the API, or by the client on its way there.
 *
 * Carries the machine-readable code so callers can branch on it: BLOCKED and
 * TARGET_ERROR mean different things and deserve different handling. The
 * Python and JavaScript clients call this SnoopScanError; PHP names
 * exceptions "...Exception".
 *
 * PHP's own getCode() is final and must be an int, so the API's string code
 * is getErrorCode(). getCode() returns the HTTP status (0 when there was no
 * response).
 */
class SnoopScanException extends \RuntimeException
{
    private string $errorCode;
    private string $apiMessage;
    /** @var array<string, mixed> */
    private array $detail;
    private int $status;
    private ?float $retryAfter;

    /**
     * @param array<string, mixed> $detail
     */
    public function __construct(
        string $errorCode,
        string $message,
        array $detail = [],
        int $status = 0,
        ?float $retryAfter = null,
        ?\Throwable $previous = null,
    ) {
        parent::__construct($errorCode . ': ' . $message, $status, $previous);
        $this->errorCode = $errorCode;
        $this->apiMessage = $message;
        $this->detail = $detail;
        $this->status = $status;
        $this->retryAfter = $retryAfter;
    }

    /** The API's machine code, e.g. BLOCKED, RATE_LIMITED, NETWORK_ERROR. */
    public function getErrorCode(): string
    {
        return $this->errorCode;
    }

    /** The message without the "CODE: " prefix that getMessage() carries. */
    public function getApiMessage(): string
    {
        return $this->apiMessage;
    }

    /** @return array<string, mixed> The error's detail map; empty when absent. */
    public function getDetail(): array
    {
        return $this->detail;
    }

    /** The HTTP status, or 0 when there was no response. */
    public function getStatus(): int
    {
        return $this->status;
    }

    /** Seconds from the response's Retry-After header, when it had one. */
    public function getRetryAfter(): ?float
    {
        return $this->retryAfter;
    }

    /** The target refused us at every tier tried; retrying as-is will not help. */
    public function isBlocked(): bool
    {
        return $this->errorCode === 'BLOCKED';
    }

    /**
     * The site responded, but not with the page: a genuine 404 or 5xx, not
     * us being blocked. Retrying will not help.
     */
    public function isTargetError(): bool
    {
        return $this->errorCode === 'TARGET_ERROR';
    }

    public function isRateLimited(): bool
    {
        return $this->errorCode === 'RATE_LIMITED';
    }
}
