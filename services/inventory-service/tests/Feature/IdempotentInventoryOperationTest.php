<?php

namespace Tests\Feature;

use App\Auth\CompanyActor;
use App\Auth\SecurityFailure;
use App\Services\IdempotentInventoryOperation;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Str;
use Tests\TestCase;

final class IdempotentInventoryOperationTest extends TestCase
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

    public function test_inventory_idempotency_works_without_a_local_company_projection(): void
    {
        $actor = new CompanyActor('17', (string) Str::uuid(), (string) Str::uuid(), 1, ['inventory.write'], (string) Str::uuid());
        $executionCount = 0;
        $operation = function () use (&$executionCount): array {
            $executionCount++;

            return ['movementId' => (string) Str::uuid()];
        };
        $service = app(IdempotentInventoryOperation::class);

        $firstResult = $service->execute($actor, 'stock.adjust', 'synthetic-inventory-key-01', '{"quantity":2}', $operation);
        $retryResult = $service->execute($actor, 'stock.adjust', 'synthetic-inventory-key-01', '{"quantity":2}', $operation);

        $this->assertSame($firstResult, $retryResult);
        $this->assertSame(1, $executionCount);
        $this->assertDatabaseCount('company_subjects', 0);
        $this->assertDatabaseCount('inventory_idempotency_keys', 1);
    }

    public function test_inventory_idempotency_rejects_reusing_a_key_for_a_different_request(): void
    {
        $actor = new CompanyActor('17', (string) Str::uuid(), (string) Str::uuid(), 1, ['inventory.write'], (string) Str::uuid());
        $service = app(IdempotentInventoryOperation::class);
        $service->execute($actor, 'stock.adjust', 'synthetic-inventory-key-01', '{"quantity":2}', fn (): array => ['created' => true]);

        $this->expectException(SecurityFailure::class);
        $service->execute($actor, 'stock.adjust', 'synthetic-inventory-key-01', '{"quantity":3}', fn (): array => ['created' => true]);
    }
}
