<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

return new class extends Migration
{
    public function up(): void
    {
        Schema::create('accounting_tax_policies', function (Blueprint $table): void {
            $table->uuid('company_id')->primary();
            $table->boolean('gst_registered')->default(false);
            $table->date('gst_effective_date')->nullable();
            $table->boolean('qst_registered')->default(false);
            $table->date('qst_effective_date')->nullable();
            $table->string('tax_frequency', 16)->default('quarterly');
            $table->unsignedBigInteger('threshold_cents')->default(3000000);
            $table->json('threshold_excluded_invoice_ids');
            $table->unsignedInteger('version')->default(1);
            $table->timestamp('updated_at', 3);
        });

        Schema::create('accounting_financial_accounts', function (Blueprint $table): void {
            $table->uuid('company_id');
            $table->string('account_id', 80);
            $table->string('name', 255);
            $table->string('type', 16);
            $table->date('opening_date');
            $table->unsignedBigInteger('opening_cents');
            $table->boolean('active')->default(true);
            $table->primary(['company_id', 'account_id'], 'accounting_financial_accounts_pk');
            $table->foreign(['company_id', 'account_id'], 'accounting_financial_account_fk')
                ->references(['company_id', 'account_id'])->on('accounting_accounts')->restrictOnDelete();
        });

        Schema::create('accounting_bills', function (Blueprint $table): void {
            $table->uuid('company_id');
            $table->uuid('id');
            $table->string('kind', 24);
            $table->date('bill_date');
            $table->date('document_date');
            $table->date('due_date');
            $table->uuid('supplier_id')->nullable();
            $table->string('number', 120);
            $table->string('description', 500);
            $table->string('category_id', 80);
            $table->string('classification', 16);
            $table->unsignedBigInteger('net_cents');
            $table->unsignedBigInteger('gst_cents');
            $table->unsignedBigInteger('qst_cents');
            $table->unsignedBigInteger('other_tax_cents');
            $table->decimal('business_percent', 5, 2);
            $table->decimal('gst_eligible_percent', 5, 2);
            $table->decimal('qst_eligible_percent', 5, 2);
            $table->string('eligibility_reason', 500);
            $table->string('evidence_reference', 255);
            $table->uuid('purchase_id')->nullable();
            $table->uuid('receipt_id')->nullable();
            $table->text('notes');
            $table->string('status', 16)->default('draft');
            $table->boolean('posted_gst_registered')->nullable();
            $table->boolean('posted_qst_registered')->nullable();
            $table->unsignedBigInteger('posted_gst_credit_cents')->nullable();
            $table->unsignedBigInteger('posted_qst_credit_cents')->nullable();
            $table->timestamp('created_at', 3);
            $table->timestamp('updated_at', 3);
            $table->primary(['company_id', 'id'], 'accounting_bills_pk');
            $table->unique(['company_id', 'kind', 'supplier_id', 'number'], 'accounting_bill_supplier_number_unique');
            $table->index(['company_id', 'bill_date', 'status'], 'accounting_bill_date_status_idx');
            $table->foreign(['company_id', 'category_id'], 'accounting_bill_category_fk')
                ->references(['company_id', 'account_id'])->on('accounting_accounts')->restrictOnDelete();
        });

        Schema::create('accounting_bill_payments', function (Blueprint $table): void {
            $table->uuid('company_id');
            $table->uuid('id');
            $table->uuid('bill_id');
            $table->date('payment_date');
            $table->unsignedBigInteger('amount_cents');
            $table->string('account_id', 80);
            $table->string('method', 64);
            $table->string('reference', 120);
            $table->text('notes');
            $table->string('actor_subject', 20)->nullable();
            $table->timestamp('created_at', 3);
            $table->primary(['company_id', 'id'], 'accounting_bill_payments_pk');
            $table->unique(['company_id', 'reference'], 'accounting_bill_payment_reference_unique');
            $table->foreign(['company_id', 'bill_id'], 'accounting_bill_payment_bill_fk')
                ->references(['company_id', 'id'])->on('accounting_bills')->restrictOnDelete();
            $table->foreign(['company_id', 'account_id'], 'accounting_bill_payment_account_fk')
                ->references(['company_id', 'account_id'])->on('accounting_accounts')->restrictOnDelete();
            $table->index(['company_id', 'bill_id', 'payment_date'], 'accounting_bill_payment_date_idx');
        });

        Schema::create('accounting_bill_credits', function (Blueprint $table): void {
            $table->uuid('company_id');
            $table->uuid('id');
            $table->uuid('bill_id');
            $table->date('credit_date');
            $table->string('reason', 500);
            $table->timestamp('created_at', 3);
            $table->primary(['company_id', 'id'], 'accounting_bill_credits_pk');
            $table->unique(['company_id', 'bill_id'], 'accounting_bill_credit_unique');
            $table->foreign(['company_id', 'bill_id'], 'accounting_bills_credit_bill_fk')
                ->references(['company_id', 'id'])->on('accounting_bills')->restrictOnDelete();
        });
    }

    public function down(): void
    {
        throw new LogicException('Accounting bill and payment history must be retained; use forward recovery.');
    }
};
