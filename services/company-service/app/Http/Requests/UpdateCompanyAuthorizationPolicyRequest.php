<?php

namespace App\Http\Requests;

use Illuminate\Foundation\Http\FormRequest;
use Illuminate\Validation\Validator;

final class UpdateCompanyAuthorizationPolicyRequest extends FormRequest
{
    public function authorize(): bool
    {
        return true;
    }

    /** @return array<string, array<int, mixed>> */
    public function rules(): array
    {
        return [
            'expectedVersion' => ['required', 'integer', 'min:1'],
            'schemaVersion' => ['required', 'integer', 'in:1'],
            'distinctAuthorPermissions' => ['required', 'array'],
            'distinctAuthorPermissions.*' => ['required', 'boolean'],
        ];
    }

    public function withValidator(Validator $validator): void
    {
        $validator->after(function (Validator $validator): void {
            $unsupportedProperties = array_diff(array_keys($this->all()), ['expectedVersion', 'schemaVersion', 'distinctAuthorPermissions']);
            if ($unsupportedProperties !== []) {
                $validator->errors()->add('request', 'The request contains unsupported properties.');
            }

            $distinctAuthorPermissions = $this->input('distinctAuthorPermissions', []);
            if (! is_array($distinctAuthorPermissions)) {
                return;
            }

            $permissionCatalog = config('company_permissions.permissions');
            foreach (array_keys($distinctAuthorPermissions) as $permission) {
                if (! is_string($permission) || ! isset($permissionCatalog[$permission]) || ! $permissionCatalog[$permission]['mutating']) {
                    $validator->errors()->add('distinctAuthorPermissions', 'The policy contains unsupported permissions.');
                    break;
                }
            }
        });
    }
}
