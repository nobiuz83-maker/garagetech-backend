<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

return new class extends Migration
{
    public function up(): void
    {
        Schema::create('inventory_supplier_returns', function (Blueprint $table): void {
            $table->uuid('id')->primary();
            $table->uuid('company_id');
            $table->uuid('receipt_id');
            $table->uuid('product_id');
            $table->uuid('location_id')->nullable();
            $table->string('number', 100);
            $table->unsignedBigInteger('quantity_units');
            $table->string('reason', 1000);
            $table->string('status', 16);
            $table->unsignedBigInteger('credit_cents');
            $table->timestamps(3);
            $table->unique(['company_id', 'id'], 'inventory_return_company_id_unique');
            $table->unique(['company_id', 'number'], 'inventory_return_company_number_unique');
            $table->foreign(['company_id', 'receipt_id'], 'inventory_return_receipt_fk')
                ->references(['company_id', 'id'])->on('inventory_purchase_receipts')->restrictOnDelete();
            $table->foreign(['company_id', 'product_id'], 'inventory_return_product_fk')
                ->references(['company_id', 'id'])->on('inventory_products')->restrictOnDelete();
            $table->foreign(['company_id', 'location_id'], 'inventory_return_location_fk')
                ->references(['company_id', 'id'])->on('inventory_locations')->restrictOnDelete();
        });
    }

    public function down(): void
    {
        throw new LogicException('Supplier returns and their stock history are retained; use forward recovery.');
    }
};
