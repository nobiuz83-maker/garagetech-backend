<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

return new class extends Migration
{
    public function up(): void
    {
        Schema::create('inventory_suppliers', function (Blueprint $table): void {
            $table->uuid('id')->primary();
            $table->foreignUuid('company_id')->constrained('company_subjects', 'company_id')->restrictOnDelete();
            $table->string('trade_name', 255);
            $table->string('legal_name', 255)->default('');
            $table->string('account_number', 255)->default('');
            $table->string('contact', 255)->default('');
            $table->string('phone', 255)->default('');
            $table->string('email', 255)->default('');
            $table->string('website', 2048)->default('');
            $table->json('address')->nullable();
            $table->text('payment_terms');
            $table->char('currency', 3);
            $table->text('notes');
            $table->boolean('active')->default(true);
            $table->unsignedInteger('version')->default(1);
            $table->timestamps(3);
            $table->unique(['company_id', 'id'], 'inventory_supplier_company_id_unique');
            $table->index(['company_id', 'active', 'trade_name'], 'inventory_supplier_company_active_name_idx');
        });
    }

    public function down(): void
    {
        throw new LogicException('Supplier records are retained for purchase history; use forward recovery.');
    }
};
