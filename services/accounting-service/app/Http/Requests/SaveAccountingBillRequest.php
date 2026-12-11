<?php

namespace App\Http\Requests;

use Illuminate\Foundation\Http\FormRequest;
use Illuminate\Validation\Validator;

final class SaveAccountingBillRequest extends FormRequest
{
    public function authorize(): bool
    {
        return true;
    }

    /** @return array<string, array<int, string>> */
    public function rules(): array
    {
        return [
            'id' => ['required', 'uuid'],
            'kind' => ['required', 'in:expense,supplierInvoice'],
            'date' => ['required', 'date_format:Y-m-d'],
            'documentDate' => ['required', 'date_format:Y-m-d'],
            'dueDate' => ['required', 'date_format:Y-m-d'],
            'supplierId' => ['present', 'nullable', 'uuid'],
            'number' => ['required', 'string', 'max:120'],
            'description' => ['required', 'string', 'max:500'],
            'categoryId' => ['required', 'string', 'max:80'],
            'classification' => ['required', 'in:current,inventory,capital,personal,mixed,other'],
            'netCents' => ['required', 'integer', 'min:0', 'max:9007199254740991'],
            'gstCents' => ['required', 'integer', 'min:0', 'max:9007199254740991'],
            'qstCents' => ['required', 'integer', 'min:0', 'max:9007199254740991'],
            'otherTaxCents' => ['required', 'integer', 'min:0', 'max:9007199254740991'],
            'businessPercent' => ['required', 'numeric', 'between:0,100'],
            'gstEligiblePercent' => ['required', 'numeric', 'between:0,100'],
            'qstEligiblePercent' => ['required', 'numeric', 'between:0,100'],
            'eligibilityReason' => ['present', 'nullable', 'string', 'max:500'],
            'evidenceReference' => ['present', 'nullable', 'string', 'max:255'],
            'purchaseId' => ['present', 'nullable', 'uuid'],
            'receiptId' => ['present', 'nullable', 'uuid'],
            'notes' => ['present', 'nullable', 'string', 'max:10000'],
            'updatedAt' => ['sometimes', 'date'],
        ];
    }

    public function withValidator(Validator $validator): void
    {
        $validator->after(function (Validator $validator): void {
            if (array_diff(array_keys($this->all()), array_keys($this->rules())) !== []) {
                $validator->errors()->add('request', 'ACCOUNTING_UNKNOWN_PROPERTY');
            }
            if ($this->input('dueDate') < $this->input('documentDate')) {
                $validator->errors()->add('dueDate', 'ACCOUNTING_DUE_DATE_BEFORE_DOCUMENT_DATE');
            }
            if ($this->input('kind') === 'supplierInvoice' && ! $this->input('supplierId')) {
                $validator->errors()->add('supplierId', 'ACCOUNTING_SUPPLIER_REQUIRED');
            }
            $total = 0;
            foreach (['netCents', 'gstCents', 'qstCents', 'otherTaxCents'] as $amountField) {
                $amount = $this->input($amountField);
                if (! is_int($amount) || $total > 9007199254740991 - $amount) {
                    $validator->errors()->add($amountField, 'ACCOUNTING_AMOUNT_OUT_OF_RANGE');

                    return;
                }
                $total += $amount;
            }
            if ($total === 0) {
                $validator->errors()->add('netCents', 'ACCOUNTING_BILL_TOTAL_REQUIRED');
            }
            $classification = $this->input('classification');
            $businessPercent = $this->input('businessPercent');
            if (($classification === 'personal' && $businessPercent !== 0)
                || ($classification !== 'personal' && $classification !== 'mixed' && $businessPercent !== 100)
                || ($classification === 'mixed' && trim((string) $this->input('notes')) === '')) {
                $validator->errors()->add('classification', 'ACCOUNTING_CLASSIFICATION_INVALID');
            }
        });
    }
}
