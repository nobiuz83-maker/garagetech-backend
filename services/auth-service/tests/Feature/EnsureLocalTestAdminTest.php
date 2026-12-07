<?php

namespace Tests\Feature;

use App\Models\User;
use Illuminate\Support\Facades\DB;
use Tests\TestCase;

final class EnsureLocalTestAdminTest extends TestCase
{
    protected function setUp(): void
    {
        parent::setUp();
        config()->set('database.default', 'sqlite');
        config()->set('database.connections.sqlite.database', ':memory:');
        config()->set('database.connections.sqlite.url', null);
        DB::purge('sqlite');
        $this->artisan('migrate', ['--force' => true])->assertSuccessful();
    }

    public function test_it_creates_only_the_local_test_administrator_idempotently(): void
    {
        $password = 'synthetic-local-test-password';

        $this->artisan('auth:ensure-local-test-admin')
            ->expectsQuestion('Password for the LOCAL-TEST administrator (minimum 12 characters)', $password)
            ->expectsQuestion('Confirm the LOCAL-TEST administrator password', $password)
            ->assertSuccessful();

        $administrator = User::query()->where('email', 'admin@vicartech-test.example')->firstOrFail();
        $this->assertTrue(password_verify($password, $administrator->password));
        $this->assertNotNull($administrator->email_verified_at);
        $this->assertDatabaseCount('users', 1);
        $this->assertDatabaseCount('companies', 0);
        $this->assertDatabaseCount('company_memberships', 0);

        $this->artisan('auth:ensure-local-test-admin')->assertSuccessful();
        $this->artisan('auth:ensure-local-test-admin', ['--check' => true])->assertSuccessful();
        $this->assertDatabaseCount('users', 1);
        $this->assertDatabaseCount('companies', 0);
        $this->assertDatabaseCount('company_memberships', 0);

        $this->postJson('/login', ['email' => $administrator->email, 'password' => $password])
            ->assertNoContent();
    }

    public function test_check_mode_does_not_create_an_administrator_or_company(): void
    {
        $this->artisan('auth:ensure-local-test-admin', ['--check' => true])->assertFailed();
        $this->assertDatabaseCount('users', 0);
        $this->assertDatabaseCount('companies', 0);
    }
}
