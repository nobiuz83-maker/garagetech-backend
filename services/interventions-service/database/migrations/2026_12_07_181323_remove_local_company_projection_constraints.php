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
        foreach (Schema::getTableListing() as $tableName) {
            $projectionForeignKeys = collect(Schema::getForeignKeys($tableName))
                ->filter(fn (array $foreignKey): bool => $foreignKey['foreign_table'] === 'company_subjects')
                ->map(fn (array $foreignKey): string|array => $foreignKey['name'] ?? $foreignKey['columns'])
                ->all();

            if ($projectionForeignKeys === []) {
                continue;
            }

            Schema::table($tableName, function (Blueprint $table) use ($projectionForeignKeys): void {
                foreach ($projectionForeignKeys as $foreignKey) {
                    $table->dropForeign($foreignKey);
                }
            });
        }
    }

    /**
     * Reverse the migrations.
     */
    public function down(): void
    {
        throw new LogicException('CompanyService identities cannot be recreated as local foreign-key targets.');
    }
};
