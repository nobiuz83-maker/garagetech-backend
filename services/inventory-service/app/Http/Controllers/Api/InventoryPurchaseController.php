<?php

namespace App\Http\Controllers\Api;

use App\Auth\CompanyActor;
use App\Auth\SecurityFailure;
use App\Http\Requests\RecordInventoryPurchaseReceiptRequest;
use App\Http\Requests\SaveInventoryLocationRequest;
use App\Http\Requests\SaveInventoryPurchaseOrderRequest;
use App\Http\Requests\SaveInventorySupplierReturnRequest;
use App\Models\InventoryLocation;
use App\Models\InventoryMovement;
use App\Models\InventoryProduct;
use App\Models\InventoryPurchaseOrder;
use App\Models\InventoryPurchaseOrderLine;
use App\Models\InventoryPurchaseReceipt;
use App\Models\InventoryPurchaseReceiptLine;
use App\Models\InventorySupplier;
use App\Policies\CompanyResourceAccess;
use App\Services\IdempotentInventoryOperation;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Str;
use Illuminate\Validation\ValidationException;

final class InventoryPurchaseController
{
    public function index(Request $request, CompanyResourceAccess $access): JsonResponse
    {
        /** @var CompanyActor $actor */
        $actor = $request->user();
        $purchases = $access->scope($actor, InventoryPurchaseOrder::query())
            ->with(['lines', 'receipts.lines'])
            ->orderByDesc('date')->orderBy('number')->paginate(50);

        return response()->json([
            'data' => $purchases->getCollection()->map(fn (InventoryPurchaseOrder $order): array => $this->purchaseData($order))->all(),
            'meta' => [
                'current_page' => $purchases->currentPage(),
                'last_page' => $purchases->lastPage(),
                'total' => $purchases->total(),
            ],
        ]);
    }

    public function locations(Request $request, CompanyResourceAccess $access): JsonResponse
    {
        /** @var CompanyActor $actor */
        $actor = $request->user();
        $locations = $access->scope($actor, InventoryLocation::query())->orderBy('name')->orderBy('id')->get();

        return response()->json(['data' => $locations->map(fn (InventoryLocation $location): array => [
            'id' => $location->id,
            'name' => $location->name,
            'active' => $location->active,
        ])->all()]);
    }

    public function returns(Request $request): JsonResponse
    {
        /** @var CompanyActor $actor */
        $actor = $request->user();
        $returns = DB::table('inventory_supplier_returns')->where('company_id', $actor->companyId)
            ->orderByDesc('created_at')->orderBy('id')->get();

        return response()->json(['data' => $returns->map(fn (object $record): array => $this->returnData($record))->all()]);
    }

    public function cancel(Request $request, string $purchase, IdempotentInventoryOperation $idempotency): JsonResponse
    {
        /** @var CompanyActor $actor */
        $actor = $request->user();
        $idempotencyKey = (string) $request->header('Idempotency-Key', '');
        if (! preg_match('/^[A-Za-z0-9._:-]{16,128}$/D', $idempotencyKey)) {
            throw ValidationException::withMessages(['idempotencyKey' => 'IDEMPOTENCY_KEY_REQUIRED']);
        }
        $result = $idempotency->execute($actor, 'purchase.cancel.'.$purchase, $idempotencyKey, $request->getContent(), function () use ($actor, $purchase): array {
            $order = InventoryPurchaseOrder::where('company_id', $actor->companyId)->whereKey($purchase)->lockForUpdate()->first();
            if ($order === null) {
                throw new SecurityFailure('RESOURCE_NOT_FOUND', 404);
            }
            if (! in_array($order->status, ['draft', 'ordered', 'partiallyReceived'], true)) {
                throw new SecurityFailure('PURCHASE_LOCKED', 409);
            }
            $order->status = 'cancelled';
            $order->version++;
            $order->save();

            return ['id' => $order->id, 'status' => $order->status, 'version' => $order->version];
        });

        return response()->json(['data' => $result]);
    }

