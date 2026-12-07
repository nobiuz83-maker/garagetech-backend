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
        Schema::create('company_authorization_policies', function (Blueprint $table): void {
            $table->foreignUuid('company_id')->primary()->constrained('companies')->restrictOnDelete();
            $table->unsignedBigInteger('version')->default(1);
            $table->json('data');
            $table->timestamps();
        });
    }

    /**
     * Reverse the migrations.
     */
    public function down(): void
    {
        throw new LogicException('Company authorization policy history requires a reviewed non-destructive rollback.');
    }
};
