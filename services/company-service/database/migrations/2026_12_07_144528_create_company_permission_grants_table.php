<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

return new class extends Migration
{
    public function up(): void
    {
        Schema::create('company_permission_grants', function (Blueprint $table): void {
            $table->uuid('id')->primary();
            $table->foreignUuid('membership_id')->constrained('company_memberships')->restrictOnDelete();
            $table->string('permission', 100);
            $table->timestamp('revoked_at')->nullable();
            $table->unique(['membership_id', 'permission']);
        });
    }

    public function down(): void
    {
        throw new LogicException('Permission grant history requires a reviewed, non-destructive rollback.');
    }
};