    public function saveReturn(SaveInventorySupplierReturnRequest $request, IdempotentInventoryOperation $idempotency): JsonResponse
    {
        /** @var CompanyActor $actor */
        $actor = $request->user();
        $input = $request->validated();
        $result = $idempotency->execute($actor, 'purchase.return.'.$input['id'], (string) $request->header('Idempotency-Key'), $request->getContent(), function () use ($actor, $input): array {
            $existing = DB::table('inventory_supplier_returns')->where('company_id', $actor->companyId)->where('id', $input['id'])->lockForUpdate()->first();
            if ($existing !== null && ($existing->status === 'credited'
                || ($existing->status !== 'draft' && ! ($existing->status === 'sent' && $input['status'] === 'credited')))) {
                throw new SecurityFailure('PURCHASE_RETURN_LOCKED', 409);
            }
            if ($existing !== null && $existing->status === 'sent'
                && ($existing->receipt_id !== $input['receiptId'] || $existing->product_id !== $input['productId']
                    || (int) $existing->quantity_units !== $input['quantityUnits'] || $existing->location_id !== $input['locationId']
                    || $existing->number !== trim($input['number']))) {
                throw new SecurityFailure('PURCHASE_RETURN_LOCKED', 409);
            }
            if (DB::table('inventory_supplier_returns')->where('company_id', $actor->companyId)->where('number', trim($input['number']))->where('id', '<>', $input['id'])->exists()) {
                throw ValidationException::withMessages(['number' => 'PURCHASE_RETURN_NUMBER_DUPLICATE']);
            }

            $receipt = InventoryPurchaseReceipt::where('company_id', $actor->companyId)->whereKey($input['receiptId'])->with(['lines'])->first();
            if ($receipt === null) {
                throw new SecurityFailure('RESOURCE_NOT_FOUND', 404);
            }
            $order = InventoryPurchaseOrder::where('company_id', $actor->companyId)->whereKey($receipt->purchase_order_id)->with('lines')->firstOrFail();
            $receivedUnits = 0;
            $receivedValueCents = 0;
            foreach ($receipt->lines as $receiptLine) {
                if ($order->lines->firstWhere('id', $receiptLine->purchase_order_line_id)?->product_id === $input['productId']) {
                    $receivedUnits += $receiptLine->quantity_units;
                    $receivedValueCents += (int) bcdiv(bcmul((string) $receiptLine->quantity_units, (string) $receiptLine->unit_cost_cents, 0), '1000', 0)
                        + $receiptLine->allocated_shipping_cents;
                }
            }
            if ($receivedUnits < 1) {
                throw ValidationException::withMessages(['productId' => 'PURCHASE_RETURN_PRODUCT_NOT_RECEIVED']);
            }
            $previouslyReturned = (int) DB::table('inventory_supplier_returns')
                ->where('company_id', $actor->companyId)->where('receipt_id', $receipt->id)->where('product_id', $input['productId'])
                ->where('status', '<>', 'draft')->when($existing !== null, fn ($query) => $query->where('id', '<>', $input['id']))
                ->sum('quantity_units');
            if ($previouslyReturned + $input['quantityUnits'] > $receivedUnits) {
                throw ValidationException::withMessages(['quantityUnits' => 'PURCHASE_RETURN_EXCEEDS_RECEIVED']);
            }

            $locationId = $input['locationId'];
            if ($input['status'] !== 'draft') {
                $location = InventoryLocation::where('company_id', $actor->companyId)->whereKey($locationId)->where('active', true)->first();
                if ($location === null) {
                    throw ValidationException::withMessages(['locationId' => 'PURCHASE_LOCATION_INVALID']);
                }
            } else {
                $locationId = null;
            }

            if ($input['status'] !== 'draft' && ($existing === null || $existing->status === 'draft')) {
                $product = InventoryProduct::where('company_id', $actor->companyId)->whereKey($input['productId'])->lockForUpdate()->first();
                if ($product === null || $product->available_units < $input['quantityUnits']) {
                    throw ValidationException::withMessages(['quantityUnits' => 'PURCHASE_RETURN_STOCK_INSUFFICIENT']);
                }
                $product->available_units -= $input['quantityUnits'];
                $product->version++;
                $product->save();
                $valueBeforeReturn = (int) bcdiv(bcmul((string) $receivedValueCents, (string) $previouslyReturned, 0), (string) $receivedUnits, 0);
                $valueAfterReturn = (int) bcdiv(bcmul((string) $receivedValueCents, (string) ($previouslyReturned + $input['quantityUnits']), 0), (string) $receivedUnits, 0);
                $valueCents = $valueAfterReturn - $valueBeforeReturn;
                InventoryMovement::create([
                    'id' => (string) Str::uuid(),
                    'company_id' => $actor->companyId,
                    'product_id' => $product->id,
                    'location_id' => $locationId,
                    'source_type' => 'supplier_return',
                    'source_id' => $input['id'],
                    'type' => 'supplier_return',
                    'quantity_delta_units' => -$input['quantityUnits'],
                    'value_delta_cents' => -$valueCents,
                    'reason' => trim($input['reason']) ?: trim($input['number']),
                    'actor_subject' => $actor->subject,
                    'occurred_at' => now(),
                ]);
            }

            $record = [
                'id' => $input['id'],
                'company_id' => $actor->companyId,
                'receipt_id' => $receipt->id,
                'product_id' => $input['productId'],
                'location_id' => $locationId,
                'number' => trim($input['number']),
                'quantity_units' => $input['quantityUnits'],
                'reason' => trim($input['reason']),
                'status' => $input['status'],
                'credit_cents' => $input['creditCents'],
                'created_at' => $existing?->created_at ?? now(),
                'updated_at' => now(),
            ];
            DB::table('inventory_supplier_returns')->updateOrInsert(
                ['company_id' => $actor->companyId, 'id' => $input['id']],
                $record,
            );

            return $this->returnData((object) $record);
        });

        return response()->json(['data' => $result], 201);
    }

