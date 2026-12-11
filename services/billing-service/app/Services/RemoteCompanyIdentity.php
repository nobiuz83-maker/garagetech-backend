<?php

namespace App\Services;

use App\Auth\CompanyActor;
use App\Auth\SecurityFailure;
use Illuminate\Http\Client\PendingRequest;
use Illuminate\Http\Client\Response;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\Http;
use Illuminate\Support\Str;
use Symfony\Component\HttpFoundation\Cookie;
use Throwable;

final class RemoteCompanyIdentity
{
    public function __construct(private CompanyRequestSignature $signature) {}

    /** @param list<string> $permissions */
    public function verify(Request $request, array $permissions, string $purpose): CompanyActor
    {
        $companyId = $request->header('X-Company-ID', '');
        $requestId = $request->header('X-Request-ID', '');
        $sessionCookieName = config('remote_auth.session_cookie');
        $sessionCookie = $request->cookies->get($sessionCookieName);
        if (! is_string($sessionCookie) || $sessionCookie === '') {
            throw new SecurityFailure('UNAUTHENTICATED', 401);
        }
        if (! Str::isUuid($companyId) || ! Str::isUuid($requestId)) {
            throw new SecurityFailure('COMPANY_CONTEXT_REQUIRED', 400);
        }

        $isRead = $purpose === 'resource.read';
        if (! $isRead && (! $request->hasHeader('X-XSRF-TOKEN') || $request->header('X-XSRF-TOKEN') === '')) {
            throw new SecurityFailure('CSRF_TOKEN_MISMATCH', 419);
        }

        $userId = $this->verifyAuthenticatedSession($request, $sessionCookieName, $sessionCookie, $isRead);
        $authorization = $this->requestCompanyAuthorization($request, $companyId, $requestId, $userId, $permissions);
        $payload = $authorization->json('data');

        if ($authorization->status() !== 200) {
            if (in_array($authorization->status(), [403, 404], true)) {
                throw new SecurityFailure('COMPANY_ACCESS_DENIED', 403);
            }

            throw new SecurityFailure('AUTHORIZATION_UNAVAILABLE');
        }

        if (! is_array($payload)
            || ($payload['companyId'] ?? null) !== $companyId
            || ($payload['companyStatus'] ?? null) !== 'active'
            || ($payload['membershipStatus'] ?? null) !== 'active'
            || ($payload['authorized'] ?? null) !== true
            || ! is_string($payload['membershipId'] ?? null)
            || ! Str::isUuid($payload['membershipId'])
            || ! is_int($payload['authorizationVersion'] ?? null)
            || $payload['authorizationVersion'] < 1
            || ! is_array($payload['permissions'] ?? null)
            || array_diff($permissions, $payload['permissions']) !== []
            || ! $this->hasValidAuthorizationPolicy($payload['authorizationPolicy'] ?? null)) {
            throw new SecurityFailure('COMPANY_ACCESS_DENIED', 403);
        }

        return new CompanyActor(
            $userId,
            $companyId,
            $payload['membershipId'],
            $payload['authorizationVersion'],
            $permissions,
            $requestId,
            $payload['authorizationPolicy']['distinctAuthorPermissions'],
        );
    }

    private function hasValidAuthorizationPolicy(mixed $authorizationPolicy): bool
    {
        if (! is_array($authorizationPolicy)
            || array_keys($authorizationPolicy) !== ['version', 'distinctAuthorPermissions']
            || ! is_int($authorizationPolicy['version'] ?? null)
            || $authorizationPolicy['version'] < 1
            || ! is_array($authorizationPolicy['distinctAuthorPermissions'] ?? null)) {
            return false;
        }

        foreach ($authorizationPolicy['distinctAuthorPermissions'] as $permission => $isRequired) {
            if (! is_string($permission) || ! str_starts_with($permission, config('company_security.permission_prefix').'.')
                || ! is_bool($isRequired)) {
                return false;
            }
        }

        return true;
    }

    private function verifyAuthenticatedSession(Request $request, string $cookieName, string $cookie, bool $isRead): string
    {
        $target = '/api/internal/v1/identity/validate';
        $method = $isRead ? 'GET' : 'POST';
        $body = $isRead ? '' : '{}';
        $timestamp = (string) now()->timestamp;
        $nonce = Str::random(32);
        $key = $this->readSigningKey(config('remote_auth.signing_key_file'));
        $canonicalRequest = implode("\n", [$method, $target, $timestamp, $nonce, hash('sha256', $body)]);
        $headers = [
            'Accept' => 'application/json',
            'Cookie' => $cookieName.'='.rawurlencode($cookie),
            'X-Internal-Service' => config('remote_auth.service_name'),
            'X-Internal-Timestamp' => $timestamp,
            'X-Internal-Nonce' => $nonce,
            'X-Internal-Signature' => hash_hmac('sha256', $canonicalRequest, $key),
        ];
        if (! $isRead) {
            $headers['X-XSRF-TOKEN'] = $request->header('X-XSRF-TOKEN');
        }

        try {
            $client = $this->httpClient(
                config('remote_auth.url'),
                config('remote_auth.ca_certificate_file'),
                config('remote_auth.client_certificate_file'),
                config('remote_auth.client_key_file'),
                $headers,
                config('remote_auth.connect_timeout_seconds', 0.5),
                config('remote_auth.timeout_seconds', 2),
            );
            $url = rtrim((string) config('remote_auth.url'), '/').$target;
            $response = $isRead ? $client->get($url) : $client->withBody($body, 'application/json')->post($url);
        } catch (Throwable) {
            throw new SecurityFailure('AUTHENTICATION_UNAVAILABLE');
        }

        $this->rememberSafeAuthenticationCookies($request, $response);

        if ($response->status() === 401) {
            if (in_array($response->json('error'), [
                'UNAUTHORIZED_CALLER',
                'INVALID_REQUEST_SIGNATURE',
                'MUTUAL_TLS_REQUIRED',
                'REPLAYED_REQUEST',
            ], true)) {
                throw new SecurityFailure('AUTHENTICATION_UNAVAILABLE');
            }

            throw new SecurityFailure('UNAUTHENTICATED', 401);
        }
        if ($response->status() === 419) {
            throw new SecurityFailure('CSRF_TOKEN_MISMATCH', 419);
        }
        if (! $response->successful()) {
            throw new SecurityFailure('AUTHENTICATION_UNAVAILABLE');
        }

        $subject = $response->json('subject');
        if (! is_string($subject) || ! preg_match('/^[1-9][0-9]{0,19}$/D', $subject)) {
            throw new SecurityFailure('DEPENDENCY_INVALID_RESPONSE');
        }

        return $subject;
    }

