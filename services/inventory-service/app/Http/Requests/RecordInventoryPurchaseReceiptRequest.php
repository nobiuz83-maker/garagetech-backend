<?php

namespace App\Http\Requests;

use Illuminate\Foundation\Http\FormRequest;
use Illuminate\Validation\Validator;

final class RecordInventoryPurchaseReceiptRequest extends FormRequest
{
    public function authorize(): bool
    {
        return true;
    }

    public function rules(): array
    {
        return [
            'id' => ['required', 'uuid'],
            'purchaseId' => ['required', 'uuid'],
            'reference' => ['required', 'string', 'max:255'],
            'date' => ['required', 'date_format:Y-m-d'],
            'locationId' => ['required', 'uuid'],
            'lines' => ['required', 'array', 'min:1', 'max:100'],
            'lines.*' => ['required', 'array'],
            'lines.*.lineId' => ['required', 'uuid'],
            'lines.*.quantityUnits' => ['required', 'integer', 'min:1', 'max:9007199254740991'],
            'lines.*.unitCostCents' => ['required', 'integer', 'min:0', 'max:9007199254740991'],
        ];
    }

    public function after(): array
    {
        return [function (Validator $validator): void {
            if (array_diff(array_keys($this->all()), ['id', 'purchaseId', 'reference', 'date', 'locationId', 'lines']) !== []) {
                $validator->errors()->add('request', 'PURCHASE_RECEIPT_UNKNOWN_PROPERTY');
            }
            $lineIds = [];
            foreach ($this->input('lines', []) as $index => $line) {
                if (! is_array($line)) {
                    continue;
                }
                if (array_diff(array_keys($line), ['lineId', 'quantityUnits', 'unitCostCents']) !== []) {
                    $validator->errors()->add("lines.$index", 'PURCHASE_RECEIPT_LINE_UNKNOWN_PROPERTY');
                }
                if (is_string($line['lineId'] ?? null)) {
                    $lineIds[] = $line['lineId'];
                }
            }
            if (count(array_unique($lineIds)) !== count($lineIds)) {
                $validator->errors()->add('lines', 'PURCHASE_RECEIPT_DUPLICATE_LINE_ID');
            }
            if (! preg_match('/^[A-Za-z0-9._:-]{16,128}$/D', (string) $this->header('Idempotency-Key', ''))) {
                $validator->errors()->add('idempotencyKey', 'IDEMPOTENCY_KEY_REQUIRED');
            }
        }];
    }
}
