<?php

namespace App\Services;

use App\Auth\CompanyActor;
use App\Auth\SecurityFailure;

final class SensitiveOperationAuthorization
{
    public function __construct(private SecurityAudit $audit) {}

    public function authorize(CompanyActor $actor, string $permission, ?string $preparedBy): void
    {
        if (! $actor->allows($permission)) {
            throw new SecurityFailure('FORBIDDEN', 403);
        }
        $permissionCatalog = config('company_permissions.permissions');
        foreach ($actor->distinctAuthorPermissions as $policyPermission => $isRequired) {
            if (! is_string($policyPermission) || ! isset($permissionCatalog[$policyPermission])
                || ! $permissionCatalog[$policyPermission]['mutating']
                || ! str_starts_with($policyPermission, config('company_security.permission_prefix').'.')
                || ! is_bool($isRequired)) {
                throw new SecurityFailure('AUTHORIZATION_UNAVAILABLE');
            }
        }
        // preparedBy must come from the locked source record, never from a request field.
        $distinctAuthorRequired = $actor->distinctAuthorPermissions[$permission] ?? false;
        if (! is_bool($distinctAuthorRequired)) {
            throw new SecurityFailure('AUTHORIZATION_UNAVAILABLE');
        }
        if ($distinctAuthorRequired && ($preparedBy === null || $actor->subject === $preparedBy)) {
            $this->audit->record('sensitive.authorization.denied', $actor->companyId, $actor->subject, $actor->requestId, ['permission' => $permission]);
            throw new SecurityFailure('SEPARATION_OF_DUTIES_REQUIRED', 403);
        }
        $this->audit->record('sensitive.authorization.granted', $actor->companyId, $actor->subject, $actor->requestId, ['permission' => $permission, 'preparedBy' => $preparedBy]);
    }
}
