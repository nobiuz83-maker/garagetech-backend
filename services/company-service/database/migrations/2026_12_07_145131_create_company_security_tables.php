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
        Schema::create('company_security_nonces', function (Blueprint $table): void {
            $table->string('caller', 64);
            $table->char('nonce_hash', 64);
            $table->timestamp('expires_at')->index();
            $table->primary(['caller', 'nonce_hash']);
        });

        Schema::create('company_security_audits', function (Blueprint $table): void {
            $table->uuid('id')->primary();
            $table->uuid('company_id')->index();
            $table->unsignedBigInteger('actor_user_id')->nullable();
            $table->uuid('request_id')->index();
            $table->string('action', 80);
            $table->json('details');
            $table->timestamp('occurred_at');
        });
    }

    /**
     * Reverse the migrations.
     */
    public function down(): void
    {
        throw new LogicException('Security nonces and audit history require a reviewed, non-destructive rollback.');
    }
};
