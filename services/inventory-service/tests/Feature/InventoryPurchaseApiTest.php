<?php

namespace Tests\Feature;

use App\Models\InventoryProduct;
use App\Models\InventorySupplier;
use Illuminate\Http\Client\Request as ClientRequest;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Http;
use Illuminate\Support\Str;
use Tests\TestCase;

final class InventoryPurchaseApiTest extends TestCase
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
        $this->keyFile = tempnam(sys_get_temp_dir(), 'inventory-purchase-auth-');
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
        $this->withHeaders([
            'X-Company-ID' => $this->companyId,
            'X-Request-ID' => (string) Str::uuid(),
            'X-XSRF-TOKEN' => 'synthetic-csrf',
        ])->withCredentials();
    }

    protected function tearDown(): void
    {
        unlink($this->keyFile);
        parent::tearDown();
    }

    public function test_purchase_receipt_updates_stock_once_and_preserves_receipt_history(): void
    {
        [$supplier, $product] = $this->createSupplierAndProduct();
        $locationId = $this->createLocation();
        $purchaseId = (string) Str::uuid();
        $lineId = (string) Str::uuid();
        $purchase = [
            'id' => $purchaseId,
            'supplierId' => $supplier->id,
            'date' => '2026-12-10',
            'expectedDate' => null,
            'lines' => [[
                'id' => $lineId,
                'productId' => $product->id,
                'quantityUnits' => 2000,
                'unitPriceCents' => 400,
                'discountCents' => 0,
            ]],
            'shippingCents' => 100,
            'taxesCents' => 80,
            'notes' => 'Synthetic test purchase',
            'status' => 'ordered',
            'acquisitionAllocation' => 'value',
        ];

        $this->withUnencryptedCookie('vicartech-auth-session', 'opaque')
            ->withHeader('Idempotency-Key', 'purchase-create-'.Str::uuid())
            ->postJson('/api/v1/inventory/purchases', $purchase)
            ->assertCreated()
            ->assertJsonPath('data.id', $purchaseId)
            ->assertJsonPath('data.number', 'PO-2026-000001')
            ->assertJsonPath('data.status', 'ordered');

        $receiptId = (string) Str::uuid();
        $receipt = [
            'id' => $receiptId,
            'purchaseId' => $purchaseId,
            'reference' => 'SYNTHETIC-RECEIPT-001',
            'date' => '2026-12-10',
            'locationId' => $locationId,
            'lines' => [['lineId' => $lineId, 'quantityUnits' => 1000, 'unitCostCents' => 450]],
        ];
        $receiptKey = 'purchase-receive-'.Str::uuid();

        $this->withHeader('Idempotency-Key', $receiptKey)
            ->postJson('/api/v1/inventory/purchases/'.$purchaseId.'/receipts', $receipt)
            ->assertCreated()
            ->assertJsonPath('data.id', $receiptId)
            ->assertJsonPath('data.lines.0.allocatedShippingCents', 50);
        $this->withHeader('Idempotency-Key', $receiptKey)
            ->postJson('/api/v1/inventory/purchases/'.$purchaseId.'/receipts', $receipt)
            ->assertCreated()
            ->assertJsonPath('data.id', $receiptId);

        $this->assertDatabaseHas('inventory_products', ['id' => $product->id, 'available_units' => 1000, 'purchase_price_cents' => 450]);
        $this->assertDatabaseHas('inventory_movements', [
            'company_id' => $this->companyId,
            'product_id' => $product->id,
            'source_type' => 'purchase_receipt',
            'source_id' => $receiptId,
            'quantity_delta_units' => 1000,
            'value_delta_cents' => 500,
        ]);
        $this->assertDatabaseCount('inventory_movements', 1);
        $this->assertDatabaseCount('inventory_purchase_receipt_lines', 1);
    }

    public function test_purchase_receipt_rejects_over_receipt_without_partial_stock_writes(): void
    {
        [$supplier, $product] = $this->createSupplierAndProduct();
        $locationId = $this->createLocation();
        $purchaseId = (string) Str::uuid();
        $lineId = (string) Str::uuid();
        $this->withUnencryptedCookie('vicartech-auth-session', 'opaque')
            ->withHeader('Idempotency-Key', 'purchase-create-'.Str::uuid())
            ->postJson('/api/v1/inventory/purchases', [
                'id' => $purchaseId,
                'supplierId' => $supplier->id,
                'date' => '2026-12-10',
                'expectedDate' => null,
                'lines' => [['id' => $lineId, 'productId' => $product->id, 'quantityUnits' => 1000, 'unitPriceCents' => 400, 'discountCents' => 0]],
                'shippingCents' => 0,
                'taxesCents' => 0,
                'notes' => '',
                'status' => 'ordered',
                'acquisitionAllocation' => 'quantity',
            ])->assertCreated();

        $this->withHeader('Idempotency-Key', 'purchase-receive-'.Str::uuid())
            ->postJson('/api/v1/inventory/purchases/'.$purchaseId.'/receipts', [
                'id' => (string) Str::uuid(),
                'purchaseId' => $purchaseId,
                'reference' => 'SYNTHETIC-OVER-RECEIPT',
                'date' => '2026-12-10',
                'locationId' => $locationId,
                'lines' => [['lineId' => $lineId, 'quantityUnits' => 1001, 'unitCostCents' => 450]],
            ])->assertUnprocessable();

        $this->assertDatabaseHas('inventory_products', ['id' => $product->id, 'available_units' => 0]);
        $this->assertDatabaseCount('inventory_movements', 0);
        $this->assertDatabaseCount('inventory_purchase_receipts', 0);
    }

    /** @return array{InventorySupplier, InventoryProduct} */
    private function createSupplierAndProduct(): array
    {
        $supplier = InventorySupplier::create([
            'company_id' => $this->companyId,
            'trade_name' => 'Synthetic Parts Supplier',
            'legal_name' => '',
            'account_number' => '',
            'contact' => '',
            'phone' => '',
            'email' => '',
            'website' => '',
            'payment_terms' => '',
            'currency' => 'CAD',
            'notes' => '',
            'active' => true,
        ]);
        $product = InventoryProduct::create([
            'company_id' => $this->companyId,
            'sku' => 'SYNTHETIC-FILTER',
            'name_fr' => 'Filtre synthétique',
            'name_en' => 'Synthetic filter',
            'purchase_price_cents' => 400,
            'sale_price_cents' => 800,
        ]);

        return [$supplier, $product];
    }

    private function createLocation(): string
    {
        $locationId = (string) Str::uuid();
        $this->withUnencryptedCookie('vicartech-auth-session', 'opaque')
            ->withHeader('Idempotency-Key', 'location-create-'.Str::uuid())
            ->postJson('/api/v1/inventory/locations', ['id' => $locationId, 'name' => 'Synthetic warehouse', 'active' => true])
            ->assertCreated();

        return $locationId;
    }
}
