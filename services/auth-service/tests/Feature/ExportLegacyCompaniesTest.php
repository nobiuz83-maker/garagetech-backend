<?php

namespace Tests\Feature;

use App\Models\User;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\File;
use Tests\TestCase;

final class ExportLegacyCompaniesTest extends TestCase
{
    use RefreshDatabase;

    public function test_exports_legacy_companies_and_membership_authorizations_to_a_private_new_file(): void
    {
        $owner = User::factory()->create(['email' => 'owner@example.test']);
        $companyId = (string) str()->uuid();
        $membershipId = (string) str()->uuid();
        DB::table('companies')->insert(['id' => $companyId, 'display_name' => 'Garage synthétique', 'status' => 'active', 'authorization_version' => 3]);
        DB::table('company_memberships')->insert(['id' => $membershipId, 'company_id' => $companyId, 'user_id' => $owner->id, 'status' => 'active']);
        DB::table('company_membership_roles')->insert(['membership_id' => $membershipId, 'role_id' => 'owner', 'revoked_at' => null]);
        DB::table('company_permission_grants')->insert(['membership_id' => $membershipId, 'permission' => 'identity.members.manage', 'revoked_at' => null]);
        $exportFile = tempnam(sys_get_temp_dir(), 'vicartech-export-');
        unlink($exportFile);

        try {
            $this->artisan('auth:export-legacy-companies', ['file' => $exportFile])->assertSuccessful();

            $export = json_decode((string) file_get_contents($exportFile), true, 512, JSON_THROW_ON_ERROR);
            $this->assertSame(1, $export['schemaVersion']);
            $this->assertSame($companyId, $export['companies'][0]['id']);
            $this->assertSame((string) $owner->id, $export['memberships'][0]['user_id']);
            $this->assertSame('owner', $export['roles'][0]['role_id']);
            $this->assertTrue(str()->isUuid($export['roles'][0]['id']));
            $this->assertSame('identity.members.manage', $export['grants'][0]['permission']);
            $this->assertSame(0600, fileperms($exportFile) & 0777);
            $this->assertDatabaseHas('companies', ['id' => $companyId, 'display_name' => 'Garage synthétique']);
            $this->assertDatabaseHas('company_memberships', ['id' => $membershipId, 'status' => 'active']);
        } finally {
            File::delete($exportFile);
        }
    }

    public function test_refuses_to_overwrite_a_legacy_company_export(): void
    {
        $exportFile = tempnam(sys_get_temp_dir(), 'vicartech-export-');
        file_put_contents($exportFile, 'preserved');

        try {
            $this->artisan('auth:export-legacy-companies', ['file' => $exportFile])->assertFailed();
            $this->assertSame('preserved', file_get_contents($exportFile));
        } finally {
            File::delete($exportFile);
        }
    }
}
