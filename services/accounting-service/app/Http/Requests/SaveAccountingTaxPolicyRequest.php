<?php

namespace App\Http\Requests;

use Illuminate\Foundation\Http\FormRequest;
use Illuminate\Validation\Validator;

final class SaveAccountingTaxPolicyRequest extends FormRequest
{
    public function authorize(): bool
    {
        return true;
    }

    /** @return array<string, array<int, string>> */
    public function rules(): array
    {
        return [
            'gstRegistered' => ['required', 'boolean'], 'gstEffectiveDate' => ['present', 'nullable', 'date_format:Y-m-d'],
            'qstRegistered' => ['required', 'boolean'], 'qstEffectiveDate' => ['present', 'nullable', 'date_format:Y-m-d'],
            'taxFrequency' => ['required', 'in:monthly,quarterly,annual'],
            'thresholdCents' => ['required', 'integer', 'min:1', 'max:9007199254740991'],
            'thresholdExcludedInvoiceIds' => ['present', 'array', 'max:10000'],
            'thresholdExcludedInvoiceIds.*' => ['required', 'string', 'max:120'],
            'version' => ['required', 'integer', 'min:0'],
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
