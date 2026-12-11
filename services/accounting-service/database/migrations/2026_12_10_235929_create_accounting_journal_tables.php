<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

return new class extends Migration
{
    public function up(): void
    {
        Schema::create('accounting_company_locks', function (Blueprint $table): void {
            $table->uuid('company_id')->primary();
        });

        Schema::create('accounting_accounts', function (Blueprint $table): void {
            $table->uuid('company_id');
            $table->string('account_id', 80);
            $table->string('account_number', 32);
            $table->string('name', 255);
            $table->string('type', 16);
            $table->boolean('active')->default(true);
            $table->primary(['company_id', 'account_id'], 'accounting_accounts_pk');
            $table->unique(['company_id', 'account_number'], 'accounting_account_number_unique');
        });

        Schema::create('accounting_journal_entries', function (Blueprint $table): void {
            $table->uuid('company_id');
            $table->uuid('id');
            $table->date('entry_date');
            $table->string('reference', 120);
            $table->string('description', 1000);
            $table->string('source', 80);
            $table->string('actor_subject', 20)->nullable();
            $table->uuid('reversal_of')->nullable();
            $table->timestamp('created_at', 3);
            $table->primary(['company_id', 'id'], 'accounting_journal_entries_pk');
            $table->unique(['company_id', 'source', 'reference'], 'accounting_journal_reference_unique');
            $table->foreign(['company_id', 'reversal_of'], 'accounting_journal_reversal_fk')
                ->references(['company_id', 'id'])->on('accounting_journal_entries')->restrictOnDelete();
            $table->index(['company_id', 'entry_date', 'id'], 'accounting_journal_date_idx');
        });

        Schema::create('accounting_journal_lines', function (Blueprint $table): void {
            $table->uuid('company_id');
            $table->uuid('entry_id');
            $table->unsignedSmallInteger('line_number');
            $table->string('account_id', 80);
            $table->unsignedBigInteger('debit_cents')->default(0);
            $table->unsignedBigInteger('credit_cents')->default(0);
            $table->primary(['company_id', 'entry_id', 'line_number'], 'accounting_journal_lines_pk');
            $table->foreign(['company_id', 'entry_id'], 'accounting_journal_line_entry_fk')
                ->references(['company_id', 'id'])->on('accounting_journal_entries')->restrictOnDelete();
            $table->foreign(['company_id', 'account_id'], 'accounting_journal_line_account_fk')
                ->references(['company_id', 'account_id'])->on('accounting_accounts')->restrictOnDelete();
            $table->index(['company_id', 'account_id', 'entry_id'], 'accounting_journal_line_account_idx');
        });

        Schema::create('accounting_periods', function (Blueprint $table): void {
            $table->uuid('company_id');
            $table->uuid('id');
            $table->date('start_date');
            $table->date('end_date');
            $table->timestamp('closed_at', 3);
            $table->primary(['company_id', 'id'], 'accounting_periods_pk');
            $table->index(['company_id', 'start_date', 'end_date'], 'accounting_period_dates_idx');
        });

        Schema::create('accounting_idempotency_keys', function (Blueprint $table): void {
            $table->uuid('company_id');
            $table->string('actor_subject', 20);
            $table->string('operation', 64);
            $table->string('idempotency_key', 128);
            $table->char('request_hash', 64);
            $table->json('response');
            $table->timestamp('created_at', 3);
            $table->primary(['company_id', 'actor_subject', 'operation', 'idempotency_key'], 'accounting_idempotency_pk');
        });
    }

    public function down(): void
    {
        throw new LogicException('Accounting journal history must be retained; use forward recovery.');
    }
};