    public function storeLocation(SaveInventoryLocationRequest $request, IdempotentInventoryOperation $idempotency): JsonResponse
    {
        /** @var CompanyActor $actor */
        $actor = $request->user();
        $input = $request->validated();
        $result = $idempotency->execute($actor, 'location.create', (string) $request->header('Idempotency-Key'), $request->getContent(), function () use ($actor, $input): array {
            $location = InventoryLocation::create([
                'id' => $input['id'],
                'company_id' => $actor->companyId,
                'name' => trim($input['name']),
                'active' => $input['active'],
            ]);

            return ['id' => $location->id, 'name' => $location->name, 'active' => $location->active];
        });

        return response()->json(['data' => $result], 201);
    }

    public function store(SaveInventoryPurchaseOrderRequest $request, IdempotentInventoryOperation $idempotency): JsonResponse
    {
        /** @var CompanyActor $actor */
        $actor = $request->user();
        $input = $request->validated();
        $result = $idempotency->execute($actor, 'purchase.create', (string) $request->header('Idempotency-Key'), $request->getContent(), function () use ($actor, $input): array {
            $this->verifyPurchaseReferences($actor->companyId, $input);
            $order = InventoryPurchaseOrder::create([
                'id' => $input['id'],
                'company_id' => $actor->companyId,
                'supplier_id' => $input['supplierId'],
                'number' => $this->nextPurchaseNumber($actor->companyId, (int) substr($input['date'], 0, 4)),
                'date' => $input['date'],
                'expected_date' => $input['expectedDate'] ?? null,
                'status' => $input['status'],
                'shipping_cents' => $input['shippingCents'],
                'taxes_cents' => $input['taxesCents'],
                'notes' => $input['notes'] ?? '',
                'acquisition_allocation' => $input['acquisitionAllocation'],
            ]);
            $this->replacePurchaseLines($actor->companyId, $order, $input['lines']);

            return $this->purchaseData($order->load(['lines', 'receipts.lines']));
        });

        return response()->json(['data' => $result], 201);
    }

    public function update(SaveInventoryPurchaseOrderRequest $request, string $purchase, IdempotentInventoryOperation $idempotency): JsonResponse
    {
        /** @var CompanyActor $actor */
        $actor = $request->user();
        $input = $request->validated();
        abort_unless($input['id'] === $purchase, 422, 'PURCHASE_ID_MISMATCH');
        $result = $idempotency->execute($actor, 'purchase.update.'.$purchase, (string) $request->header('Idempotency-Key'), $request->getContent(), function () use ($actor, $input, $purchase): array {
            $order = InventoryPurchaseOrder::where('company_id', $actor->companyId)->whereKey($purchase)->lockForUpdate()->first();
            if ($order === null) {
                throw new SecurityFailure('RESOURCE_NOT_FOUND', 404);
            }
            if ($order->version !== $input['version']) {
                throw new SecurityFailure('VERSION_CONFLICT', 409);
            }
            if ($order->status !== 'draft' || $order->receipts()->exists()) {
                throw new SecurityFailure('PURCHASE_LOCKED', 409);
            }

            $this->verifyPurchaseReferences($actor->companyId, $input, $order->supplier_id);
            $order->fill([
                'supplier_id' => $input['supplierId'],
                'date' => $input['date'],
                'expected_date' => $input['expectedDate'] ?? null,
                'status' => $input['status'],
                'shipping_cents' => $input['shippingCents'],
                'taxes_cents' => $input['taxesCents'],
                'notes' => $input['notes'] ?? '',
                'acquisition_allocation' => $input['acquisitionAllocation'],
                'version' => $order->version + 1,
            ])->save();
            $order->lines()->delete();
            $this->replacePurchaseLines($actor->companyId, $order, $input['lines']);

            return $this->purchaseData($order->load(['lines', 'receipts.lines']));
        });

        return response()->json(['data' => $result]);
    }

