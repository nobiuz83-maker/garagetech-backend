<?php

namespace App\Http\Requests;

use Illuminate\Foundation\Http\FormRequest;
use Illuminate\Support\Str;
use Illuminate\Validation\Validator;

final class SaveServiceCatalogOverrideRequest extends FormRequest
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
            'serviceId' => ['required', 'string', 'max:80', 'regex:/^[A-Za-z0-9_-]+$/D'],
            'code' => ['required', 'string', 'max:100', 'regex:/^[A-Za-z0-9_-]+$/D'],
            'categoryId' => ['required', 'string', 'max:80', 'regex:/^[a-z0-9_-]+$/D'],
            'categoryIds' => ['required', 'array', 'min:1', 'max:20'],
            'categoryIds.*' => ['required', 'string', 'max:80', 'regex:/^[a-z0-9_-]+$/D'],
            'nameFr' => ['required', 'string', 'max:255'],
            'nameEn' => ['required', 'string', 'max:255'],
            'keywords' => ['required', 'array', 'max:100'],
            'keywords.*' => ['required', 'string', 'max:100'],
            'active' => ['required', 'boolean'],
            'custom' => ['required', 'boolean'],
            'version' => ['sometimes', 'integer', 'min:1'],
        ];
    }

    public function withValidator(Validator $validator): void
    {
        $validator->after(function (Validator $validator): void {
            $allowedKeys = ['serviceId', 'code', 'categoryId', 'categoryIds', 'nameFr', 'nameEn', 'keywords', 'active', 'custom', 'version'];
            $unknownKeys = array_diff(array_keys($this->all()), $allowedKeys);
            if ($unknownKeys !== []) {
                $validator->errors()->add('payload', 'Unsupported service catalog fields were provided.');
            }

            if ($this->boolean('custom') && (! Str::isUuid($this->input('serviceId')) || $this->input('code') !== 'CUSTOM_'.$this->input('serviceId'))) {
                $validator->errors()->add('serviceId', 'Custom service identifiers and codes must match.');
            }

            if (is_array($this->input('categoryIds')) && ! in_array($this->input('categoryId'), $this->input('categoryIds'), true)) {
                $validator->errors()->add('categoryId', 'The primary category must be included in categoryIds.');
            }
        });
    }
}
