<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Schema;

return new class extends Migration
{
    public function up(): void
    {
        if (DB::connection()->getDriverName() === 'sqlite') {
            return;
        }

        Schema::table('clients', function (Blueprint $table): void {
            $table->dropForeign('clients_company_id_foreign');
        });

        Schema::table('legacy_client_company_assignments', function (Blueprint $table): void {
            $table->dropForeign('legacy_client_company_assignments_company_id_foreign');
        });
    }

    public function down(): void
    {
        throw new LogicException('External company identifiers must not regain local projection foreign keys.');
    }
};