    public function receive(RecordInventoryPurchaseReceiptRequest $request, string $purchase, IdempotentInventoryOperation $idempotency): JsonResponse
    {
        /** @var CompanyActor $actor */
        $actor = $request->user();
        $input = $request->validated();
        abort_unless($input['purchaseId'] === $purchase, 422, 'PURCHASE_ID_MISMATCH');
        $result = $idempotency->execute($actor, 'purchase.receive.'.$purchase, (string) $request->header('Idempotency-Key'), $request->getContent(), function () use ($actor, $input, $purchase): array {
            $existingReceipt = InventoryPurchaseReceipt::where('company_id', $actor->companyId)->whereKey($input['id'])->with('lines')->first();
            if ($existingReceipt !== null) {
                if (! $this->receiptMatches($existingReceipt, $input)) {
                    throw new SecurityFailure('IDEMPOTENCY_CONFLICT', 409);
                }

                return $this->receiptData($existingReceipt);
            }

            if (InventoryPurchaseReceipt::where('company_id', $actor->companyId)->where('reference', trim($input['reference']))->exists()) {
                throw new SecurityFailure('PURCHASE_RECEIPT_ALREADY_PROCESSED', 409);
            }

            $order = InventoryPurchaseOrder::where('company_id', $actor->companyId)->whereKey($purchase)->lockForUpdate()->with('lines')->first();
            if ($order === null) {
                throw new SecurityFailure('RESOURCE_NOT_FOUND', 404);
            }
            if (! in_array($order->status, ['ordered', 'partiallyReceived'], true)) {
                throw new SecurityFailure('PURCHASE_LOCKED', 409);
            }
            $location = InventoryLocation::where('company_id', $actor->companyId)->whereKey($input['locationId'])->where('active', true)->first();
            if ($location === null) {
                throw ValidationException::withMessages(['locationId' => 'PURCHASE_LOCATION_INVALID']);
            }

            $orderLines = $order->lines->keyBy('id');
            $receiptLines = [];
            foreach ($input['lines'] as $inputLine) {
                $orderLine = $orderLines->get($inputLine['lineId']);
                if ($orderLine === null) {
                    throw ValidationException::withMessages(['lines' => 'PURCHASE_ORDER_LINE_NOT_FOUND']);
                }
                if ($orderLine->received_units + $inputLine['quantityUnits'] > $orderLine->quantity_units) {
                    throw ValidationException::withMessages(['lines' => 'PURCHASE_OVER_RECEIPT']);
                }
                $receiptLines[] = [$orderLine, $inputLine];
            }

            $allocations = $this->shippingAllocations($order);
            $receipt = InventoryPurchaseReceipt::create([
                'id' => $input['id'],
                'company_id' => $actor->companyId,
                'purchase_order_id' => $order->id,
                'location_id' => $location->id,
                'reference' => trim($input['reference']),
                'date' => $input['date'],
            ]);

            foreach ($receiptLines as [$orderLine, $inputLine]) {
                $allocatedShipping = $this->shippingForReceivedLine($orderLine, $inputLine['quantityUnits'], $allocations[$orderLine->id]);
                $receiptLine = InventoryPurchaseReceiptLine::create([
                    'id' => (string) Str::uuid(),
                    'company_id' => $actor->companyId,
                    'receipt_id' => $receipt->id,
                    'purchase_order_line_id' => $orderLine->id,
                    'quantity_units' => $inputLine['quantityUnits'],
                    'unit_cost_cents' => $inputLine['unitCostCents'],
                    'allocated_shipping_cents' => $allocatedShipping,
                ]);

                $product = InventoryProduct::where('company_id', $actor->companyId)->whereKey($orderLine->product_id)->lockForUpdate()->first();
                if ($product === null) {
                    throw new SecurityFailure('RESOURCE_NOT_FOUND', 404);
                }
                if ($product->available_units > 9007199254740991 - $inputLine['quantityUnits']) {
                    throw ValidationException::withMessages(['lines' => 'PURCHASE_STOCK_QUANTITY_OVERFLOW']);
                }
                $product->available_units += $inputLine['quantityUnits'];
                $product->purchase_price_cents = $inputLine['unitCostCents'];
                $product->version++;
                $product->save();

                InventoryMovement::create([
                    'id' => (string) Str::uuid(),
                    'company_id' => $actor->companyId,
                    'product_id' => $product->id,
                    'location_id' => $location->id,
                    'source_type' => 'purchase_receipt',
                    'source_id' => $receipt->id,
                    'type' => 'receipt',
                    'quantity_delta_units' => $inputLine['quantityUnits'],
                    'value_delta_cents' => (int) bcadd(
                        bcdiv(bcmul((string) $inputLine['quantityUnits'], (string) $inputLine['unitCostCents'], 0), '1000', 0),
                        (string) $allocatedShipping,
                        0,
                    ),
                    'reason' => trim($input['reference']),
                    'actor_subject' => $actor->subject,
                    'occurred_at' => now(),
                ]);

                $orderLine->received_units += $inputLine['quantityUnits'];
                $orderLine->save();
            }

            $order->status = $order->lines->every(fn (InventoryPurchaseOrderLine $line): bool => $line->fresh()->received_units === $line->quantity_units
            ) ? 'received' : 'partiallyReceived';
            $order->version++;
            $order->save();

            return $this->receiptData($receipt->load('lines'));
        });

        return response()->json(['data' => $result], 201);
    }

