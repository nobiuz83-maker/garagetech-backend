<?php

namespace App\Http\Requests;

use Illuminate\Foundation\Http\FormRequest;
use Illuminate\Validation\Validator;

final class PostJournalEntryRequest extends FormRequest
{
    public function authorize(): bool
    {
        return true;
    }

    /**
     * @return array<string, array<int, string>>
     */
    public function rules(): array
    {
        return [
            'id' => ['required', 'uuid'],
            'date' => ['required', 'date_format:Y-m-d'],
            'reference' => ['required', 'string', 'max:120'],
            'description' => ['required', 'string', 'max:1000'],
            'source' => ['required', 'in:manual'],
            'lines' => ['required', 'array', 'min:2', 'max:100'],
            'lines.*' => ['required', 'array:accountId,debitCents,creditCents'],
            'lines.*.accountId' => ['required', 'string', 'max:80'],
            'lines.*.debitCents' => ['required', 'integer', 'min:0', 'max:9007199254740991'],
            'lines.*.creditCents' => ['required', 'integer', 'min:0', 'max:9007199254740991'],
        ];
    }

    public function withValidator(Validator $validator): void
    {
        $validator->after(function (Validator $validator): void {
            if (array_diff(array_keys($this->all()), array_keys($this->rules())) !== []) {
                $validator->errors()->add('request', 'ACCOUNTING_UNKNOWN_PROPERTY');
            }

            $lines = $this->input('lines');
            if (! is_array($lines) || count($lines) < 2) {
                return;
            }

            $debitTotal = 0;
            $creditTotal = 0;
            foreach ($lines as $line) {
                if (! is_array($line) || ! is_int($line['debitCents'] ?? null) || ! is_int($line['creditCents'] ?? null)) {
                    return;
                }
                if (($line['debitCents'] > 0) === ($line['creditCents'] > 0)) {
                    $validator->errors()->add('lines', 'ACCOUNTING_LINE_SIDE_REQUIRED');

                    return;
                }
                $debitTotal += $line['debitCents'];
                $creditTotal += $line['creditCents'];
                if ($debitTotal > 9007199254740991 || $creditTotal > 9007199254740991) {
                    $validator->errors()->add('lines', 'ACCOUNTING_TOTAL_OUT_OF_RANGE');

                    return;
                }
            }

            if ($debitTotal !== $creditTotal) {
                $validator->errors()->add('lines', 'ACCOUNTING_ENTRY_UNBALANCED');
            }
        });
    }
}
