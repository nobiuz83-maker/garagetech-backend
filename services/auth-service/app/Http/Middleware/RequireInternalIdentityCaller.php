<?php

namespace App\Http\Middleware;

use App\Auth\SecurityFailure;
use Closure;
use Illuminate\Http\Request;
use Symfony\Component\HttpFoundation\Response;

final class RequireInternalIdentityCaller
{
    public function handle(Request $request, Closure $next): Response
    {
        if (! in_array($request->attributes->get('internal_service_name'), config('internal_auth.identity_callers', []), true)) {
            throw new SecurityFailure('UNAUTHORIZED_CALLER', 403);
        }

        return $next($request);
    }
}
