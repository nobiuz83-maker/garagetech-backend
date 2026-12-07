<?php

use App\Http\Controllers\Api\CurrentUserController;
use App\Http\Controllers\Internal\IdentitySessionValidationController;
use App\Http\Middleware\VerifyInternalServiceRequest;
use Illuminate\Support\Facades\Route;

Route::get('/health', fn (): array => ['service' => 'auth-service', 'status' => 'ok']);
Route::get('/user', CurrentUserController::class)->middleware('auth:sanctum');

Route::middleware(['web', VerifyInternalServiceRequest::class, 'auth:web', 'throttle:120,1'])
    ->prefix('internal/v1')->group(function (): void {
        Route::get('identity/validate', IdentitySessionValidationController::class)
            ->middleware('internal.identity-caller');
        Route::post('identity/validate', IdentitySessionValidationController::class)
            ->middleware('internal.identity-caller');
    });
