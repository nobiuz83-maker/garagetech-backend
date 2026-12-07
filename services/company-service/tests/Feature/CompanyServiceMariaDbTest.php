<?php

namespace Tests\Feature;

use Illuminate\Database\QueryException;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Str;
use Tests\TestCase;

class CompanyServiceMariaDbTest extends TestCase
{
    public function test_mariadb_enforces_company_json_and_membership_constraints(): void
    {
        if (getenv('LOT1_MARIADB_ENABLED') !== 'true') {
            $this->markTestSkipped('Requires the disposable, schema-scoped CI MariaDB service.');
        }

        $companyDatabaseName = 'lot1_company';
        $this->assertSame($companyDatabaseName, getenv('LOT1_MARIADB_USER'));
        config()->set('database.connections.lot1_validation', [
            'driver' => 'mariadb',
            'url' => null,
            'host' => getenv('LOT1_MARIADB_HOST') ?: null,
            'port' => getenv('LOT1_MARIADB_PORT') ?: null,
            'unix_socket' => getenv('LOT1_MARIADB_HOST') ? null : (getenv('LOT1_MARIADB_SOCKET') ?: '/run/lot1-mariadb/mysqld.sock'),
            'database' => $companyDatabaseName,
            'username' => getenv('LOT1_MARIADB_USER'),
            'password' => getenv('LOT1_MARIADB_PASSWORD'),
            'charset' => 'utf8mb4',
            'collation' => 'utf8mb4_unicode_ci',
            'prefix' => '',
            'strict' => true,
        ]);
        config()->set('database.default', 'lot1_validation');
        DB::purge('lot1_validation');

        $databaseVersion = (string) DB::selectOne('SELECT VERSION() AS version')->version;
        $this->assertStringStartsWith('10.11.', $databaseVersion);

        DB::beginTransaction();
        try {
            $companyId = (string) Str::uuid();
            $membershipId = (string) Str::uuid();
            $companyData = ['schemaVersion' => 1, 'address' => ['city' => 'Montréal']];

            DB::table('companies')->insert([
                'id' => $companyId,
                'display_name' => 'Synthetic MariaDB company',
                'status' => 'active',
                'authorization_version' => 1,
                'data' => json_encode($companyData, JSON_THROW_ON_ERROR),
                'created_at' => now(),
                'updated_at' => now(),
            ]);
            DB::table('company_memberships')->insert([
                'id' => $membershipId,
                'company_id' => $companyId,
                'user_id' => 900001,
                'status' => 'active',
                'created_at' => now(),
                'updated_at' => now(),
            ]);
            DB::table('company_membership_roles')->insert([
                'id' => (string) Str::uuid(),
                'membership_id' => $membershipId,
                'role_id' => 'owner',
                'revoked_at' => null,
            ]);

            $storedCompanyData = json_decode(
                (string) DB::table('companies')->where('id', $companyId)->value('data'),
                true,
                flags: JSON_THROW_ON_ERROR,
            );
            $this->assertSame($companyData, $storedCompanyData);

            $this->expectConstraintFailure(fn () => DB::table('company_memberships')->insert([
                'id' => (string) Str::uuid(),
                'company_id' => $companyId,
                'user_id' => 900001,
                'status' => 'active',
                'created_at' => now(),
                'updated_at' => now(),
            ]));
            $this->expectConstraintFailure(fn () => DB::table('companies')->insert([
                'id' => (string) Str::uuid(),
                'display_name' => 'Invalid JSON must be rejected',
                'status' => 'active',
                'authorization_version' => 1,
                'data' => '{invalid-json}',
                'created_at' => now(),
                'updated_at' => now(),
            ]));
        } finally {
            DB::rollBack();
        }
    }

    private function expectConstraintFailure(callable $operation): void
    {
        try {
            $operation();
            $this->fail('MariaDB must enforce the company schema constraint.');
        } catch (QueryException $queryException) {
            $this->assertContains($queryException->errorInfo[1], [1062, 1452, 4025]);
        }
    }
}
