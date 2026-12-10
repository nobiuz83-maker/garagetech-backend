<?php

namespace Tests\Feature;

use App\Auth\SecurityFailure;
use App\Models\Company;
use App\Models\CompanyMembership;
use App\Services\RemoteIdentityVerifier;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Str;
use Tests\TestCase;

final class CompanyApiTest extends TestCase
{
    use RefreshDatabase;

    private string $authenticatedUserId = '17';

    protected function setUp(): void
    {
        parent::setUp();
        $this->mock(RemoteIdentityVerifier::class)
            ->shouldReceive('verify')
            ->andReturn($this->authenticatedUserId);
    }

    public function test_company_list_is_empty_for_an_authenticated_user_without_a_company(): void
    {
        $this->getJson('/api/v1/companies')
            ->assertOk()
            ->assertExactJson(['data' => []]);
    }

    public function test_first_company_creation_atomically_assigns_the_authenticated_user_as_owner(): void
    {
        $companyIdempotencyKey = (string) Str::uuid();

        $response = $this->withHeader('Idempotency-Key', $companyIdempotencyKey)
            ->postJson('/api/v1/companies', [
                'displayName' => 'Garage du Nord',
                'data' => [
                    'schemaVersion' => 1,
                    'tax' => ['gstNumber' => '123456789RT0001'],
                ],
            ]);

        $response->assertCreated()->assertJsonPath('data.displayName', 'Garage du Nord');
        $companyId = $response->json('data.id');
        $membership = CompanyMembership::query()->where('company_id', $companyId)->firstOrFail();

        $this->assertSame($this->authenticatedUserId, (string) $membership->user_id);
        $this->assertSame('active', $membership->status);
        $this->assertDatabaseHas('company_membership_roles', [
            'membership_id' => $membership->id,
            'role_id' => 'owner',
            'revoked_at' => null,
        ]);
        $this->assertDatabaseCount('companies', 1);
    }

    public function test_repeating_company_creation_is_idempotent_and_rejects_a_different_payload(): void
    {
        $companyIdempotencyKey = (string) Str::uuid();
        $payload = ['displayName' => 'Garage du Nord'];

        $firstResponse = $this->withHeader('Idempotency-Key', $companyIdempotencyKey)
            ->postJson('/api/v1/companies', $payload);
        $retryResponse = $this->withHeader('Idempotency-Key', $companyIdempotencyKey)
            ->postJson('/api/v1/companies', $payload);
        $conflictingResponse = $this->withHeader('Idempotency-Key', $companyIdempotencyKey)
            ->postJson('/api/v1/companies', ['displayName' => 'Different payload']);

        $firstResponse->assertCreated();
        $retryResponse->assertCreated()->assertJsonPath('data.id', $firstResponse->json('data.id'));
        $conflictingResponse->assertStatus(409)->assertJsonPath('error.code', 'IDEMPOTENCY_KEY_REUSED');
        $this->assertDatabaseCount('companies', 1);
    }

    public function test_a_user_can_create_a_second_company_with_a_separate_owner_membership(): void
    {
        $firstCompanyResponse = $this->withHeader('Idempotency-Key', (string) Str::uuid())
            ->postJson('/api/v1/companies', ['displayName' => 'Garage du Nord'])
            ->assertCreated();
        $secondCompanyResponse = $this->withHeader('Idempotency-Key', (string) Str::uuid())
            ->postJson('/api/v1/companies', ['displayName' => 'Garage du Sud'])
            ->assertCreated();

        $firstCompanyId = $firstCompanyResponse->json('data.id');
        $secondCompanyId = $secondCompanyResponse->json('data.id');
        $this->assertNotSame($firstCompanyId, $secondCompanyId);
        $this->assertDatabaseCount('companies', 2);
        $this->assertDatabaseCount('company_memberships', 2);
        $this->assertDatabaseCount('company_membership_roles', 2);
        $this->getJson('/api/v1/companies')->assertJsonCount(2, 'data');
    }

    public function test_only_an_active_member_can_read_or_change_company_details(): void
    {
        $company = Company::factory()->create(['display_name' => 'Garage initial']);
        $otherUserMembership = CompanyMembership::factory()->create([
            'company_id' => $company->id,
            'user_id' => '28',
        ]);
        \DB::table('company_membership_roles')->insert([
            'id' => (string) Str::uuid(),
            'membership_id' => $otherUserMembership->id,
            'role_id' => 'owner',
            'revoked_at' => null,
        ]);

        $this->getJson('/api/v1/companies/'.$company->id)->assertForbidden();
        $this->patchJson('/api/v1/companies/'.$company->id, ['displayName' => 'Accès refusé'])->assertForbidden();
        $this->assertDatabaseHas('companies', ['id' => $company->id, 'display_name' => 'Garage initial']);
    }

