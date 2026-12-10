<?php

namespace App\Http\Requests;

use Illuminate\Foundation\Http\FormRequest;
use Illuminate\Validation\Validator;

final class ImportInventorySuppliersRequest extends FormRequest
{
    public function authorize(): bool
    {
        return true;
    }

    public function rules(): array
    {
        return [
            'suppliers' => ['required', 'array', 'max:500'],
            'suppliers.*' => ['required', 'array'],
            'suppliers.*.id' => ['required', 'uuid'],
            'suppliers.*.tradeName' => ['required', 'string', 'max:255'],
            'suppliers.*.legalName' => ['present', 'nullable', 'string', 'max:255'],
            'suppliers.*.accountNumber' => ['present', 'nullable', 'string', 'max:255'],
            'suppliers.*.contact' => ['present', 'nullable', 'string', 'max:255'],
            'suppliers.*.phone' => ['present', 'nullable', 'string', 'max:255'],
            'suppliers.*.email' => ['present', 'nullable', 'string', 'max:255'],
            'suppliers.*.website' => ['present', 'nullable', 'string', 'max:2048'],
            'suppliers.*.address' => ['sometimes', 'nullable', 'array:formatted,houseNumber,street,city,province,postalCode,country,countryCode,provinceCode,latitude,longitude,source,manualConfirmed'],
            'suppliers.*.address.formatted' => ['present_with:suppliers.*.address', 'nullable', 'string', 'max:2048'],
            'suppliers.*.address.houseNumber' => ['present_with:suppliers.*.address', 'nullable', 'string', 'max:255'],
            'suppliers.*.address.street' => ['present_with:suppliers.*.address', 'nullable', 'string', 'max:255'],
            'suppliers.*.address.city' => ['present_with:suppliers.*.address', 'nullable', 'string', 'max:255'],
            'suppliers.*.address.province' => ['present_with:suppliers.*.address', 'nullable', 'string', 'max:255'],
            'suppliers.*.address.postalCode' => ['present_with:suppliers.*.address', 'nullable', 'string', 'max:32'],
            'suppliers.*.address.country' => ['present_with:suppliers.*.address', 'nullable', 'string', 'max:255'],
            'suppliers.*.address.countryCode' => ['present_with:suppliers.*.address', 'nullable', 'string', 'max:3'],
            'suppliers.*.address.provinceCode' => ['present_with:suppliers.*.address', 'nullable', 'string', 'max:8'],
            'suppliers.*.address.latitude' => ['sometimes', 'numeric', 'between:-90,90'],
            'suppliers.*.address.longitude' => ['sometimes', 'numeric', 'between:-180,180'],
            'suppliers.*.address.source' => ['sometimes', 'in:geoapify,manual'],
            'suppliers.*.address.manualConfirmed' => ['sometimes', 'boolean'],
            'suppliers.*.paymentTerms' => ['present', 'nullable', 'string', 'max:10000'],
            'suppliers.*.currency' => ['required', 'string', 'regex:/^[A-Z]{3}$/'],
            'suppliers.*.notes' => ['present', 'nullable', 'string', 'max:10000'],
            'suppliers.*.active' => ['required', 'boolean'],
            'suppliers.*.createdAt' => ['required', 'date'],
            'suppliers.*.updatedAt' => ['required', 'date'],
        ];
    }

    public function after(): array
    {
        return [function (Validator $validator): void {
            $suppliers = $this->input('suppliers', []);
            if (! is_array($suppliers)) {
                return;
            }

            $allowedSupplierFields = [
                'id', 'tradeName', 'legalName', 'accountNumber', 'contact', 'phone', 'email', 'website',
                'address', 'paymentTerms', 'currency', 'notes', 'active', 'createdAt', 'updatedAt',
            ];
            $supplierIds = [];
            foreach ($suppliers as $index => $supplier) {
                if (! is_array($supplier)) {
                    continue;
                }
                if (array_diff(array_keys($supplier), $allowedSupplierFields) !== []) {
                    $validator->errors()->add("suppliers.$index", 'SUPPLIER_UNKNOWN_PROPERTY');
                }
                if (is_string($supplier['id'] ?? null)) {
                    $supplierIds[] = $supplier['id'];
                }
            }

            if (count(array_unique($supplierIds)) !== count($supplierIds)) {
                $validator->errors()->add('suppliers', 'SUPPLIER_DUPLICATE_ID');
            }
            if (! preg_match('/^[A-Za-z0-9._:-]{1,128}$/', (string) $this->header('Idempotency-Key', ''))) {
                $validator->errors()->add('idempotencyKey', 'IDEMPOTENCY_KEY_REQUIRED');
            }
        }];
    }
}
