<?php

namespace App\Http\Requests;

use Illuminate\Foundation\Http\FormRequest;
use Illuminate\Validation\Rule;
use Illuminate\Validation\Validator;

final class InternalCompanyAuthorizationRequest extends FormRequest
{
    public function authorize(): bool
    {
        return is_string($this->attributes->get('verified_machine'));
    }

    /** @return array<string, array<int, mixed>> */
    public function rules(): array
    {
        return [
            'userId' => ['required', 'string', 'regex:/^[1-9][0-9]{0,19}$/D'],
            'requiredPermissions' => ['required', 'array', 'min:1', 'max:10'],
            'requiredPermissions.*' => ['required', 'string', 'distinct:strict', Rule::in(array_keys(config('company_permissions.permissions')))],
        ];
    }

    public function withValidator(Validator $validator): void
    {
        $validator->after(function (Validator $validator): void {
            $unexpectedProperties = array_diff(array_keys($this->all()), ['userId', 'requiredPermissions']);
            if ($unexpectedProperties !== []) {
                $validator->errors()->add('request', 'The request contains unsupported properties.');
            }
        });
    }
}
