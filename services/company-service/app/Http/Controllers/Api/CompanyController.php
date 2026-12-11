<?php

namespace App\Http\Controllers\Api;

use App\Auth\SecurityFailure;
use App\Http\Controllers\Controller;
use App\Http\Requests\StoreCompanyRequest;
use App\Http\Requests\UpdateCompanyAuthorizationPolicyRequest;
use App\Http\Requests\UpdateCompanyRequest;
use App\Http\Resources\CompanyResource;
use App\Models\Company;
use App\Policies\CompanyPolicy;
use App\Services\CompanyAuthorizationPolicyService;
use App\Services\CompanyManagementService;
use App\Services\CompanyPermissionService;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use Illuminate\Support\Str;

final class CompanyController extends Controller
{
    public function __construct(
        private CompanyManagementService $companies,
        private CompanyPolicy $policy,
        private CompanyPermissionService $permissions,
        private CompanyAuthorizationPolicyService $authorizationPolicies,
    ) {}

    public function index(Request $request): JsonResponse
    {
        $companies = $this->companies->listAccessibleCompanies($this->userId($request));

        return CompanyResource::collection($companies)->response();
    }

    public function store(StoreCompanyRequest $request): JsonResponse
    {
        $idempotencyKey = $request->header('Idempotency-Key', '');
        if (! Str::isUuid($idempotencyKey)) {
            throw new SecurityFailure('IDEMPOTENCY_KEY_REQUIRED', 400);
        }

        $validated = $request->validated();
        $requestHash = hash('sha256', json_encode($validated, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_THROW_ON_ERROR));
        $company = $this->companies->createCompany(
            $this->userId($request), $idempotencyKey, $requestHash,
            $validated['displayName'], $validated['data'] ?? null, $request->header('X-Request-ID'),
        );

        return $this->companyResponse($request, $company, 201);
    }

    public function show(Request $request, string $companyId): JsonResponse
    {
        $company = Company::query()->findOrFail($companyId);
        $this->policy->authorize($this->userId($request), $company, 'identity.companies.read');

        return $this->companyResponse($request, $company);
    }

    public function permissions(Request $request, string $companyId): JsonResponse
    {
        $company = Company::query()->findOrFail($companyId);
        $userId = $this->userId($request);
        $authorization = $this->policy->authorize($userId, $company, 'identity.companies.read');

        return response()->json(['data' => [
            'companyId' => $company->id,
            'authorizationVersion' => $authorization['authorizationVersion'],
            'permissions' => $this->permissions->resolvePermissions($authorization['membershipId']),
        ]]);
    }

    public function authorizationPolicy(Request $request, string $companyId): JsonResponse
    {
        $company = Company::query()->findOrFail($companyId);
        $this->policy->authorize($this->userId($request), $company, 'identity.companies.read');

        return response()->json(['data' => $this->authorizationPolicies->resolve($companyId)]);
    }

    public function updateAuthorizationPolicy(UpdateCompanyAuthorizationPolicyRequest $request, string $companyId): JsonResponse
    {
        $company = Company::query()->findOrFail($companyId);
        $this->policy->authorize($this->userId($request), $company, 'identity.companies.manage');
        $validated = $request->validated();
        $authorizationPolicy = $this->authorizationPolicies->update(
            $companyId,
            $validated['expectedVersion'],
            $validated['distinctAuthorPermissions'],
            $this->userId($request),
            (string) $request->header('X-Request-ID'),
        );

        return response()->json(['data' => $authorizationPolicy]);
    }

    public function update(UpdateCompanyRequest $request, string $companyId): JsonResponse
    {
        $company = Company::query()->findOrFail($companyId);
        $userId = $this->userId($request);
        $this->policy->authorize($userId, $company, 'identity.companies.manage');
        $validated = $request->validated();

        $updatedCompany = $this->companies->updateCompany(
            $company, $validated['displayName'] ?? null, array_key_exists('data', $validated), $validated['data'] ?? null,
            $userId, $request->header('X-Request-ID'),
        );

        return $this->companyResponse($request, $updatedCompany);
    }

    public function archive(Request $request, string $companyId): JsonResponse
    {
        return $this->setArchived($request, $companyId, true);
    }

    public function restore(Request $request, string $companyId): JsonResponse
    {
        return $this->setArchived($request, $companyId, false);
    }

    public function destroy(Request $request, string $companyId): JsonResponse
    {
        $company = Company::query()->findOrFail($companyId);
        $userId = $this->userId($request);
        $this->policy->authorize($userId, $company, 'identity.companies.manage', true);
        $this->companies->deleteCompany($company, $userId, $request->header('X-Request-ID'));

        return response()->json([], 204);
    }

    private function setArchived(Request $request, string $companyId, bool $isArchived): JsonResponse
    {
        $company = Company::query()->findOrFail($companyId);
        $userId = $this->userId($request);
        $this->policy->authorize($userId, $company, 'identity.companies.manage', ! $isArchived);

        $updatedCompany = $this->companies->setArchived(
            $company, $isArchived, $userId, $request->header('X-Request-ID'),
        );

        return $this->companyResponse($request, $updatedCompany);
    }

    private function companyResponse(Request $request, Company $company, int $status = 200): JsonResponse
    {
        return response()->json(['data' => (new CompanyResource($company))->resolve($request)], $status);
    }

    private function userId(Request $request): string
    {
        $userId = $request->attributes->get('authenticated_user_id');
        if (! is_string($userId)) {
            throw new SecurityFailure('AUTHENTICATION_REQUIRED', 401);
        }

        return $userId;
    }
}
