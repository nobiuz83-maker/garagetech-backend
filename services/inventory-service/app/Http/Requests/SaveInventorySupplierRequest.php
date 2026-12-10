<?php

namespace App\Http\Requests;

use Illuminate\Foundation\Http\FormRequest;
use Illuminate\Validation\Validator;

final class SaveInventorySupplierRequest extends FormRequest
{
    public function authorize(): bool
    {
        return true;
    }

    public function rules(): array
    {
        return [
            'id' => ['required', 'uuid'],
            'tradeName' => ['required', 'string', 'max:255'],
            'legalName' => ['present', 'nullable', 'string', 'max:255'],
            'accountNumber' => ['present', 'nullable', 'string', 'max:255'],
            'contact' => ['present', 'nullable', 'string', 'max:255'],
            'phone' => ['present', 'nullable', 'string', 'max:255'],
            'email' => ['present', 'nullable', 'string', 'max:255', function (string $attribute, mixed $value, \Closure $fail): void {
                if ($value !== null && $value !== '' && ! filter_var($value, FILTER_VALIDATE_EMAIL)) {
                    $fail('SUPPLIER_EMAIL_INVALID');
                }
            }],
            'website' => ['present', 'nullable', 'string', 'max:2048', function (string $attribute, mixed $value, \Closure $fail): void {
                if ($value !== null && $value !== '' && filter_var($value, FILTER_VALIDATE_URL) === false) {
                    $fail('SUPPLIER_WEBSITE_INVALID');
                }
            }],
            'address' => ['sometimes', 'nullable', 'array:formatted,houseNumber,street,city,province,postalCode,country,countryCode,provinceCode,latitude,longitude,source,manualConfirmed'],
            'address.formatted' => ['present_with:address', 'nullable', 'string', 'max:2048'],
            'address.houseNumber' => ['present_with:address', 'nullable', 'string', 'max:255'],
            'address.street' => ['present_with:address', 'nullable', 'string', 'max:255'],
            'address.city' => ['present_with:address', 'nullable', 'string', 'max:255'],
            'address.province' => ['present_with:address', 'nullable', 'string', 'max:255'],
            'address.postalCode' => ['present_with:address', 'nullable', 'string', 'max:32'],
            'address.country' => ['present_with:address', 'nullable', 'string', 'max:255'],
            'address.countryCode' => ['present_with:address', 'nullable', 'string', 'max:3'],
            'address.provinceCode' => ['present_with:address', 'nullable', 'string', 'max:8'],
            'address.latitude' => ['sometimes', 'numeric', 'between:-90,90'],
            'address.longitude' => ['sometimes', 'numeric', 'between:-180,180'],
            'address.source' => ['sometimes', 'in:geoapify,manual'],
            'address.manualConfirmed' => ['sometimes', 'boolean'],
            'paymentTerms' => ['present', 'nullable', 'string', 'max:10000'],
            'currency' => ['required', 'string', 'regex:/^[A-Z]{3}$/'],
            'notes' => ['present', 'nullable', 'string', 'max:10000'],
            'active' => ['required', 'boolean'],
            'version' => [$this->isMethod('PUT') ? 'required' : 'prohibited', 'integer', 'min:1'],
        ];
    }

    public function after(): array
    {
        return [function (Validator $validator): void {
            if (array_diff(array_keys($this->all()), array_keys($this->rules())) !== []) {
                $validator->errors()->add('request', 'SUPPLIER_UNKNOWN_PROPERTY');
            }

            if (! preg_match('/^[A-Za-z0-9._:-]{1,128}$/', (string) $this->header('Idempotency-Key', ''))) {
                $validator->errors()->add('idempotencyKey', 'IDEMPOTENCY_KEY_REQUIRED');
            }
        }];
    }
}
