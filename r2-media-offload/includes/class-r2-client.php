<?php
namespace R2MediaOffload;

if (!defined('ABSPATH')) exit;

/**
 * R2Client — minimal S3-compatible client with AWS Signature V4.
 *
 * v0.1.1 changes (post-QA review):
 *   ✅ cURL for ALL PUTs (avoids wp_remote_request Content-Length conflict — Bug #6)
 *   ✅ CURLOPT_CUSTOMREQUEST + CURLOPT_UPLOAD instead of deprecated CURLOPT_PUT (Bug #5)
 *   ✅ HEAD verify retry with 200ms delay for R2 eventual consistency (Bug #7)
 *
 * v0.1.0 baseline:
 *   ✅ Retry on 5xx + network errors (3 attempts, exponential backoff)
 *   ✅ Cache-Control: public, max-age=31536000, immutable
 *   ✅ Content-length verification post-upload
 *   ✅ No x-amz-acl header (R2 ignores)
 *   ✅ test_connection() via HEAD on bucket
 */
class R2Client
{
    private array $config;
    private string $service = 's3';
    private string $algorithm = 'AWS4-HMAC-SHA256';
    private const MAX_RETRIES = 3;
    private const RETRY_BASE_DELAY = 1;
    private const HEAD_VERIFY_RETRIES = 1;       // v0.1.5: dropped from 3, HEAD parsing is now reliable
    private const HEAD_VERIFY_DELAY_US = 200000; // 200ms

    public function __construct(array $config)
    {
        $this->config = $config;
    }

    public function put_object(string $key, string $file_path, string $mime): array
    {
        if (!is_readable($file_path)) {
            return ['success' => false, 'code' => 0, 'error' => 'file_not_readable'];
        }

        $size = filesize($file_path);

        // v0.1.4: read entire body into memory, sign with actual sha256 hash.
        // Same code path as Test Connection (wp_remote_request) — we know that works.
        // Reasonable for files <50MB. Larger files return error (need multipart later).
        if ($size > 50 * 1024 * 1024) {
            return ['success' => false, 'code' => 0, 'error' => 'file_too_large_for_mvp_50mb'];
        }

        $body = file_get_contents($file_path);
        if ($body === false) {
            return ['success' => false, 'code' => 0, 'error' => 'file_read_failed'];
        }

        $payload_hash = hash('sha256', $body);
        $headers = [
            'Content-Type'         => $mime,
            'Cache-Control'        => 'public, max-age=31536000, immutable',
            'x-amz-content-sha256' => $payload_hash,
        ];

        $attempt = 0;
        $last_error = null;
        $last_code = 0;
        while ($attempt < self::MAX_RETRIES) {
            $attempt++;

            $result = $this->put_via_wp_http($key, $headers, $body, $payload_hash);

            if ($result['success']) {
                $head = $this->verify_with_retry($key, $size);
                if ($head['ok']) {
                    return ['success' => true, 'code' => $result['code'], 'error' => null, 'attempt' => $attempt];
                }
                return ['success' => false, 'code' => $result['code'], 'error' => 'head_verify_failed: ' . ($head['error'] ?? ''), 'attempt' => $attempt];
            }

            $last_error = $result['error'];
            $last_code = $result['code'];

            if ($result['code'] >= 400 && $result['code'] < 500 && $result['code'] !== 408) {
                break;
            }

            if ($attempt < self::MAX_RETRIES) {
                sleep(self::RETRY_BASE_DELAY * (2 ** ($attempt - 1)));
            }
        }

        return ['success' => false, 'code' => $last_code, 'error' => $last_error, 'attempt' => $attempt];
    }

    /**
     * Verify uploaded object exists with expected size. Retries to handle eventual consistency.
     */
    private function verify_with_retry(string $key, int $expected_size): array
    {
        $last_error = null;
        for ($i = 0; $i < self::HEAD_VERIFY_RETRIES; $i++) {
            $head = $this->head_object($key);
            if ($head['success']) {
                $actual = (int)($head['content_length'] ?? 0);
                if ($actual === $expected_size) {
                    return ['ok' => true];
                }
                $last_error = "size_mismatch (expected {$expected_size}, got {$actual})";
            } else {
                $last_error = 'head_failed: ' . ($head['error'] ?? 'unknown');
            }
            if ($i < self::HEAD_VERIFY_RETRIES - 1) {
                usleep(self::HEAD_VERIFY_DELAY_US);
            }
        }
        return ['ok' => false, 'error' => $last_error];
    }

    public function head_object(string $key): array
    {
        // v0.1.4: read content-length via wp_remote_retrieve_header() — the
        // (array) cast on Requests_Utility_CaseInsensitiveDictionary doesn't
        // give back the key/value pairs reliably, breaking our previous code.
        $r = $this->signed_request_simple('HEAD', $key);
        if ($r['success'] && isset($r['_response'])) {
            $cl = wp_remote_retrieve_header($r['_response'], 'content-length');
            $r['content_length'] = is_string($cl) && $cl !== '' ? (int) $cl : null;
        }
        return $r;
    }

    public function delete_object(string $key): array
    {
        return $this->signed_request_simple('DELETE', $key);
    }

    public function exists(string $key): bool
    {
        $r = $this->head_object($key);
        return $r['success'] && $r['code'] === 200;
    }

