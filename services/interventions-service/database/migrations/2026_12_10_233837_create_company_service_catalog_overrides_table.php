<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

return new class extends Migration
{
    /**
     * Run the migrations.
     */
    public function up(): void
    {
        Schema::create('company_service_catalog_overrides', function (Blueprint $table): void {
            $table->uuid('company_id');
            $table->string('service_id', 80);
            $table->string('code', 100);
            $table->string('category_id', 80);
            $table->json('category_ids');
            $table->string('name_fr', 255)->default('');
            $table->string('name_en', 255)->default('');
            $table->json('keywords');
            $table->boolean('active')->default(true);
            $table->boolean('custom')->default(false);
            $table->unsignedInteger('version')->default(1);
            $table->timestamps();
            $table->primary(['company_id', 'service_id'], 'service_catalog_override_pk');
            $table->foreign('company_id')->references('company_id')->on('company_subjects')->restrictOnDelete();
            $table->index(['company_id', 'active'], 'service_catalog_active_idx');
        });
    }

    /**
     * Reverse the migrations.
     */
    public function down(): void
    {
        throw new LogicException('Service catalog history must be retained; use forward recovery.');
    }
};
