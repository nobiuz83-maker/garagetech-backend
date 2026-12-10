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

    public function test_it_creates_the_local_test_administrator_company_and_owner_role_idempotently(): void
    {
        $password = 'synthetic-local-test-password';

        $this->artisan('auth:ensure-local-test-admin')
            ->expectsQuestion('Password for the LOCAL-TEST administrator (minimum 12 characters)', $password)
            ->expectsQuestion('Confirm the LOCAL-TEST administrator password', $password)
            ->assertSuccessful();

        $administrator = User::query()->where('email', 'admin@vicartech-test.example')->firstOrFail();
        $this->assertTrue(password_verify($password, $administrator->password));
        $this->assertNotNull($administrator->email_verified_at);
        $this->assertDatabaseHas('companies', ['display_name' => 'ViCarTech', 'status' => 'active']);
        $membership = DB::table('company_memberships')->where('user_id', $administrator->id)->first();
        $this->assertNotNull($membership);
        $this->assertDatabaseHas('company_membership_roles', [
            'membership_id' => $membership->id,
            'role_id' => 'owner',
            'revoked_at' => null,
        ]);

        $this->artisan('auth:ensure-local-test-admin')->assertSuccessful();
        $this->assertDatabaseCount('users', 1);
        $this->assertDatabaseCount('companies', 1);
        $this->assertDatabaseCount('company_memberships', 1);

        $this->postJson('/login', ['email' => $administrator->email, 'password' => $password])
            ->assertNoContent();
    }

    public function test_check_mode_fails_when_the_local_test_administrator_is_missing(): void
    {
        $this->artisan('auth:ensure-local-test-admin', ['--check' => true])->assertFailed();
        $this->assertDatabaseCount('users', 0);
        $this->assertDatabaseCount('companies', 0);
    }
}
