<?php

use App\Http\Controllers\Api\InterventionController;
use App\Http\Controllers\Api\ServiceCatalogController;
use Illuminate\Support\Facades\Route;

Route::get('/health', fn (): array => ['service' => 'interventions-service', 'status' => 'ok']);

Route::middleware(['company.boundary', 'company.permission:interventions.read'])
    ->prefix('v1')->group(function (): void {
        Route::get('interventions', [InterventionController::class, 'index']);
        Route::get('interventions/{intervention}', [InterventionController::class, 'show']);
    });

Route::middleware(['company.boundary', 'company.permission:interventions.catalog.read'])
    ->prefix('v1')->group(function (): void {
        Route::get('catalog/services', [ServiceCatalogController::class, 'index']);
    });

Route::middleware(['company.boundary', 'company.permission:interventions.write'])
    ->prefix('v1')->group(function (): void {
        Route::post('interventions', [InterventionController::class, 'store']);
        Route::put('interventions/{intervention}', [InterventionController::class, 'update']);
        Route::post('interventions/{intervention}/status', [InterventionController::class, 'changeStatus']);
    });

Route::middleware(['company.boundary', 'company.permission:interventions.catalog.manage'])
    ->prefix('v1')->group(function (): void {
        Route::put('catalog/services/{service}', [ServiceCatalogController::class, 'save'])
            ->where('service', '[A-Za-z0-9_-]+');
    });
