<?php

namespace Tests\Feature;

use App\Models\InventorySupplier;
use Illuminate\Http\Client\Request as ClientRequest;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Http;
use Illuminate\Support\Str;
use Tests\TestCase;

final class InventorySupplierApiTest extends TestCase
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
        DB::table('company_subjects')->insert(['company_id' => $this->companyId, 'status' => 'active', 'directory_version' => 1]);
        $this->keyFile = tempnam(sys_get_temp_dir(), 'inventory-supplier-auth-');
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
        Http::fake(function (ClientRequest $request) {
            $requestPath = parse_url($request->url(), PHP_URL_PATH) ?: '';
            if (str_ends_with($requestPath, '/identity/validate')) {
                return Http::response(['subject' => '17']);
            }
            if (! str_ends_with($requestPath, '/authorization')) {
                return Http::response([], 404);
            }

            return Http::response(['data' => [
                'companyId' => $request->header('X-Company-ID')[0] ?? null,
                'companyStatus' => 'active',
                'membershipStatus' => 'active',
                'membershipId' => (string) Str::uuid(),
                'authorizationVersion' => 1,
                'permissions' => $request->data()['requiredPermissions'] ?? [],
                'authorizationPolicy' => ['version' => 1, 'distinctAuthorPermissions' => []],
                'authorized' => true,
            ]]);
        });
        $this->withHeaders(['X-Company-ID' => $this->companyId, 'X-Request-ID' => (string) Str::uuid(), 'X-XSRF-TOKEN' => 'synthetic-csrf'])
            ->withCredentials();
    }

    protected function tearDown(): void
    {
        unlink($this->keyFile);
        parent::tearDown();
    }

    public function test_supplier_create_update_is_idempotent_and_company_scoped(): void
    {
        $supplierId = (string) Str::uuid();
        $payload = $this->supplierPayload($supplierId);
        $this->withUnencryptedCookie('vicartech-auth-session', 'opaque')
            ->withHeader('Idempotency-Key', 'supplier-create-0001')
            ->postJson('/api/v1/inventory/suppliers', $payload)
            ->assertCreated()
            ->assertJsonPath('data.id', $supplierId)
            ->assertJsonPath('data.tradeName', 'Garage Supply')
            ->assertJsonPath('data.version', 1);

        $this->withHeader('Idempotency-Key', 'supplier-create-0001')
            ->postJson('/api/v1/inventory/suppliers', $payload)
            ->assertCreated()
            ->assertJsonPath('data.id', $supplierId);
        $this->assertDatabaseCount('inventory_suppliers', 1);

        $updatedPayload = [...$payload, 'tradeName' => 'Garage Supply Updated', 'version' => 1];
        $this->withHeader('Idempotency-Key', 'supplier-update-0001')
            ->putJson('/api/v1/inventory/suppliers/'.$supplierId, $updatedPayload)
            ->assertOk()
            ->assertJsonPath('data.tradeName', 'Garage Supply Updated')
            ->assertJsonPath('data.version', 2);

        $this->withHeader('Idempotency-Key', 'supplier-update-0001')
            ->putJson('/api/v1/inventory/suppliers/'.$supplierId, $updatedPayload)
            ->assertOk()
            ->assertJsonPath('data.version', 2);
        $this->assertDatabaseHas('inventory_suppliers', [
            'id' => $supplierId,
            'company_id' => $this->companyId,
            'trade_name' => 'Garage Supply Updated',
            'version' => 2,
        ]);

        $this->withHeader('Idempotency-Key', 'supplier-stale-update-0001')
            ->putJson('/api/v1/inventory/suppliers/'.$supplierId, $updatedPayload)
            ->assertConflict();
    }

    public function test_supplier_access_is_isolated_and_payload_is_strict(): void
    {
        $this->getJson('/api/v1/inventory/suppliers')->assertUnauthorized();

        $otherCompanyId = (string) Str::uuid();
        DB::table('company_subjects')->insert(['company_id' => $otherCompanyId, 'status' => 'active', 'directory_version' => 1]);
        $supplier = InventorySupplier::create([...$this->supplierAttributes($this->supplierPayload((string) Str::uuid())), 'company_id' => $otherCompanyId]);

        $this->withUnencryptedCookie('vicartech-auth-session', 'opaque')
            ->getJson('/api/v1/inventory/suppliers')
            ->assertOk()
            ->assertJsonMissing(['id' => $supplier->id]);
        $this->getJson('/api/v1/inventory/suppliers/'.$supplier->id)->assertNotFound();

        $invalidPayload = [...$this->supplierPayload((string) Str::uuid()), 'unexpected' => 'value'];
        $this->withHeader('Idempotency-Key', 'supplier-invalid-'.Str::uuid())
            ->postJson('/api/v1/inventory/suppliers', $invalidPayload)
            ->assertUnprocessable();
    }

    public function test_local_supplier_import_is_idempotent_and_preserves_identifiers_and_dates(): void
    {
        $supplierId = (string) Str::uuid();
        $createdAt = '2024-05-06T07:08:09.000Z';
        $updatedAt = '2025-06-07T08:09:10.000Z';
        $payload = ['suppliers' => [[
            ...$this->supplierPayload($supplierId),
            'createdAt' => $createdAt,
            'updatedAt' => $updatedAt,
        ]]];
        $idempotencyKey = 'supplier-import-'.Str::uuid();

        $this->withUnencryptedCookie('vicartech-auth-session', 'opaque')
            ->withHeader('Idempotency-Key', $idempotencyKey)
            ->postJson('/api/v1/inventory/suppliers/import', $payload)
            ->assertOk()
            ->assertJsonPath('data.created', 1)
            ->assertJsonPath('data.skipped', 0);

        $this->withHeader('Idempotency-Key', $idempotencyKey)
            ->postJson('/api/v1/inventory/suppliers/import', $payload)
            ->assertOk()
            ->assertJsonPath('data.created', 1);

        $this->assertDatabaseHas('inventory_suppliers', [
            'id' => $supplierId,
            'company_id' => $this->companyId,
            'created_at' => '2024-05-06 07:08:09',
            'updated_at' => '2025-06-07 08:09:10',
        ]);
        $this->assertDatabaseCount('inventory_suppliers', 1);

        $this->withHeader('Idempotency-Key', 'supplier-import-repeat-'.Str::uuid())
            ->postJson('/api/v1/inventory/suppliers/import', $payload)
            ->assertOk()
            ->assertJsonPath('data.created', 0)
            ->assertJsonPath('data.skipped', 1);
    }

    public function test_local_supplier_import_rolls_back_when_an_identifier_belongs_to_another_company(): void
    {
        $otherCompanyId = (string) Str::uuid();
        DB::table('company_subjects')->insert(['company_id' => $otherCompanyId, 'status' => 'active', 'directory_version' => 1]);
        $conflictingSupplierId = (string) Str::uuid();
        InventorySupplier::create([
            ...$this->supplierAttributes($this->supplierPayload($conflictingSupplierId)),
            'company_id' => $otherCompanyId,
        ]);

        $validSupplierId = (string) Str::uuid();
        $payload = ['suppliers' => [
            [...$this->supplierPayload($validSupplierId), 'createdAt' => now()->toISOString(), 'updatedAt' => now()->toISOString()],
            [...$this->supplierPayload($conflictingSupplierId), 'createdAt' => now()->toISOString(), 'updatedAt' => now()->toISOString()],
        ]];

        $this->withUnencryptedCookie('vicartech-auth-session', 'opaque')
            ->withHeader('Idempotency-Key', 'supplier-import-conflict-'.Str::uuid())
            ->postJson('/api/v1/inventory/suppliers/import', $payload)
            ->assertConflict();

        $this->assertDatabaseMissing('inventory_suppliers', ['id' => $validSupplierId]);
        $this->assertDatabaseCount('inventory_suppliers', 1);
    }

    /** @return array<string, mixed> */
    private function supplierPayload(string $supplierId): array
    {
        return [
            'id' => $supplierId,
            'tradeName' => 'Garage Supply',
            'legalName' => '',
            'accountNumber' => '',
            'contact' => '',
            'phone' => '',
            'email' => '',
            'website' => '',
            'paymentTerms' => '',
            'currency' => 'CAD',
            'notes' => '',
            'active' => true,
        ];
    }

    /** @param array<string, mixed> $payload
     * @return array<string, mixed>
     */
    private function supplierAttributes(array $payload): array
    {
        return [
            'id' => $payload['id'],
            'company_id' => $this->companyId,
            'trade_name' => $payload['tradeName'],
            'legal_name' => $payload['legalName'],
            'account_number' => $payload['accountNumber'],
            'contact' => $payload['contact'],
            'phone' => $payload['phone'],
            'email' => $payload['email'],
            'website' => $payload['website'],
            'payment_terms' => $payload['paymentTerms'],
            'currency' => $payload['currency'],
            'notes' => $payload['notes'],
            'active' => $payload['active'],
        ];
    }
}