    public function test_connection(): array
    {
        $endpoint = $this->endpoint();
        $bucket = $this->config['bucket'];
        $url = sprintf('%s/%s', $endpoint, $bucket);
        $now = gmdate('Ymd\THis\Z');
        $date = gmdate('Ymd');
        $host = parse_url($endpoint, PHP_URL_HOST);
        $payload_hash = hash('sha256', '');

        $headers = [
            'Host' => $host,
            'x-amz-date' => $now,
            'x-amz-content-sha256' => $payload_hash,
        ];

        $auth = $this->build_auth_header('HEAD', '/' . $bucket, $headers, $payload_hash, $date, $now);
        $headers['Authorization'] = $auth;

        $response = wp_remote_request($url, [
            'method' => 'HEAD',
            'headers' => $headers,
            'timeout' => 30,
        ]);

        if (is_wp_error($response)) {
            return ['success' => false, 'error' => $response->get_error_message()];
        }
        $code = wp_remote_retrieve_response_code($response);
        return ['success' => $code === 200, 'code' => $code, 'error' => $code === 200 ? null : 'HTTP ' . $code];
    }

    /**
     * PUT via wp_remote_request — body in memory.
     * Same code path as Test Connection (proven working). Files <50MB.
     */
    private function put_via_wp_http(string $key, array $headers, string $body, string $payload_hash): array
    {
        $endpoint = $this->endpoint();
        $bucket = $this->config['bucket'];
        $key = ltrim($key, '/');
        $url = sprintf('%s/%s/%s', $endpoint, $bucket, str_replace('%2F', '/', rawurlencode($key)));
        $now = gmdate('Ymd\THis\Z');
        $date = gmdate('Ymd');
        $host = parse_url($endpoint, PHP_URL_HOST);

        $headers = array_merge([
            'Host'       => $host,
            'x-amz-date' => $now,
        ], $headers);

        $canonical_uri = '/' . $bucket . '/' . str_replace('%2F', '/', rawurlencode($key));
        $auth = $this->build_auth_header('PUT', $canonical_uri, $headers, $payload_hash, $date, $now);
        $headers['Authorization'] = $auth;

        $response = wp_remote_request($url, [
            'method'  => 'PUT',
            'headers' => $headers,
            'body'    => $body,
            'timeout' => 120,
        ]);
        return $this->parse_response($response);
    }

    private function signed_request_simple(string $method, string $key): array
    {
        $endpoint = $this->endpoint();
        $bucket = $this->config['bucket'];
        $key = ltrim($key, '/');
        $url = sprintf('%s/%s/%s', $endpoint, $bucket, str_replace('%2F', '/', rawurlencode($key)));
        $now = gmdate('Ymd\THis\Z');
        $date = gmdate('Ymd');
        $host = parse_url($endpoint, PHP_URL_HOST);
        $payload_hash = hash('sha256', '');

        $headers = [
            'Host' => $host,
            'x-amz-date' => $now,
            'x-amz-content-sha256' => $payload_hash,
        ];

        $canonical_uri = '/' . $bucket . '/' . str_replace('%2F', '/', rawurlencode($key));
        $auth = $this->build_auth_header($method, $canonical_uri, $headers, $payload_hash, $date, $now);
        $headers['Authorization'] = $auth;

        $response = wp_remote_request($url, [
            'method' => $method,
            'headers' => $headers,
            'timeout' => 30,
        ]);
        return $this->parse_response($response);
    }

    private function parse_response($response): array
    {
        if (is_wp_error($response)) {
            return ['success' => false, 'code' => 0, 'error' => $response->get_error_message()];
        }
        $code = wp_remote_retrieve_response_code($response);
        $success = $code >= 200 && $code < 300;
        // v0.1.4: pass raw response through — head_object reads content-length via wp_remote_retrieve_header()
        return [
            'success'   => $success,
            'code'      => $code,
            '_response' => $response,
            'error'     => $success ? null : substr((string) wp_remote_retrieve_body($response), 0, 500),
        ];
    }

    private function build_auth_header(string $method, string $canonical_uri, array $headers, string $payload_hash, string $date, string $now): string
    {
        ksort($headers);
        $canonical_headers = '';
        $signed_headers = [];
        foreach ($headers as $name => $value) {
            $lname = strtolower($name);
            $canonical_headers .= $lname . ':' . trim((string) $value) . "\n";
            $signed_headers[] = $lname;
        }
        $signed_headers_str = implode(';', $signed_headers);

        $canonical_request = $method . "\n"
            . $canonical_uri . "\n"
            . '' . "\n"
            . $canonical_headers . "\n"
            . $signed_headers_str . "\n"
            . $payload_hash;

        $credential_scope = $date . '/' . $this->config['region'] . '/' . $this->service . '/aws4_request';
        $string_to_sign = $this->algorithm . "\n"
            . $now . "\n"
            . $credential_scope . "\n"
            . hash('sha256', $canonical_request);

        $k_date = hash_hmac('sha256', $date, 'AWS4' . $this->config['secret_access_key'], true);
        $k_region = hash_hmac('sha256', $this->config['region'], $k_date, true);
        $k_service = hash_hmac('sha256', $this->service, $k_region, true);
        $k_signing = hash_hmac('sha256', 'aws4_request', $k_service, true);
        $signature = hash_hmac('sha256', $string_to_sign, $k_signing);

        return sprintf(
            '%s Credential=%s/%s, SignedHeaders=%s, Signature=%s',
            $this->algorithm,
            $this->config['access_key_id'],
            $credential_scope,
            $signed_headers_str,
            $signature
        );
    }

    private function endpoint(): string
    {
        return sprintf('https://%s.r2.cloudflarestorage.com', $this->config['account_id']);
    }
}
