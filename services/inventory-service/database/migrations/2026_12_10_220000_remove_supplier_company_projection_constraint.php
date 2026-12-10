<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Schema;

return new class extends Migration
{
    public function up(): void
    {
        if (! Schema::hasTable('inventory_suppliers') || ! in_array(DB::connection()->getDriverName(), ['mariadb', 'mysql'], true)) {
            return;
        }

        $companyProjectionForeignKeys = collect(Schema::getForeignKeys('inventory_suppliers'))
            ->filter(fn (array $foreignKey): bool => $foreignKey['foreign_table'] === 'company_subjects')
            ->pluck('name')
            ->all();

        if ($companyProjectionForeignKeys === []) {
            return;
        }

        Schema::table('inventory_suppliers', function (Blueprint $table) use ($companyProjectionForeignKeys): void {
            foreach ($companyProjectionForeignKeys as $foreignKeyName) {
                $table->dropForeign($foreignKeyName);
            }
        });
    }

    public function down(): void
    {
        throw new LogicException('CompanyService identities cannot be recreated as local foreign-key targets.');
    }
};
