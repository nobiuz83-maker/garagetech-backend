<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

return new class extends Migration
{
    public function up(): void
    {
        Schema::create('companies', function (Blueprint $table): void {
            $table->uuid('id')->primary();
            $table->string('display_name', 200);
            $table->string('status', 16)->default('active')->index();
            $table->unsignedBigInteger('authorization_version')->default(1);
            $table->json('data')->nullable();
            $table->timestamp('archived_at')->nullable();
            $table->timestamps();
        });

        Schema::create('company_creation_requests', function (Blueprint $table): void {
            $table->id();
            $table->unsignedBigInteger('user_id');
            $table->string('idempotency_key', 100);
            $table->char('request_hash', 64);
            $table->foreignUuid('company_id')->nullable()->constrained('companies')->nullOnDelete();
            $table->timestamps();
            $table->unique(['user_id', 'idempotency_key']);
        });
    }

    public function down(): void
    {
        throw new LogicException('Company records require a reviewed, non-destructive rollback.');
    }
};
