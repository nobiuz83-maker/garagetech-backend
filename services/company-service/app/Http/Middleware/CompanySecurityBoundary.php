<?php

namespace App\Http\Middleware;

use App\Auth\SecurityFailure;
use App\Services\RemoteIdentityVerifier;
use Closure;
use Illuminate\Http\Request;
use Illuminate\Support\Str;
use Symfony\Component\HttpFoundation\Response;

final class CompanySecurityBoundary
{
    public function __construct(private RemoteIdentityVerifier $identityVerifier) {}

    public function handle(Request $request, Closure $next): Response
    {
        $requestId = $request->header('X-Request-ID', (string) Str::uuid());
        if (! Str::isUuid($requestId)) {
            throw new SecurityFailure('INVALID_REQUEST_ID', 400);
        }

        $request->headers->set('X-Request-ID', $requestId);
        $request->attributes->set('authenticated_user_id', $this->identityVerifier->verify($request));

        $response = $next($request);
        $response->headers->set('Cache-Control', 'no-store, private');
        $response->headers->set('X-Request-ID', $requestId);

        return $response;
    }
}
