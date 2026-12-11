<?php

namespace App\Http\Controllers\Internal;

use App\Auth\SecurityFailure;
use App\Http\Controllers\Controller;
use App\Http\Requests\InternalCompanyAuthorizationRequest;
use App\Models\Company;
use App\Services\CompanyAuthorizationPolicyService;
use App\Services\CompanyPermissionService;
use Illuminate\Http\JsonResponse;

final class CompanyAuthorizationController extends Controller
{
    public function __invoke(
        InternalCompanyAuthorizationRequest $request,
        string $companyId,
        CompanyPermissionService $permissions,
        CompanyAuthorizationPolicyService $authorizationPolicies,
    ): JsonResponse {
        if ($request->header('X-Company-ID') !== $companyId) {
            throw new SecurityFailure('COMPANY_CONTEXT_MISMATCH', 400);
        }

        $company = Company::query()->find($companyId);
        if ($company === null) {
            throw new SecurityFailure('COMPANY_NOT_FOUND', 404);
        }

        $userId = $request->validated('userId');
        $membership = $company->memberships()->where('user_id', $userId)->first();
        $permissionsForMember = $membership === null ? [] : $permissions->resolvePermissions($membership->id);
        $companyIsActive = $company->status === 'active';
        $membershipIsActive = $membership?->status === 'active';
        $requiredPermissions = $request->validated('requiredPermissions');
        $permissionPrefix = explode('.', $requiredPermissions[0], 2)[0];
        $isAuthorized = $companyIsActive && $membershipIsActive
            && array_diff($requiredPermissions, $permissionsForMember) === [];

        return response()->json([
            'data' => [
                'companyId' => $companyId,
                'companyStatus' => $company->status,
                'membershipStatus' => $membership?->status,
                'membershipId' => $membership?->id,
                'authorized' => $isAuthorized,
                'permissions' => $permissionsForMember,
                'authorizationVersion' => $company->authorization_version,
                'authorizationPolicy' => $authorizationPolicies->resolve($companyId, $permissionPrefix),
            ],
        ]);
    }
}
