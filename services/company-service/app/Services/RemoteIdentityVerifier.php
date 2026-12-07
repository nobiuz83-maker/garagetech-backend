<?php

namespace App\Services;

use App\Auth\SecurityFailure;
use Illuminate\Http\Client\PendingRequest;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\Http;
use Illuminate\Support\Str;
use Throwable;

class RemoteIdentityVerifier
{
    public function verify(Request $request): string
    {
        $sessionCookieName = config('remote_auth.session_cookie');
        $sessionCookie = $request->cookies->get($sessionCookieName);
        if (! is_string($sessionCookie) || $sessionCookie === '') {
            throw new SecurityFailure('AUTHENTICATION_REQUIRED', 401);
        }

        $this->requireConfiguration();
        $isRead = $request->isMethod('GET') || $request->isMethod('HEAD');
        $method = $isRead ? 'GET' : 'POST';
        $target = '/api/internal/v1/identity/validate';
        $body = $isRead ? '' : '{}';
        $timestamp = (string) now()->timestamp;
        $nonce = Str::random(32);
        $canonicalRequest = implode("\n", [$method, $target, $timestamp, $nonce, hash('sha256', $body)]);
        $signingKey = file_get_contents(config('remote_auth.signing_key_file'));
        if (! is_string($signingKey) || strlen($signingKey) < 32) {
            throw new SecurityFailure('AUTHENTICATION_UNAVAILABLE');
        }

        $headers = [
            'Accept' => 'application/json',
            'Cookie' => $sessionCookieName.'='.rawurlencode($sessionCookie),
            'X-Internal-Service' => 'company-service',
            'X-Internal-Timestamp' => $timestamp,
            'X-Internal-Nonce' => $nonce,
            'X-Internal-Signature' => hash_hmac('sha256', $canonicalRequest, $signingKey),
        ];
        if (! $isRead && $request->hasHeader('X-XSRF-TOKEN')) {
            $headers['X-XSRF-TOKEN'] = $request->header('X-XSRF-TOKEN');
        }

        try {
            $client = $this->httpClient()->withHeaders($headers);
            $url = rtrim((string) config('remote_auth.url'), '/').$target;
            $response = $isRead
                ? $client->get($url)
                : $client->withBody($body, 'application/json')->post($url);
        } catch (Throwable) {
            throw new SecurityFailure('AUTHENTICATION_UNAVAILABLE');
        }

        if ($response->status() === 401) {
            throw new SecurityFailure('AUTHENTICATION_REQUIRED', 401);
        }
        if ($response->status() === 419) {
            throw new SecurityFailure('CSRF_TOKEN_MISMATCH', 419);
        }
        if (! $response->successful()) {
            throw new SecurityFailure('AUTHENTICATION_UNAVAILABLE');
        }

        $subject = $response->json('subject');
        if (! is_string($subject) || ! preg_match('/^[1-9][0-9]{0,19}$/D', $subject)) {
            throw new SecurityFailure('AUTHENTICATION_UNAVAILABLE');
        }

        return $subject;
    }

    private function requireConfiguration(): void
    {
        if (! is_string(config('remote_auth.url')) || ! str_starts_with((string) config('remote_auth.url'), 'https://')) {
            throw new SecurityFailure('AUTHENTICATION_UNAVAILABLE');
        }

        foreach (['ca_certificate_file', 'client_certificate_file', 'client_key_file', 'signing_key_file'] as $setting) {
            $file = config("remote_auth.{$setting}");
            if (! is_string($file) || ! is_readable($file)) {
                throw new SecurityFailure('AUTHENTICATION_UNAVAILABLE');
            }
        }
    }

    private function httpClient(): PendingRequest
    {
        return Http::withOptions([
            'verify' => config('remote_auth.ca_certificate_file'),
            'cert' => config('remote_auth.client_certificate_file'),
            'ssl_key' => config('remote_auth.client_key_file'),
            'connect_timeout' => config('remote_auth.connect_timeout_seconds'),
            'timeout' => config('remote_auth.timeout_seconds'),
            'allow_redirects' => false,
        ]);
    }
}
