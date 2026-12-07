<?php

namespace App\Http\Controllers\Internal;

use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;

final class IdentitySessionValidationController
{
    public function __invoke(Request $request): JsonResponse
    {
        return response()->json([
            'subject' => (string) $request->user('web')->getAuthIdentifier(),
        ])->header('Cache-Control', 'no-store');
    }
}
