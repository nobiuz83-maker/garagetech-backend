<?php

namespace Tests\Feature;

use GuzzleHttp\Promise\PromiseInterface;
use Illuminate\Http\Client\Request as OutgoingRequest;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Http;
use Illuminate\Support\Str;
use Tests\TestCase;

final class ServiceCatalogApiTest extends TestCase
{
    private string $companyId;

    private string $keyFile;

    protected function setUp(): void
    {
        parent::setUp();
        config()->set('database.default', 'sqlite');
        config()->set('database.connections.sqlite.database', ':memory:');
        config()->set('database.connections.sqlite.url', null);
        DB::purge('sqlite');
        $this->artisan('migrate', ['--force' => true])->assertSuccessful();
        $this->companyId = (string) Str::uuid();
        DB::table('company_subjects')->insert([
            'company_id' => $this->companyId,
            'status' => 'active',
            'directory_version' => 1,
        ]);
        $this->keyFile = tempnam(sys_get_temp_dir(), 'catalog-auth-');
        file_put_contents($this->keyFile, str_repeat('k', 48));
        $serviceName = (string) config('company_security.service_name');
        config()->set('company_security.enabled', true);
        config()->set('company_security.auth_url', 'https://auth-service:8443');
        foreach (['ca_certificate_file', 'client_certificate_file', 'client_key_file', 'signing_key_file'] as $setting) {
            config()->set('company_security.'.$setting, $this->keyFile);
            config()->set('remote_auth.'.$setting, $this->keyFile);
            config()->set('company_service.'.$setting, $this->keyFile);
        }
        config()->set('remote_auth.url', 'https://auth-service:8443');
        config()->set('remote_auth.service_name', $serviceName);
        config()->set('company_service.url', 'https://company-service:8443');
        config()->set('company_service.service_name', $serviceName);
        Http::preventStrayRequests();
        Http::fake(fn (OutgoingRequest $request): ?PromiseInterface => $this->companyIdentityResponse($request));
        $this->withHeaders(['X-Company-ID' => $this->companyId, 'X-Request-ID' => (string) Str::uuid()])
            ->withCredentials()
            ->withUnencryptedCookie('vicartech-auth-session', 'opaque')
            ->withHeader('X-XSRF-TOKEN', 'csrf');
    }

    protected function tearDown(): void
    {
        unlink($this->keyFile);
        parent::tearDown();
    }

    public function test_catalog_overrides_are_company_scoped_and_versioned(): void
    {
        $serviceId = (string) Str::uuid();
        $payload = $this->customServicePayload($serviceId);

        $this->withHeader('Idempotency-Key', 'catalog-custom-service-create-001')
            ->putJson('/api/v1/catalog/services/'.$serviceId, $payload)
            ->assertOk()->assertJsonPath('data.id', $serviceId)->assertJsonPath('data.version', 1);
        $this->putJson('/api/v1/catalog/services/'.$serviceId, $payload)
            ->assertOk()->assertJsonPath('data.version', 1);
        $this->assertDatabaseCount('company_service_catalog_overrides', 1);

        $updatedPayload = [...$payload, 'nameEn' => 'Synthetic battery inspection', 'version' => 1];
        $this->withHeader('Idempotency-Key', 'catalog-custom-service-update-001')
            ->putJson('/api/v1/catalog/services/'.$serviceId, $updatedPayload)
            ->assertOk()->assertJsonPath('data.nameEn', 'Synthetic battery inspection')->assertJsonPath('data.version', 2);
        $this->withHeader('Idempotency-Key', 'catalog-custom-service-stale-001')
            ->putJson('/api/v1/catalog/services/'.$serviceId, $updatedPayload)->assertStatus(409);

        $this->getJson('/api/v1/catalog/services')->assertOk()->assertJsonCount(1, 'data')
            ->assertJsonPath('data.0.id', $serviceId);
        $this->assertDatabaseHas('company_service_catalog_overrides', [
            'company_id' => $this->companyId,
            'service_id' => $serviceId,
            'version' => 2,
            'name_en' => 'Synthetic battery inspection',
        ]);

        $otherCompanyId = (string) Str::uuid();
        DB::table('company_subjects')->insert([
            'company_id' => $otherCompanyId,
            'status' => 'active',
            'directory_version' => 1,
        ]);
        DB::table('company_service_catalog_overrides')->insert([
            'company_id' => $otherCompanyId,
            'service_id' => $serviceId,
            'code' => 'CUSTOM_'.$serviceId,
            'category_id' => 'other',
            'category_ids' => '["other"]',
            'name_fr' => 'Autre entreprise',
            'name_en' => 'Other company',
            'keywords' => '[]',
            'active' => true,
            'custom' => true,
            'version' => 1,
            'created_at' => now(),
            'updated_at' => now(),
        ]);
        $this->withHeader('X-Company-ID', $otherCompanyId)
            ->getJson('/api/v1/catalog/services')->assertOk()->assertJsonCount(1, 'data')
            ->assertJsonPath('data.0.nameEn', 'Other company');
    }

    public function test_catalog_rejects_unknown_fields_and_mismatched_route_ids(): void
    {
        $serviceId = (string) Str::uuid();
        $payload = [...$this->customServicePayload($serviceId), 'companyId' => (string) Str::uuid()];
        $this->withHeader('Idempotency-Key', 'catalog-reject-unknown-field-001')
            ->putJson('/api/v1/catalog/services/'.$serviceId, $payload)->assertUnprocessable();

        $this->withHeader('Idempotency-Key', 'catalog-reject-route-mismatch-001')
            ->putJson('/api/v1/catalog/services/'.(string) Str::uuid(), $this->customServicePayload($serviceId))
            ->assertUnprocessable();
        $this->assertDatabaseCount('company_service_catalog_overrides', 0);
    }

    /**
     * @return array<string, mixed>
     */
    private function customServicePayload(string $serviceId): array
    {
        return [
            'serviceId' => $serviceId,
            'code' => 'CUSTOM_'.$serviceId,
            'categoryId' => 'other',
            'categoryIds' => ['other'],
            'nameFr' => 'Inspection synthétique',
            'nameEn' => 'Synthetic inspection',
            'keywords' => ['synthetic', 'inspection'],
            'active' => true,
            'custom' => true,
        ];
    }

    private function companyIdentityResponse(OutgoingRequest $request): ?PromiseInterface
    {
        $requestPath = parse_url($request->url(), PHP_URL_PATH) ?: '';
        if (str_ends_with($requestPath, '/api/internal/v1/identity/validate')) {
            return Http::response(['subject' => '17']);
        }
        if (str_ends_with($requestPath, '/authorization')) {
            return Http::response(['data' => [
                'companyId' => $request->header('X-Company-ID')[0] ?? null,
                'companyStatus' => 'active',
                'membershipStatus' => 'active',
                'membershipId' => '11111111-1111-4111-8111-111111111111',
                'authorizationVersion' => 1,
                'permissions' => $request->data()['requiredPermissions'] ?? [],
                'authorizationPolicy' => ['version' => 1, 'distinctAuthorPermissions' => []],
                'authorized' => true,
            ]]);
        }

        return null;
    }
}
