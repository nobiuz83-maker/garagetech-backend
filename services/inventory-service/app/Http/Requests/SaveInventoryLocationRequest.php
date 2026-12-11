<?php

namespace App\Http\Requests;

use Illuminate\Foundation\Http\FormRequest;
use Illuminate\Validation\Validator;

final class SaveInventoryLocationRequest extends FormRequest
{
    public function authorize(): bool
    {
        return true;
    }

    public function rules(): array
    {
        return [
            'id' => ['required', 'uuid'],
            'name' => ['required', 'string', 'max:255'],
            'active' => ['required', 'boolean'],
        ];
    }

    public function after(): array
    {
        return [function (Validator $validator): void {
            if (array_diff(array_keys($this->all()), ['id', 'name', 'active']) !== []) {
                $validator->errors()->add('request', 'INVENTORY_LOCATION_UNKNOWN_PROPERTY');
            }
            if (! preg_match('/^[A-Za-z0-9._:-]{16,128}$/D', (string) $this->header('Idempotency-Key', ''))) {
                $validator->errors()->add('idempotencyKey', 'IDEMPOTENCY_KEY_REQUIRED');
            }
        }];
    }
}
