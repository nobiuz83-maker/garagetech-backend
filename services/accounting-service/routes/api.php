<?php

use App\Http\Controllers\Api\AccountingJournalController;
use Illuminate\Support\Facades\Route;

Route::get('/health', fn (): array => ['service' => 'accounting-service', 'status' => 'ok']);

Route::middleware(['company.boundary', 'company.permission:accounting.read'])
    ->prefix('v1/accounting')->group(function (): void {
        Route::get('journal', [AccountingJournalController::class, 'index']);
    });

Route::middleware(['company.boundary', 'company.permission:accounting.journal.post'])
    ->prefix('v1/accounting')->group(function (): void {
        Route::post('journal', [AccountingJournalController::class, 'store']);
    });

Route::middleware(['company.boundary', 'company.permission:accounting.periods.close'])
    ->prefix('v1/accounting')->group(function (): void {
        Route::post('periods', [AccountingJournalController::class, 'closePeriod']);
    });