    /** @param array<string, mixed> $input */
    private function verifyPurchaseReferences(string $companyId, array $input, ?string $currentSupplierId = null): void
    {
        $supplier = InventorySupplier::where('company_id', $companyId)->whereKey($input['supplierId'])->first();
        if ($supplier === null || (! $supplier->active && $supplier->id !== $currentSupplierId)) {
            throw ValidationException::withMessages(['supplierId' => 'PURCHASE_SUPPLIER_INVALID']);
        }

        $productIds = array_values(array_unique(array_column($input['lines'], 'productId')));
        $foundProductIds = InventoryProduct::where('company_id', $companyId)->whereIn('id', $productIds)->pluck('id')->all();
        if (count($foundProductIds) !== count($productIds)) {
            throw ValidationException::withMessages(['lines' => 'PURCHASE_PRODUCT_INVALID']);
        }
    }

    /** @param list<array<string, mixed>> $lines */
    private function replacePurchaseLines(string $companyId, InventoryPurchaseOrder $order, array $lines): void
    {
        foreach ($lines as $line) {
            InventoryPurchaseOrderLine::create([
                'id' => $line['id'],
                'company_id' => $companyId,
                'purchase_order_id' => $order->id,
                'product_id' => $line['productId'],
                'quantity_units' => $line['quantityUnits'],
                'unit_price_cents' => $line['unitPriceCents'],
                'discount_cents' => $line['discountCents'],
            ]);
        }
    }

    private function nextPurchaseNumber(string $companyId, int $year): string
    {
        DB::table('inventory_purchase_sequences')->insertOrIgnore([
            'company_id' => $companyId,
            'year' => $year,
            'next_number' => 1,
        ]);
        $sequence = DB::table('inventory_purchase_sequences')->where('company_id', $companyId)->where('year', $year)->lockForUpdate()->first();
        if ($sequence === null || $sequence->next_number > 999999) {
            throw new SecurityFailure('PURCHASE_SEQUENCE_UNAVAILABLE', 409);
        }
        DB::table('inventory_purchase_sequences')->where('company_id', $companyId)->where('year', $year)->update(['next_number' => $sequence->next_number + 1]);

        return sprintf('PO-%d-%06d', $year, $sequence->next_number);
    }

    /** @return array<string, int> */
    private function shippingAllocations(InventoryPurchaseOrder $order): array
    {
        $weights = [];
        foreach ($order->lines as $line) {
            $lineValue = (int) bcdiv(bcmul((string) $line->quantity_units, (string) $line->unit_price_cents, 0), '1000', 0) - $line->discount_cents;
            $weights[$line->id] = $order->acquisition_allocation === 'quantity' ? $line->quantity_units : max(0, $lineValue);
        }
        $totalWeight = array_sum($weights);
        if ($totalWeight === 0) {
            $weights = $order->lines->mapWithKeys(fn (InventoryPurchaseOrderLine $line): array => [$line->id => $line->quantity_units])->all();
            $totalWeight = array_sum($weights);
        }

        $allocations = [];
        $allocatedCents = 0;
        foreach ($weights as $lineId => $weight) {
            $allocation = (int) bcdiv(bcmul((string) $order->shipping_cents, (string) $weight, 0), (string) $totalWeight, 0);
            $allocations[$lineId] = $allocation;
            $allocatedCents += $allocation;
        }
        $firstLineId = array_key_first($allocations);
        if ($firstLineId !== null) {
            $allocations[$firstLineId] += $order->shipping_cents - $allocatedCents;
        }

        return $allocations;
    }

