<?php

namespace App\Http\Controllers\Api;

use App\Auth\CompanyActor;
use App\Auth\SecurityFailure;
use App\Http\Requests\ImportInventorySuppliersRequest;
use App\Http\Requests\SaveInventorySupplierRequest;
use App\Http\Resources\InventorySupplierResource;
use App\Models\InventorySupplier;
use App\Policies\CompanyResourceAccess;
use App\Services\IdempotentInventoryOperation;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use Illuminate\Http\Resources\Json\AnonymousResourceCollection;

final class InventorySupplierController
{
    public function import(ImportInventorySuppliersRequest $request, IdempotentInventoryOperation $idempotency): JsonResponse
    {
        /** @var CompanyActor $actor */
        $actor = $request->user();
        $suppliers = $request->validated('suppliers');
        $result = $idempotency->execute($actor, 'supplier.import', (string) $request->header('Idempotency-Key'), $request->getContent(), function () use ($actor, $suppliers): array {
            $created = 0;
            $skipped = 0;

            foreach ($suppliers as $input) {
                $existingSupplier = InventorySupplier::whereKey($input['id'])->lockForUpdate()->first();
                if ($existingSupplier !== null) {
                    if ($existingSupplier->company_id !== $actor->companyId) {
                        throw new SecurityFailure('RESOURCE_CONFLICT', 409);
                    }
                    $skipped++;

                    continue;
                }

                $supplier = new InventorySupplier($this->supplierAttributes($input, $actor->companyId));
                $supplier->id = $input['id'];
                $supplier->created_at = $input['createdAt'];
                $supplier->updated_at = $input['updatedAt'];
                $supplier->save();
                $created++;
            }

            return ['created' => $created, 'skipped' => $skipped];
        });

        return response()->json(['data' => $result]);
    }

    public function index(Request $request, CompanyResourceAccess $access): AnonymousResourceCollection
    {
        /** @var CompanyActor $actor */
        $actor = $request->user();

        return InventorySupplierResource::collection(
            $access->scope($actor, InventorySupplier::query())->orderBy('trade_name')->orderBy('id')->paginate(50),
        );
    }

    public function show(Request $request, string $supplier, CompanyResourceAccess $access): InventorySupplierResource
    {
        /** @var CompanyActor $actor */
        $actor = $request->user();

        return new InventorySupplierResource($access->scope($actor, InventorySupplier::query())->findOrFail($supplier));
    }

    public function store(SaveInventorySupplierRequest $request, IdempotentInventoryOperation $idempotency): JsonResponse
    {
        /** @var CompanyActor $actor */
        $actor = $request->user();
        $input = $request->validated();
        $result = $idempotency->execute($actor, 'supplier.create', (string) $request->header('Idempotency-Key'), $request->getContent(), function () use ($actor, $input, $request): array {
            $supplier = InventorySupplier::create($this->supplierAttributes($input, $actor->companyId));

            return (new InventorySupplierResource($supplier->refresh()))->resolve($request);
        });

        return response()->json(['data' => $result], 201);
    }

    public function update(SaveInventorySupplierRequest $request, string $supplier, IdempotentInventoryOperation $idempotency): JsonResponse
    {
        /** @var CompanyActor $actor */
        $actor = $request->user();
        $input = $request->validated();
        abort_unless($input['id'] === $supplier, 422, 'SUPPLIER_ID_MISMATCH');
        $result = $idempotency->execute($actor, 'supplier.update.'.$supplier, (string) $request->header('Idempotency-Key'), $request->getContent(), function () use ($actor, $input, $supplier, $request): array {
            $record = InventorySupplier::where('company_id', $actor->companyId)->whereKey($supplier)->lockForUpdate()->first();
            if ($record === null) {
                throw new SecurityFailure('RESOURCE_NOT_FOUND', 404);
            }
            if ($record->version !== $input['version']) {
                throw new SecurityFailure('VERSION_CONFLICT', 409);
            }

            $record->fill($this->supplierAttributes($input, $actor->companyId));
            $record->version++;
            $record->save();

            return (new InventorySupplierResource($record->refresh()))->resolve($request);
        });

        return response()->json(['data' => $result]);
    }

    /** @param array<string, mixed> $input
     * @return array<string, mixed>
     */
    private function supplierAttributes(array $input, string $companyId): array
    {
        return [
            'id' => $input['id'],
            'company_id' => $companyId,
            'trade_name' => trim($input['tradeName']),
            'legal_name' => $input['legalName'] ?? '',
            'account_number' => $input['accountNumber'] ?? '',
            'contact' => $input['contact'] ?? '',
            'phone' => $input['phone'] ?? '',
            'email' => $input['email'] ?? '',
            'website' => $input['website'] ?? '',
            'address' => $this->normalizeAddress($input['address'] ?? null),
            'payment_terms' => $input['paymentTerms'] ?? '',
            'currency' => $input['currency'],
            'notes' => $input['notes'] ?? '',
            'active' => $input['active'],
        ];
    }

    /** @param array<string, mixed>|null $address
     * @return array<string, mixed>|null
     */
    private function normalizeAddress(?array $address): ?array
    {
        if ($address === null) {
            return null;
        }

        foreach (['formatted', 'houseNumber', 'street', 'city', 'province', 'postalCode', 'country', 'countryCode', 'provinceCode'] as $field) {
            $address[$field] = $address[$field] ?? '';
        }

        return $address;
    }
}
