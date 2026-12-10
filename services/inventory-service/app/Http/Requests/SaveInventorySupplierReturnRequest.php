<?php

namespace App\Http\Requests;

use Illuminate\Foundation\Http\FormRequest;
use Illuminate\Validation\Validator;

final class SaveInventorySupplierReturnRequest extends FormRequest
{
    public function authorize(): bool
    {
        return true;
    }

    public function rules(): array
    {
        return [
            'id' => ['required', 'uuid'],
            'number' => ['required', 'string', 'max:100'],
            'receiptId' => ['required', 'uuid'],
            'productId' => ['required', 'uuid'],
            'quantityUnits' => ['required', 'integer', 'min:1', 'max:9007199254740991'],
            'reason' => ['present', 'string', 'max:1000'],
            'status' => ['required', 'in:draft,sent,credited'],
            'creditCents' => ['required', 'integer', 'min:0', 'max:9007199254740991'],
            'locationId' => ['present', 'nullable', 'uuid'],
        ];
    }

    public function after(): array
    {
        return [function (Validator $validator): void {
            $allowedFields = ['id', 'number', 'receiptId', 'productId', 'quantityUnits', 'reason', 'status', 'creditCents', 'locationId'];
            if (array_diff(array_keys($this->all()), $allowedFields) !== []) {
                $validator->errors()->add('request', 'PURCHASE_RETURN_UNKNOWN_PROPERTY');
            }
            if (! preg_match('/^[A-Za-z0-9._:-]{16,128}$/D', (string) $this->header('Idempotency-Key', ''))) {
                $validator->errors()->add('idempotencyKey', 'IDEMPOTENCY_KEY_REQUIRED');
            }
        }];
    }
}