    public function test_owner_can_update_archive_restore_and_list_the_company(): void
    {
        $response = $this->withHeader('Idempotency-Key', (string) Str::uuid())
            ->postJson('/api/v1/companies', ['displayName' => 'Garage initial']);
        $companyId = $response->json('data.id');

        $this->patchJson('/api/v1/companies/'.$companyId, ['displayName' => 'Garage renommé'])
            ->assertOk()->assertJsonPath('data.displayName', 'Garage renommé');
        $this->postJson('/api/v1/companies/'.$companyId.'/archive')
            ->assertOk()->assertJsonPath('data.status', 'archived');
        $this->getJson('/api/v1/companies')
            ->assertJsonCount(1, 'data')
            ->assertJsonPath('data.0.id', $companyId)
            ->assertJsonPath('data.0.status', 'archived');
        $this->postJson('/api/v1/companies/'.$companyId.'/restore')
            ->assertOk()->assertJsonPath('data.status', 'active');
        $this->getJson('/api/v1/companies')->assertJsonPath('data.0.id', $companyId);
    }

    public function test_company_owner_can_update_security_policy_with_version_control(): void
    {
        $companyResponse = $this->withHeader('Idempotency-Key', (string) Str::uuid())
            ->postJson('/api/v1/companies', ['displayName' => 'Garage politiques'])
            ->assertCreated();
        $companyId = $companyResponse->json('data.id');

        $this->getJson('/api/v1/companies/'.$companyId.'/authorization-policy')
            ->assertOk()
            ->assertExactJson(['data' => ['version' => 1, 'distinctAuthorPermissions' => []]]);

        $policyPayload = [
            'expectedVersion' => 1,
            'schemaVersion' => 1,
            'distinctAuthorPermissions' => ['billing.invoices.issue' => true],
        ];
        $updatedPolicyResponse = $this->putJson('/api/v1/companies/'.$companyId.'/authorization-policy', $policyPayload)
            ->assertOk()
            ->assertJsonPath('data.version', 2);
        $this->assertSame(['billing.invoices.issue' => true], $updatedPolicyResponse->json('data.distinctAuthorPermissions'));
        $this->assertDatabaseHas('company_security_audits', [
            'company_id' => $companyId,
            'actor_user_id' => $this->authenticatedUserId,
            'action' => 'company.authorization_policy.updated',
        ]);

        $this->putJson('/api/v1/companies/'.$companyId.'/authorization-policy', $policyPayload)
            ->assertStatus(409)
            ->assertJsonPath('error.code', 'POLICY_VERSION_CONFLICT');
        $persistedPolicyResponse = $this->getJson('/api/v1/companies/'.$companyId.'/authorization-policy')
            ->assertJsonPath('data.version', 2);
        $this->assertSame(['billing.invoices.issue' => true], $persistedPolicyResponse->json('data.distinctAuthorPermissions'));
    }

    public function test_company_security_policy_rejects_non_mutating_or_unknown_permissions(): void
    {
        $companyResponse = $this->withHeader('Idempotency-Key', (string) Str::uuid())
            ->postJson('/api/v1/companies', ['displayName' => 'Garage validation'])
            ->assertCreated();
        $companyId = $companyResponse->json('data.id');

        $this->putJson('/api/v1/companies/'.$companyId.'/authorization-policy', [
            'expectedVersion' => 1,
            'schemaVersion' => 1,
            'distinctAuthorPermissions' => ['clients.read' => true],
        ])->assertUnprocessable();
        $this->putJson('/api/v1/companies/'.$companyId.'/authorization-policy', [
            'expectedVersion' => 1,
            'schemaVersion' => 1,
            'distinctAuthorPermissions' => ['unknown.permission' => true],
        ])->assertUnprocessable();
        $this->assertDatabaseMissing('company_authorization_policies', ['company_id' => $companyId]);
    }

    public function test_company_updates_reject_undeclared_json_properties(): void
    {
        $response = $this->withHeader('Idempotency-Key', (string) Str::uuid())
            ->postJson('/api/v1/companies', ['displayName' => 'Garage initial']);
        $companyId = $response->json('data.id');

        $this->patchJson('/api/v1/companies/'.$companyId, [
            'data' => ['schemaVersion' => 1, 'tax' => ['unknown' => 'not allowed']],
        ])->assertUnprocessable();
    }

    public function test_company_writes_reject_unsupported_top_level_properties_and_empty_updates(): void
    {
        $this->withHeader('Idempotency-Key', (string) Str::uuid())
            ->postJson('/api/v1/companies', ['displayName' => 'Garage initial', 'ownerId' => '28'])
            ->assertUnprocessable();

        $companyId = $this->withHeader('Idempotency-Key', (string) Str::uuid())
            ->postJson('/api/v1/companies', ['displayName' => 'Garage initial'])
            ->json('data.id');

        $this->patchJson('/api/v1/companies/'.$companyId, [])->assertUnprocessable();
        $this->patchJson('/api/v1/companies/'.$companyId, ['status' => 'archived'])->assertUnprocessable();
    }

