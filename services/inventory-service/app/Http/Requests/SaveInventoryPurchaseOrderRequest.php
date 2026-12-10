<?php

namespace App\Http\Requests;

use Illuminate\Foundation\Http\FormRequest;
use Illuminate\Validation\Validator;

final class SaveInventoryPurchaseOrderRequest extends FormRequest
{
    public function authorize(): bool
    {
        return true;
    }

    public function rules(): array
    {
        return [
            'id' => ['required', 'uuid'],
            'supplierId' => ['required', 'uuid'],
            'date' => ['required', 'date_format:Y-m-d'],
            'expectedDate' => ['present', 'nullable', 'date_format:Y-m-d', 'after_or_equal:date'],
            'lines' => ['required', 'array', 'min:1', 'max:100'],
            'lines.*' => ['required', 'array'],
            'lines.*.id' => ['required', 'uuid'],
            'lines.*.productId' => ['required', 'uuid'],
            'lines.*.quantityUnits' => ['required', 'integer', 'min:1', 'max:9007199254740991'],
            'lines.*.unitPriceCents' => ['required', 'integer', 'min:0', 'max:9007199254740991'],
            'lines.*.discountCents' => ['required', 'integer', 'min:0', 'max:9007199254740991'],
            'shippingCents' => ['required', 'integer', 'min:0', 'max:9007199254740991'],
            'taxesCents' => ['required', 'integer', 'min:0', 'max:9007199254740991'],
            'notes' => ['present', 'nullable', 'string', 'max:10000'],
            'status' => ['required', 'in:draft,ordered'],
            'acquisitionAllocation' => ['required', 'in:value,quantity'],
            'version' => [$this->isMethod('PUT') ? 'required' : 'prohibited', 'integer', 'min:1'],
        ];
    }

    public function after(): array
    {
        return [function (Validator $validator): void {
            $allowedOrderFields = [
                'id', 'supplierId', 'date', 'expectedDate', 'lines', 'shippingCents', 'taxesCents',
                'notes', 'status', 'acquisitionAllocation', 'version',
            ];
            if (array_diff(array_keys($this->all()), $allowedOrderFields) !== []) {
                $validator->errors()->add('request', 'PURCHASE_UNKNOWN_PROPERTY');
            }

            $lineIds = [];
            foreach ($this->input('lines', []) as $index => $line) {
                if (! is_array($line)) {
                    continue;
                }
                if (array_diff(array_keys($line), ['id', 'productId', 'quantityUnits', 'unitPriceCents', 'discountCents']) !== []) {
                    $validator->errors()->add("lines.$index", 'PURCHASE_LINE_UNKNOWN_PROPERTY');
                }
                if (is_string($line['id'] ?? null)) {
                    $lineIds[] = $line['id'];
                }
                if (is_int($line['quantityUnits'] ?? null) && is_int($line['unitPriceCents'] ?? null)
                    && is_int($line['discountCents'] ?? null)
                    && $line['discountCents'] > intdiv($line['quantityUnits'] * $line['unitPriceCents'], 1000)) {
                    $validator->errors()->add("lines.$index.discountCents", 'PURCHASE_DISCOUNT_EXCEEDS_SUBTOTAL');
                }
            }
            if (count(array_unique($lineIds)) !== count($lineIds)) {
                $validator->errors()->add('lines', 'PURCHASE_DUPLICATE_LINE_ID');
            }
            if (! preg_match('/^[A-Za-z0-9._:-]{16,128}$/D', (string) $this->header('Idempotency-Key', ''))) {
                $validator->errors()->add('idempotencyKey', 'IDEMPOTENCY_KEY_REQUIRED');
            }
        }];
    }
}
