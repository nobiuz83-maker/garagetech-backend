<?php

use App\Http\Controllers\Api\AccountingBillController;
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

Route::middleware(['company.boundary', 'company.permission:accounting.read'])
    ->prefix('v1/accounting')->group(function (): void {
        Route::get('bills', [AccountingBillController::class, 'index']);
        Route::get('tax-policy', [AccountingBillController::class, 'taxPolicy']);
    });

Route::middleware(['company.boundary', 'company.permission:accounting.bills.write'])
    ->prefix('v1/accounting')->group(function (): void {
        Route::post('bills', [AccountingBillController::class, 'store']);
        Route::post('bills/{billId}/cancel', [AccountingBillController::class, 'cancel']);
    });

Route::middleware(['company.boundary', 'company.permission:accounting.bills.post'])
    ->prefix('v1/accounting')->group(function (): void {
        Route::post('bills/{billId}/post', [AccountingBillController::class, 'post']);
    });

Route::middleware(['company.boundary', 'company.permission:accounting.supplier_payments.record'])
    ->prefix('v1/accounting')->group(function (): void {
        Route::post('bills/{billId}/payments', [AccountingBillController::class, 'payment']);
    });

Route::middleware(['company.boundary', 'company.permission:accounting.tax_policies.manage'])
    ->prefix('v1/accounting')->group(function (): void {
        Route::put('tax-policy', [AccountingBillController::class, 'saveTaxPolicy']);
    });
