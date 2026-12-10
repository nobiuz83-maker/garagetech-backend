<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Schema;

return new class extends Migration
{
    public function up(): void
    {
        Schema::create('inventory_locations', function (Blueprint $table): void {
            $table->uuid('id')->primary();
            $table->uuid('company_id');
            $table->string('name', 255);
            $table->boolean('active')->default(true);
            $table->timestamps(3);
            $table->unique(['company_id', 'id'], 'inventory_location_company_id_unique');
            $table->unique(['company_id', 'name'], 'inventory_location_company_name_unique');
        });

        Schema::create('inventory_purchase_sequences', function (Blueprint $table): void {
            $table->uuid('company_id');
            $table->unsignedSmallInteger('year');
            $table->unsignedInteger('next_number')->default(1);
            $table->primary(['company_id', 'year'], 'inventory_purchase_sequence_pk');
        });

        Schema::create('inventory_purchase_orders', function (Blueprint $table): void {
            $table->uuid('id')->primary();
            $table->uuid('company_id');
            $table->uuid('supplier_id');
            $table->string('number', 32);
            $table->date('date');
            $table->date('expected_date')->nullable();
            $table->string('status', 24);
            $table->unsignedBigInteger('shipping_cents')->default(0);
            $table->unsignedBigInteger('taxes_cents')->default(0);
            $table->text('notes');
            $table->string('acquisition_allocation', 16);
            $table->unsignedInteger('version')->default(1);
            $table->timestamps(3);
            $table->unique(['company_id', 'id'], 'inventory_purchase_company_id_unique');
            $table->unique(['company_id', 'number'], 'inventory_purchase_company_number_unique');
            $table->foreign(['company_id', 'supplier_id'], 'inventory_purchase_supplier_fk')
                ->references(['company_id', 'id'])->on('inventory_suppliers')->restrictOnDelete();
        });

        Schema::create('inventory_purchase_order_lines', function (Blueprint $table): void {
            $table->uuid('id')->primary();
            $table->uuid('company_id');
            $table->uuid('purchase_order_id');
            $table->uuid('product_id');
            $table->unsignedBigInteger('quantity_units');
            $table->unsignedBigInteger('received_units')->default(0);
            $table->unsignedBigInteger('unit_price_cents');
            $table->unsignedBigInteger('discount_cents')->default(0);
            $table->unique(['company_id', 'id'], 'inventory_purchase_line_company_id_unique');
            $table->foreign(['company_id', 'purchase_order_id'], 'inventory_purchase_line_order_fk')
                ->references(['company_id', 'id'])->on('inventory_purchase_orders')->cascadeOnDelete();
            $table->foreign(['company_id', 'product_id'], 'inventory_purchase_line_product_fk')
                ->references(['company_id', 'id'])->on('inventory_products')->restrictOnDelete();
        });

        Schema::create('inventory_purchase_receipts', function (Blueprint $table): void {
            $table->uuid('id')->primary();
            $table->uuid('company_id');
            $table->uuid('purchase_order_id');
            $table->uuid('location_id');
            $table->string('reference', 255);
            $table->date('date');
            $table->timestamps(3);
            $table->unique(['company_id', 'id'], 'inventory_purchase_receipt_company_id_unique');
            $table->unique(['company_id', 'reference'], 'inventory_receipt_company_reference_unique');
            $table->foreign(['company_id', 'purchase_order_id'], 'inventory_receipt_order_fk')
                ->references(['company_id', 'id'])->on('inventory_purchase_orders')->restrictOnDelete();
            $table->foreign(['company_id', 'location_id'], 'inventory_receipt_location_fk')
                ->references(['company_id', 'id'])->on('inventory_locations')->restrictOnDelete();
        });

        Schema::create('inventory_purchase_receipt_lines', function (Blueprint $table): void {
            $table->uuid('id')->primary();
            $table->uuid('company_id');
            $table->uuid('receipt_id');
            $table->uuid('purchase_order_line_id');
            $table->unsignedBigInteger('quantity_units');
            $table->unsignedBigInteger('unit_cost_cents');
            $table->unsignedBigInteger('allocated_shipping_cents');
            $table->unique(['company_id', 'receipt_id', 'purchase_order_line_id'], 'inventory_receipt_line_order_unique');
            $table->foreign(['company_id', 'receipt_id'], 'inventory_receipt_line_receipt_fk')
                ->references(['company_id', 'id'])->on('inventory_purchase_receipts')->cascadeOnDelete();
            $table->foreign(['company_id', 'purchase_order_line_id'], 'inventory_receipt_line_order_line_fk')
                ->references(['company_id', 'id'])->on('inventory_purchase_order_lines')->restrictOnDelete();
        });

        Schema::table('inventory_movements', function (Blueprint $table): void {
            $table->uuid('location_id')->nullable();
            $table->string('source_type', 32)->nullable();
            $table->uuid('source_id')->nullable();
            $table->unsignedBigInteger('value_delta_cents')->default(0);
            $table->index(['company_id', 'source_type', 'source_id'], 'inventory_movement_source_idx');
        });

        if (in_array(DB::connection()->getDriverName(), ['mariadb', 'mysql'], true)) {
            Schema::table('inventory_movements', function (Blueprint $table): void {
                $table->foreign(['company_id', 'location_id'], 'inventory_movement_location_fk')
                    ->references(['company_id', 'id'])->on('inventory_locations')->restrictOnDelete();
            });
        }
    }

    public function down(): void
    {
        throw new LogicException('Purchase orders and stock receipts are historical accounting records; use forward recovery.');
    }
};
