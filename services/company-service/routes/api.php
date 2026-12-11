<?php

use App\Http\Controllers\Api\CompanyController;
use App\Http\Controllers\Internal\CompanyAuthorizationController;
use Illuminate\Support\Facades\Route;

Route::get('/health', fn (): array => ['service' => 'company-service', 'status' => 'ok']);

Route::middleware('company.machine:company.authorize')
    ->post('internal/v1/companies/{companyId}/authorization', CompanyAuthorizationController::class);

Route::middleware('company.boundary')->prefix('v1')->group(function (): void {
    Route::get('companies', [CompanyController::class, 'index']);
    Route::post('companies', [CompanyController::class, 'store']);
    Route::get('companies/{companyId}', [CompanyController::class, 'show']);
    Route::get('companies/{companyId}/permissions', [CompanyController::class, 'permissions']);
    Route::get('companies/{companyId}/authorization-policy', [CompanyController::class, 'authorizationPolicy']);
    Route::put('companies/{companyId}/authorization-policy', [CompanyController::class, 'updateAuthorizationPolicy']);
    Route::patch('companies/{companyId}', [CompanyController::class, 'update']);
    Route::delete('companies/{companyId}', [CompanyController::class, 'destroy']);
    Route::post('companies/{companyId}/archive', [CompanyController::class, 'archive']);
    Route::post('companies/{companyId}/restore', [CompanyController::class, 'restore']);
});