    private function shippingForReceivedLine(InventoryPurchaseOrderLine $orderLine, int $quantityUnits, int $lineShippingCents): int
    {
        $previousReceivedUnits = $orderLine->received_units;
        $nextReceivedUnits = $previousReceivedUnits + $quantityUnits;
        $cumulativeAllocation = (int) bcdiv(bcmul((string) $lineShippingCents, (string) $nextReceivedUnits, 0), (string) $orderLine->quantity_units, 0);
        $previousAllocation = (int) bcdiv(bcmul((string) $lineShippingCents, (string) $previousReceivedUnits, 0), (string) $orderLine->quantity_units, 0);

        return $cumulativeAllocation - $previousAllocation;
    }

    /** @return array<string, mixed> */
    private function purchaseData(InventoryPurchaseOrder $order): array
    {
        return [
            'id' => $order->id,
            'number' => $order->number,
            'supplierId' => $order->supplier_id,
            'date' => $order->date->format('Y-m-d'),
            'expectedDate' => $order->expected_date?->format('Y-m-d') ?? '',
            'lines' => $order->lines->map(fn (InventoryPurchaseOrderLine $line): array => [
                'id' => $line->id,
                'productId' => $line->product_id,
                'quantityUnits' => $line->quantity_units,
                'unitPriceCents' => $line->unit_price_cents,
                'discountCents' => $line->discount_cents,
            ])->all(),
            'shippingCents' => $order->shipping_cents,
            'taxesCents' => $order->taxes_cents,
            'notes' => $order->notes,
            'status' => $order->status,
            'acquisitionAllocation' => $order->acquisition_allocation,
            'version' => $order->version,
            'receipts' => $order->receipts->map(fn (InventoryPurchaseReceipt $receipt): array => $this->receiptData($receipt))->all(),
            'createdAt' => $order->created_at?->toISOString(),
            'updatedAt' => $order->updated_at?->toISOString(),
        ];
    }

    /** @return array<string, mixed> */
    private function receiptData(InventoryPurchaseReceipt $receipt): array
    {
        return [
            'id' => $receipt->id,
            'reference' => $receipt->reference,
            'purchaseId' => $receipt->purchase_order_id,
            'date' => $receipt->date->format('Y-m-d'),
            'locationId' => $receipt->location_id,
            'lines' => $receipt->lines->map(fn (InventoryPurchaseReceiptLine $line): array => [
                'lineId' => $line->purchase_order_line_id,
                'quantityUnits' => $line->quantity_units,
                'unitCostCents' => $line->unit_cost_cents,
                'allocatedShippingCents' => $line->allocated_shipping_cents,
            ])->all(),
        ];
    }

    /** @return array<string, mixed> */
    private function returnData(object $record): array
    {
        return [
            'id' => $record->id,
            'number' => $record->number,
            'receiptId' => $record->receipt_id,
            'productId' => $record->product_id,
            'quantityUnits' => (int) $record->quantity_units,
            'reason' => $record->reason,
            'status' => $record->status,
            'creditCents' => (int) $record->credit_cents,
            'locationId' => $record->location_id,
        ];
    }

    /** @param array<string, mixed> $input */
    private function receiptMatches(InventoryPurchaseReceipt $receipt, array $input): bool
    {
        if ($receipt->purchase_order_id !== $input['purchaseId'] || $receipt->reference !== trim($input['reference'])
            || $receipt->date->format('Y-m-d') !== $input['date'] || $receipt->location_id !== $input['locationId']) {
            return false;
        }
        $existingLines = $receipt->lines->keyBy('purchase_order_line_id');
        foreach ($input['lines'] as $line) {
            $existingLine = $existingLines->get($line['lineId']);
            if ($existingLine === null || $existingLine->quantity_units !== $line['quantityUnits']
                || $existingLine->unit_cost_cents !== $line['unitCostCents']) {
                return false;
            }
        }

        return $existingLines->count() === count($input['lines']);
    }
}
