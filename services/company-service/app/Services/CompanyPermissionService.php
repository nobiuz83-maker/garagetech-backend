<?php

namespace App\Services;

use App\Auth\SecurityFailure;
use App\Models\Company;
use Illuminate\Support\Facades\DB;

final class CompanyPermissionService
{
    /** @return array{membershipId: string, authorizationVersion: int, permissions: list<string>} */
    public function requirePermissions(string $userId, string $companyId, array $requiredPermissions, bool $allowArchivedCompany = false): array
    {
        $company = Company::query()->whereKey($companyId)->first();
        $membership = $company?->memberships()
            ->where('user_id', $userId)
            ->where('status', 'active')
            ->first();

        if ($company === null || ($company->status !== 'active' && ! $allowArchivedCompany) || $membership === null) {
            throw new SecurityFailure('COMPANY_ACCESS_DENIED', 403);
        }

        $permissions = $this->resolvePermissions($membership->id);
        if (array_diff($requiredPermissions, $permissions) !== []) {
            throw new SecurityFailure('FORBIDDEN', 403);
        }

        return [
            'membershipId' => $membership->id,
            'authorizationVersion' => $company->authorization_version,
            'permissions' => $permissions,
        ];
    }

    /** @return list<string> */
    public function resolvePermissions(string $membershipId): array
    {
        $roleIds = DB::table('company_membership_roles')
            ->where('membership_id', $membershipId)
            ->whereNull('revoked_at')
            ->pluck('role_id');
        $roleCatalog = config('company_permissions.roles');
        $grantedPermissions = [];

        foreach ($roleIds as $roleId) {
            if (! isset($roleCatalog[$roleId])) {
                throw new SecurityFailure('AUTHORIZATION_CONFIGURATION_INVALID');
            }

            $grantedPermissions = [...$grantedPermissions, ...$roleCatalog[$roleId]];
        }

        $grantedPermissions = array_values(array_unique([
            ...$grantedPermissions,
            ...DB::table('company_permission_grants')
                ->where('membership_id', $membershipId)
                ->whereNull('revoked_at')
                ->pluck('permission')
                ->all(),
        ]));
        $permissionCatalog = config('company_permissions.permissions');

        foreach ($grantedPermissions as $permission) {
            if (! isset($permissionCatalog[$permission])
                || array_diff($permissionCatalog[$permission]['requires'], $grantedPermissions) !== []) {
                throw new SecurityFailure('AUTHORIZATION_CONFIGURATION_INVALID');
            }
        }

        return $grantedPermissions;
    }
}
