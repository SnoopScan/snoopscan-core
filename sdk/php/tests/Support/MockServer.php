<?php

declare(strict_types=1);

namespace SnoopScan\Tests\Support;

/**
 * A real HTTP server on 127.0.0.1 (PHP's built-in one, running tests/router.php)
 * that answers with queued responses and records what it was sent.
 *
 * Started once per test class and stopped by terminating that one process.
 */
final class MockServer
{
    /** @var resource|null */
    private $process = null;

    public readonly string $dir;

    public readonly int $port;

    public function __construct()
    {
        $this->dir = sys_get_temp_dir() . '/snoopscan-php-mock-' . bin2hex(random_bytes(6));
        mkdir($this->dir, 0700, true);
        $this->port = self::freePort();
    }

    public function start(): void
    {
        $env = getenv();
        $env['SNOOPSCAN_MOCK_DIR'] = $this->dir;
        // The array form runs PHP directly, with no shell in between, so
        // proc_terminate() reaches the server itself.
        $this->process = proc_open(
            [PHP_BINARY, '-S', '127.0.0.1:' . $this->port, dirname(__DIR__) . '/router.php'],
            [
                0 => ['file', '/dev/null', 'r'],
                1 => ['file', $this->dir . '/server.log', 'a'],
                2 => ['file', $this->dir . '/server.log', 'a'],
            ],
            $pipes,
            null,
            $env,
        );
        if (!is_resource($this->process)) {
            throw new \RuntimeException('could not start the mock server');
        }

        $deadline = microtime(true) + 10;
        while (microtime(true) < $deadline) {
            $socket = @fsockopen('127.0.0.1', $this->port, $errno, $errstr, 0.2);
            if ($socket !== false) {
                fclose($socket);

                return;
            }
            usleep(50_000);
        }
        $this->stop();
        throw new \RuntimeException('the mock server did not start listening');
    }

    public function stop(): void
    {
        if (is_resource($this->process)) {
            proc_terminate($this->process);
            proc_close($this->process);
        }
        $this->process = null;
        foreach (glob($this->dir . '/*') ?: [] as $file) {
            unlink($file);
        }
        if (is_dir($this->dir)) {
            rmdir($this->dir);
        }
    }

    public function url(): string
    {
        return 'http://127.0.0.1:' . $this->port;
    }

    public function reset(): void
    {
        file_put_contents($this->dir . '/queue.json', '[]');
        file_put_contents($this->dir . '/requests.json', '[]');
    }

    /**
     * Queue one response.
     *
     * @param array<string, mixed>|string $body   An array is sent as JSON; a string as it is.
     * @param array<string, string>       $headers
     */
    public function queue(int $status, array|string $body, array $headers = [], bool $repeat = false, float $delay = 0): void
    {
        $queue = json_decode((string) file_get_contents($this->dir . '/queue.json'), true) ?: [];
        if (is_array($body)) {
            $body = json_encode($body, JSON_UNESCAPED_SLASHES);
        } elseif (!isset($headers['Content-Type'])) {
            $headers['Content-Type'] = 'text/html';
        }
        $queue[] = [
            'status' => $status,
            'body' => $body,
            'headers' => $headers === [] ? new \stdClass() : $headers,
            'repeat' => $repeat,
            'delay' => $delay,
        ];
        file_put_contents($this->dir . '/queue.json', json_encode($queue, JSON_UNESCAPED_SLASHES));
    }

    /** Queue a success envelope around $data. */
    public function ok(mixed $data): void
    {
        $this->queue(200, ['success' => true, 'data' => $data]);
    }

    /**
     * Queue an error envelope.
     *
     * @param array<string, mixed> $detail
     * @param array<string, string> $headers
     */
    public function fail(int $status, string $code, string $message, array $detail = [], array $headers = [], bool $repeat = false): void
    {
        $error = ['code' => $code, 'message' => $message];
        if ($detail !== []) {
            $error['detail'] = $detail;
        }
        $this->queue($status, ['success' => false, 'error' => $error], $headers, $repeat);
    }

    /**
     * @return list<array<string, mixed>>
     */
    public function requests(): array
    {
        $requests = json_decode((string) file_get_contents($this->dir . '/requests.json'), true) ?: [];
        foreach ($requests as &$request) {
            $request['body'] = (string) base64_decode($request['body'], true);
            foreach ($request['files'] as &$file) {
                $file['content'] = $file['content'] === null ? null : (string) base64_decode($file['content'], true);
            }
            unset($file);
        }
        unset($request);

        return $requests;
    }

    /**
     * @return array<string, mixed>
     */
    public function lastRequest(): array
    {
        $requests = $this->requests();
        if ($requests === []) {
            throw new \RuntimeException('no request was recorded');
        }

        return $requests[count($requests) - 1];
    }

    /**
     * The JSON body of the last request, decoded to objects so `{}` and `[]`
     * can be told apart.
     */
    public function lastJsonBody(): mixed
    {
        return json_decode($this->lastRequest()['body'], false);
    }

    private static function freePort(): int
    {
        $socket = stream_socket_server('tcp://127.0.0.1:0', $errno, $errstr);
        if ($socket === false) {
            throw new \RuntimeException("no free port: {$errstr}");
        }
        $name = (string) stream_socket_get_name($socket, false);
        fclose($socket);

        return (int) substr($name, strrpos($name, ':') + 1);
    }
}
