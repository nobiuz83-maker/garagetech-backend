<?php

namespace App\Policies;

use App\Models\Company;
use App\Services\CompanyPermissionService;

final class CompanyPolicy
{
    public function __construct(private CompanyPermissionService $permissions) {}

    /** @return array{membershipId: string, authorizationVersion: int, permissions: list<string>} */
    public function authorize(string $userId, Company $company, string $permission, bool $allowArchivedCompany = false): array
    {
        return $this->permissions->requirePermissions($userId, $company->id, [$permission], $allowArchivedCompany);
    }
}
