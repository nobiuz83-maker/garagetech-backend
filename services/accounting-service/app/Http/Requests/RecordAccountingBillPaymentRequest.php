<?php

namespace App\Http\Requests;

use Illuminate\Foundation\Http\FormRequest;
use Illuminate\Validation\Validator;

final class RecordAccountingBillPaymentRequest extends FormRequest
{
    public function authorize(): bool
    {
        return true;
    }

    /** @return array<string, array<int, string>> */
    public function rules(): array
    {
        return [
            'id' => ['required', 'uuid'], 'date' => ['required', 'date_format:Y-m-d'],
            'amountCents' => ['required', 'integer', 'min:1', 'max:9007199254740991'],
            'accountId' => ['required', 'string', 'max:80'], 'method' => ['required', 'string', 'max:64'],
            'reference' => ['required', 'string', 'max:120'], 'notes' => ['present', 'nullable', 'string', 'max:10000'],
        ];
    }

    public function withValidator(Validator $validator): void
    {
        $validator->after(function (Validator $validator): void {
            if (array_diff(array_keys($this->all()), array_keys($this->rules())) !== []) {
                $validator->errors()->add('request', 'ACCOUNTING_UNKNOWN_PROPERTY');
            }
        });
    }
}