    private function rememberSafeAuthenticationCookies(Request $request, Response $response): void
    {
        $responseHeaders = $response->headers();
        $setCookieHeaders = $responseHeaders['Set-Cookie'] ?? $responseHeaders['set-cookie'] ?? [];
        if (is_string($setCookieHeaders)) {
            $setCookieHeaders = [$setCookieHeaders];
        }
        if (! is_array($setCookieHeaders)) {
            return;
        }

        $sessionCookieName = (string) config('remote_auth.session_cookie');
        $safeCookies = [];
        foreach ($setCookieHeaders as $setCookieHeader) {
            if (! is_string($setCookieHeader)) {
                continue;
            }

            try {
                $cookie = Cookie::fromString($setCookieHeader);
            } catch (\InvalidArgumentException) {
                continue;
            }

            $isSessionCookie = $cookie->getName() === $sessionCookieName && $cookie->isHttpOnly();
            $isCsrfCookie = $cookie->getName() === 'XSRF-TOKEN';
            if ((! $isSessionCookie && ! $isCsrfCookie)
                || ! $cookie->isSecure()
                || $cookie->getDomain() !== null
                || $cookie->getPath() !== '/'
                || strtolower((string) $cookie->getSameSite()) !== 'lax') {
                continue;
            }

            $safeCookies[] = $cookie;
        }

        if ($safeCookies !== []) {
            $request->attributes->set('company_auth_cookies', $safeCookies);
        }
    }

    /** @param array<string, string> $headers */
    private function requestCompanyAuthorization(Request $request, string $companyId, string $requestId, string $userId, array $permissions): Response
    {
        $target = '/api/internal/v1/companies/'.$companyId.'/authorization';
        $body = json_encode(['userId' => $userId, 'requiredPermissions' => $permissions], JSON_THROW_ON_ERROR);
        $timestamp = (string) now()->timestamp;
        $nonce = Str::random(32);
        $headers = [
            'Accept' => 'application/json',
            'Content-Type' => 'application/json',
            'X-Internal-Service' => config('company_service.service_name'),
            'X-Company-ID' => $companyId,
            'X-Request-ID' => $requestId,
            'X-Internal-Timestamp' => $timestamp,
            'X-Internal-Nonce' => $nonce,
        ];
        $headers['X-Internal-Signature'] = hash_hmac(
            'sha256',
            $this->signature->canonical('POST', $target, $headers, $body),
            $this->readSigningKey(config('company_service.signing_key_file')),
        );

        try {
            $client = $this->httpClient(
                config('company_service.url'),
                config('company_service.ca_certificate_file'),
                config('company_service.client_certificate_file'),
                config('company_service.client_key_file'),
                $headers,
                config('company_service.connect_timeout_seconds'),
                config('company_service.timeout_seconds'),
            );

            return $client->withBody($body, 'application/json')
                ->post(rtrim((string) config('company_service.url'), '/').$target);
        } catch (Throwable) {
            throw new SecurityFailure('AUTHORIZATION_UNAVAILABLE');
        }
    }

    /** @param array<string, string> $headers */
    private function httpClient(mixed $url, mixed $caFile, mixed $certificateFile, mixed $keyFile, array $headers, mixed $connectTimeout, mixed $timeout): PendingRequest
    {
        $parts = is_string($url) ? parse_url($url) : false;
        if (! is_array($parts) || ($parts['scheme'] ?? null) !== 'https' || empty($parts['host'])
            || isset($parts['user']) || isset($parts['pass']) || isset($parts['query']) || isset($parts['fragment'])) {
            throw new SecurityFailure('AUTHORIZATION_UNAVAILABLE');
        }

        foreach ([$caFile, $certificateFile, $keyFile] as $file) {
            if (! is_string($file) || ! is_readable($file)) {
                throw new SecurityFailure('AUTHORIZATION_UNAVAILABLE');
            }
        }
        if (! is_numeric($connectTimeout) || $connectTimeout <= 0 || ! is_numeric($timeout) || $timeout <= 0) {
            throw new SecurityFailure('AUTHORIZATION_UNAVAILABLE');
        }

        return Http::withOptions([
            'verify' => $caFile,
            'cert' => $certificateFile,
            'ssl_key' => $keyFile,
            'connect_timeout' => $connectTimeout,
            'timeout' => $timeout,
            'allow_redirects' => false,
        ])->withHeaders($headers);
    }

    private function readSigningKey(mixed $keyFile): string
    {
        if (! is_string($keyFile) || ! is_readable($keyFile)) {
            throw new SecurityFailure('AUTHORIZATION_UNAVAILABLE');
        }

        $signingKey = file_get_contents($keyFile);
        if (! is_string($signingKey) || strlen($signingKey) < 32) {
            throw new SecurityFailure('AUTHORIZATION_UNAVAILABLE');
        }

        return $signingKey;
    }
}