    public function test_company_data_can_be_cleared_explicitly_without_changing_absent_data(): void
    {
        $companyId = $this->withHeader('Idempotency-Key', (string) Str::uuid())
            ->postJson('/api/v1/companies', [
                'displayName' => 'Garage initial',
                'data' => ['schemaVersion' => 1, 'tax' => ['gstNumber' => '123456789RT0001']],
            ])
            ->json('data.id');

        $this->patchJson('/api/v1/companies/'.$companyId, ['displayName' => 'Garage renommé'])
            ->assertOk()
            ->assertJsonPath('data.data.tax.gstNumber', '123456789RT0001');

        $this->patchJson('/api/v1/companies/'.$companyId, ['data' => null])
            ->assertOk()
            ->assertJsonPath('data.data', null);
    }

    public function test_company_endpoints_fail_closed_when_auth_service_cannot_validate_identity(): void
    {
        $this->mock(RemoteIdentityVerifier::class)
            ->shouldReceive('verify')
            ->andThrow(new SecurityFailure('AUTHENTICATION_UNAVAILABLE'));

        $this->getJson('/api/v1/companies')
            ->assertServiceUnavailable()
            ->assertJsonPath('error.code', 'AUTHENTICATION_UNAVAILABLE');
    }

    public function test_legacy_company_import_is_a_dry_run_by_default_and_applies_idempotently(): void
    {
        $companyId = (string) Str::uuid();
        $membershipId = (string) Str::uuid();
        $roleId = (string) Str::uuid();
        $grantId = (string) Str::uuid();
        $legacyExport = [
            'schemaVersion' => 1,
            'companies' => [['id' => $companyId, 'display_name' => 'Garage migré', 'status' => 'active', 'authorization_version' => 3]],
            'memberships' => [['id' => $membershipId, 'company_id' => $companyId, 'user_id' => '17', 'status' => 'active']],
            'roles' => [['id' => $roleId, 'membership_id' => $membershipId, 'role_id' => 'owner', 'revoked_at' => null]],
            'grants' => [['id' => $grantId, 'membership_id' => $membershipId, 'permission' => 'identity.members.manage', 'revoked_at' => null]],
        ];
        $exportFile = tempnam(sys_get_temp_dir(), 'vicartech-import-');
        file_put_contents($exportFile, json_encode($legacyExport, JSON_THROW_ON_ERROR));

        try {
            $this->artisan('company:import-legacy', ['file' => $exportFile])->assertSuccessful();
            $this->assertDatabaseCount('companies', 0);

            $this->artisan('company:import-legacy', ['file' => $exportFile, '--apply' => true])->assertSuccessful();
            $this->artisan('company:import-legacy', ['file' => $exportFile, '--apply' => true])->assertSuccessful();

            $this->assertDatabaseCount('companies', 1);
            $this->assertDatabaseHas('companies', [
                'id' => $companyId,
                'display_name' => 'Garage migré',
                'status' => 'active',
                'authorization_version' => 3,
            ]);
            $this->assertDatabaseCount('company_memberships', 1);
            $this->assertDatabaseHas('company_memberships', ['id' => $membershipId, 'user_id' => '17']);
            $this->assertDatabaseCount('company_membership_roles', 1);
            $this->assertDatabaseHas('company_membership_roles', ['id' => $roleId, 'membership_id' => $membershipId, 'role_id' => 'owner']);
            $this->assertDatabaseCount('company_permission_grants', 1);
            $this->assertDatabaseHas('company_permission_grants', ['id' => $grantId, 'permission' => 'identity.members.manage']);
        } finally {
            unlink($exportFile);
        }
    }

    public function test_legacy_company_import_rejects_conflicting_target_records_without_changing_them(): void
    {
        $existingCompany = Company::factory()->create(['display_name' => 'Garage déjà présent']);
        $legacyExport = [
            'schemaVersion' => 1,
            'companies' => [['id' => $existingCompany->id, 'display_name' => 'Garage différent', 'status' => 'active', 'authorization_version' => 1]],
            'memberships' => [],
            'roles' => [],
            'grants' => [],
        ];
        $exportFile = tempnam(sys_get_temp_dir(), 'vicartech-import-');
        file_put_contents($exportFile, json_encode($legacyExport, JSON_THROW_ON_ERROR));

        try {
            $this->artisan('company:import-legacy', ['file' => $exportFile, '--apply' => true])->assertFailed();
            $this->assertDatabaseHas('companies', ['id' => $existingCompany->id, 'display_name' => 'Garage déjà présent']);
        } finally {
            unlink($exportFile);
        }
    }
}
