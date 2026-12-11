<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

return new class extends Migration
{
    public function up(): void
    {
        Schema::create('company_membership_roles', function (Blueprint $table): void {
            $table->uuid('id')->primary();
            $table->foreignUuid('membership_id')->constrained('company_memberships')->restrictOnDelete();
            $table->string('role_id', 64);
            $table->timestamp('revoked_at')->nullable();
            $table->unique(['membership_id', 'role_id']);
        });
    }

    public function down(): void
    {
        throw new LogicException('Role assignment history requires a reviewed, non-destructive rollback.');
    }
};
