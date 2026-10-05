<?php

declare(strict_types=1);

/*
 * Router for PHP's built-in web server, used only by the test suite.
 *
 * Serves responses the test queued in <state>/queue.json, in order, and
 * records every request it sees in <state>/requests.json. A queued response
 * marked "repeat" stays at the head of the queue and answers every request
 * after it. The state directory comes from SNOOPSCAN_MOCK_DIR.
 */

$dir = getenv('SNOOPSCAN_MOCK_DIR');
if ($dir === false || $dir === '') {
    http_response_code(500);
    echo 'SNOOPSCAN_MOCK_DIR is not set';

    return true;
}

$lock = fopen($dir . '/lock', 'c');
flock($lock, LOCK_EX);

$readJson = static function (string $file): array {
    if (!is_file($file)) {
        return [];
    }
    $decoded = json_decode((string) file_get_contents($file), true);

    return is_array($decoded) ? $decoded : [];
};

// Record the request.
$files = [];
foreach ($_FILES as $field => $file) {
    $files[] = [
        'field' => $field,
        'filename' => $file['name'],
        'type' => $file['type'],
        // Base64, so binary uploads survive the trip through JSON.
        'content' => is_file($file['tmp_name']) ? base64_encode((string) file_get_contents($file['tmp_name'])) : null,
    ];
}
$uri = $_SERVER['REQUEST_URI'] ?? '/';
$requests = $readJson($dir . '/requests.json');
$requests[] = [
    'method' => $_SERVER['REQUEST_METHOD'] ?? 'GET',
    'uri' => $uri,
    'path' => parse_url($uri, PHP_URL_PATH),
    'query' => $_GET,
    'headers' => array_change_key_case(getallheaders(), CASE_LOWER),
    'body' => base64_encode((string) file_get_contents('php://input')),
    'post' => $_POST,
    'files' => $files,
];
file_put_contents($dir . '/requests.json', json_encode($requests, JSON_UNESCAPED_SLASHES));

// Pick the response.
$queue = $readJson($dir . '/queue.json');
$response = $queue[0] ?? null;
if ($response !== null && empty($response['repeat'])) {
    array_shift($queue);
    file_put_contents($dir . '/queue.json', json_encode($queue, JSON_UNESCAPED_SLASHES));
}

flock($lock, LOCK_UN);
fclose($lock);

if ($response === null) {
    http_response_code(599);
    header('Content-Type: text/plain');
    echo 'mock server: no response queued';

    return true;
}

if (!empty($response['delay'])) {
    usleep((int) ($response['delay'] * 1_000_000));
}

http_response_code((int) ($response['status'] ?? 200));
$headers = $response['headers'] ?? [];
if (!isset($headers['Content-Type'])) {
    $headers['Content-Type'] = 'application/json';
}
foreach ($headers as $name => $value) {
    header($name . ': ' . $value);
}
echo $response['body'] ?? '';

return true;
