<?php

namespace App\Services;

use App\Auth\SecurityFailure;
use App\Models\Company;
use App\Models\CompanyMembership;
use Illuminate\Database\Eloquent\Collection;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Str;

final class CompanyManagementService
{
    public function __construct(private SecurityAudit $audit) {}

    public function createCompany(string $userId, string $idempotencyKey, string $requestHash, string $displayName, ?array $data, string $requestId): Company
    {
        return DB::transaction(function () use ($userId, $idempotencyKey, $requestHash, $displayName, $data, $requestId): Company {
            DB::table('company_creation_requests')->insertOrIgnore([
                'user_id' => $userId,
                'idempotency_key' => $idempotencyKey,
                'request_hash' => $requestHash,
                'company_id' => null,
                'created_at' => now(),
                'updated_at' => now(),
            ]);

            $creationRequest = DB::table('company_creation_requests')
                ->where('user_id', $userId)
                ->where('idempotency_key', $idempotencyKey)
                ->lockForUpdate()
                ->first();

            if ($creationRequest === null || ! hash_equals($creationRequest->request_hash, $requestHash)) {
                throw new SecurityFailure('IDEMPOTENCY_KEY_REUSED', 409);
            }

            if ($creationRequest->company_id !== null) {
                return Company::query()->findOrFail($creationRequest->company_id);
            }

            $company = Company::query()->create([
                'id' => (string) Str::uuid(),
                'display_name' => $displayName,
                'status' => 'active',
                'authorization_version' => 1,
                'data' => $data,
            ]);
            $membership = CompanyMembership::query()->create([
                'id' => (string) Str::uuid(),
                'company_id' => $company->id,
                'user_id' => $userId,
                'status' => 'active',
            ]);

            DB::table('company_membership_roles')->insert([
                'id' => (string) Str::uuid(),
                'membership_id' => $membership->id,
                'role_id' => 'owner',
                'revoked_at' => null,
            ]);
            DB::table('company_creation_requests')->where('id', $creationRequest->id)->update([
                'company_id' => $company->id,
                'updated_at' => now(),
            ]);
            $this->audit->record('company.created', $company->id, $userId, $requestId);

            return $company;
        }, 3);
    }

    /** @return Collection<int, Company> */
    public function listAccessibleCompanies(string $userId): Collection
    {
        return Company::query()
            ->join('company_memberships', 'companies.id', '=', 'company_memberships.company_id')
            ->where('company_memberships.user_id', $userId)
            ->where('company_memberships.status', 'active')
            ->select('companies.*')
            ->orderBy('companies.display_name')
            ->get();
    }

    public function updateCompany(Company $company, ?string $displayName, bool $hasData, ?array $data, string $userId, string $requestId): Company
    {
        return DB::transaction(function () use ($company, $displayName, $hasData, $data, $userId, $requestId): Company {
            $lockedCompany = Company::query()->whereKey($company->id)->lockForUpdate()->firstOrFail();
            if ($displayName !== null) {
                $lockedCompany->display_name = $displayName;
            }
            if ($hasData) {
                $lockedCompany->data = $data === null
                    ? null
                    : array_replace_recursive($lockedCompany->data ?? [], $data);
            }
            $lockedCompany->authorization_version++;
            $lockedCompany->save();
            $this->audit->record('company.updated', $lockedCompany->id, $userId, $requestId);

            return $lockedCompany;
        }, 3);
    }

    public function setArchived(Company $company, bool $isArchived, string $userId, string $requestId): Company
    {
        return DB::transaction(function () use ($company, $isArchived, $userId, $requestId): Company {
            $lockedCompany = Company::query()->whereKey($company->id)->lockForUpdate()->firstOrFail();
            $lockedCompany->status = $isArchived ? 'archived' : 'active';
            $lockedCompany->archived_at = $isArchived ? now() : null;
            $lockedCompany->authorization_version++;
            $lockedCompany->save();
            $this->audit->record($isArchived ? 'company.archived' : 'company.restored', $lockedCompany->id, $userId, $requestId);

            return $lockedCompany;
        }, 3);
    }

    public function deleteCompany(Company $company, string $userId, string $requestId): void
    {
        DB::transaction(function () use ($company, $userId, $requestId): void {
            $lockedCompany = Company::query()->whereKey($company->id)->lockForUpdate()->firstOrFail();
            if ($lockedCompany->status !== 'archived'
                || $lockedCompany->memberships()->exists()
                || $lockedCompany->establishments()->exists()) {
                throw new SecurityFailure('COMPANY_RETENTION_REQUIRED', 409);
            }

            $this->audit->record('company.deleted', $lockedCompany->id, $userId, $requestId);
            $lockedCompany->delete();
        }, 3);
    }
}
