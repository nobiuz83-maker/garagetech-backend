<?php

namespace App\Http\Requests;

use Illuminate\Foundation\Http\FormRequest;
use Illuminate\Validation\Validator;

final class UpdateCompanyRequest extends FormRequest
{
    public function authorize(): bool
    {
        return is_string($this->attributes->get('authenticated_user_id'));
    }

    /** @return array<string, array<int, mixed>> */
    public function rules(): array
    {
        return [
            'displayName' => ['sometimes', 'required', 'string', 'max:200'],
            'data' => ['sometimes', 'nullable', 'array:schemaVersion,address,contact,tax'],
            'data.schemaVersion' => ['sometimes', 'required_with:data', 'integer', 'in:1'],
            'data.address' => ['sometimes', 'nullable', 'array:line1,line2,city,region,postalCode,country'],
            'data.address.line1' => ['sometimes', 'nullable', 'string', 'max:200'],
            'data.address.line2' => ['sometimes', 'nullable', 'string', 'max:200'],
            'data.address.city' => ['sometimes', 'nullable', 'string', 'max:120'],
            'data.address.region' => ['sometimes', 'nullable', 'string', 'max:120'],
            'data.address.postalCode' => ['sometimes', 'nullable', 'string', 'max:32'],
            'data.address.country' => ['sometimes', 'nullable', 'string', 'size:2'],
            'data.contact' => ['sometimes', 'nullable', 'array:email,phone,website'],
            'data.contact.email' => ['sometimes', 'nullable', 'email', 'max:254'],
            'data.contact.phone' => ['sometimes', 'nullable', 'string', 'max:40'],
            'data.contact.website' => ['sometimes', 'nullable', 'url', 'max:255'],
            'data.tax' => ['sometimes', 'nullable', 'array:gstNumber,qstNumber'],
            'data.tax.gstNumber' => ['sometimes', 'nullable', 'string', 'max:32'],
            'data.tax.qstNumber' => ['sometimes', 'nullable', 'string', 'max:32'],
        ];
    }

    public function withValidator(Validator $validator): void
    {
        $validator->after(function (Validator $validator): void {
            $unexpectedProperties = array_diff(array_keys($this->all()), ['displayName', 'data']);
            if ($unexpectedProperties !== []) {
                $validator->errors()->add('request', 'The request contains unsupported properties.');
            }

            if ($this->all() === []) {
                $validator->errors()->add('request', 'At least one company property must be provided.');
            }
        });
    }
}
