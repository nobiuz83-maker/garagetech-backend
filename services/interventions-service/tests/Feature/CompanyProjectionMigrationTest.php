<?php

namespace Tests\Feature;

use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Schema;
use Tests\TestCase;

final class CompanyProjectionMigrationTest extends TestCase
{
    public function test_projection_foreign_key_is_removed_without_deleting_company_ids_or_business_rows(): void
    {
        $previousConnection = config('database.default');
        config()->set('database.connections.projection_migration', [
            'driver' => 'sqlite',
            'database' => ':memory:',
            'prefix' => '',
            'foreign_key_constraints' => true,
        ]);
        config()->set('database.default', 'projection_migration');
        DB::purge('projection_migration');

        try {
            Schema::create('company_subjects', function ($table): void {
                $table->uuid('company_id')->primary();
                $table->string('status');
            });
            Schema::create('synthetic_business_records', function ($table): void {
                $table->id();
                $table->uuid('company_id');
                $table->foreign('company_id')->references('company_id')->on('company_subjects')->restrictOnDelete();
            });
            $companyId = (string) str()->uuid();
            DB::table('company_subjects')->insert(['company_id' => $companyId, 'status' => 'active']);
            DB::table('synthetic_business_records')->insert(['company_id' => $companyId]);

            $migration = require __DIR__.'/../../database/migrations/2026_12_07_181323_remove_local_company_projection_constraints.php';
            $migration->up();

            $this->assertSame([], Schema::getForeignKeys('synthetic_business_records'));
            $this->assertDatabaseHas('company_subjects', ['company_id' => $companyId, 'status' => 'active']);
            $this->assertDatabaseHas('synthetic_business_records', ['company_id' => $companyId]);
            $unregisteredCompanyId = (string) str()->uuid();
            DB::table('synthetic_business_records')->insert(['company_id' => $unregisteredCompanyId]);
            $this->assertDatabaseHas('synthetic_business_records', ['company_id' => $unregisteredCompanyId]);
        } finally {
            DB::purge('projection_migration');
            config()->set('database.default', $previousConnection);
        }
    }
}
