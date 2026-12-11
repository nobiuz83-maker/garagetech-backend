<?php

namespace App\Services;

use App\Auth\SecurityFailure;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Str;

final class CompanyAuthorizationPolicyService
{
    /** @return array{version: int, distinctAuthorPermissions: array<string, bool>} */
    public function resolve(string $companyId, ?string $permissionPrefix = null): array
    {
        $policy = DB::table('company_authorization_policies')->where('company_id', $companyId)->first();
        if ($policy === null) {
            return ['version' => 1, 'distinctAuthorPermissions' => []];
        }

        $data = json_decode($policy->data, true);
        if (! is_array($data) || array_keys($data) !== ['schemaVersion', 'distinctAuthorPermissions']
            || ($data['schemaVersion'] ?? null) !== 1 || ! is_array($data['distinctAuthorPermissions'] ?? null)
            || (int) $policy->version < 1) {
            throw new SecurityFailure('AUTHORIZATION_UNAVAILABLE');
        }

        $permissionCatalog = config('company_permissions.permissions');
        foreach ($data['distinctAuthorPermissions'] as $permission => $isRequired) {
            if (! is_string($permission) || ! isset($permissionCatalog[$permission])
                || ! $permissionCatalog[$permission]['mutating'] || ! is_bool($isRequired)) {
                throw new SecurityFailure('AUTHORIZATION_UNAVAILABLE');
            }
        }

        $distinctAuthorPermissions = $permissionPrefix === null
            ? $data['distinctAuthorPermissions']
            : array_filter(
                $data['distinctAuthorPermissions'],
                fn (bool $isRequired, string $permission): bool => str_starts_with($permission, $permissionPrefix.'.'),
                ARRAY_FILTER_USE_BOTH,
            );

        return [
            'version' => (int) $policy->version,
            'distinctAuthorPermissions' => $distinctAuthorPermissions,
        ];
    }

    /** @param array<string, bool> $distinctAuthorPermissions
     * @return array{version: int, distinctAuthorPermissions: array<string, bool>}
     */
    public function update(
        string $companyId,
        int $expectedVersion,
        array $distinctAuthorPermissions,
        string $actorUserId,
        string $requestId,
    ): array {
        return DB::transaction(function () use ($companyId, $expectedVersion, $distinctAuthorPermissions, $actorUserId, $requestId): array {
            $company = DB::table('companies')->where('id', $companyId)->lockForUpdate()->first();
            if ($company === null) {
                throw new SecurityFailure('COMPANY_NOT_FOUND', 404);
            }
            $currentPolicy = DB::table('company_authorization_policies')->where('company_id', $companyId)->lockForUpdate()->first();
            $currentVersion = $currentPolicy === null ? 1 : (int) $currentPolicy->version;
            $currentData = $currentPolicy === null ? null : json_decode($currentPolicy->data, true);
            $currentPermissions = $currentPolicy === null
                ? []
                : (is_array($currentData) && ($currentData['schemaVersion'] ?? null) === 1
                    && is_array($currentData['distinctAuthorPermissions'] ?? null)
                    ? $currentData['distinctAuthorPermissions']
                    : null);

            if ($currentVersion !== $expectedVersion || ! is_array($currentPermissions)) {
                throw new SecurityFailure('POLICY_VERSION_CONFLICT', 409);
            }

            ksort($currentPermissions);
            $normalizedPermissions = $distinctAuthorPermissions;
            ksort($normalizedPermissions);
            if ($currentPermissions === $normalizedPermissions) {
                return ['version' => $currentVersion, 'distinctAuthorPermissions' => $normalizedPermissions];
            }

            $updatedVersion = $currentVersion + 1;
            $now = now();
            DB::table('company_authorization_policies')->updateOrInsert(
                ['company_id' => $companyId],
                [
                    'version' => $updatedVersion,
                    'data' => json_encode([
                        'schemaVersion' => 1,
                        'distinctAuthorPermissions' => $normalizedPermissions,
                    ], JSON_THROW_ON_ERROR),
                    'created_at' => $currentPolicy?->created_at ?? $now,
                    'updated_at' => $now,
                ],
            );
            DB::table('company_security_audits')->insert([
                'id' => (string) Str::uuid(),
                'company_id' => $companyId,
                'actor_user_id' => $actorUserId,
                'request_id' => $requestId,
                'action' => 'company.authorization_policy.updated',
                'details' => json_encode(['schemaVersion' => 1, 'version' => $updatedVersion], JSON_THROW_ON_ERROR),
                'occurred_at' => $now,
            ]);

            return ['version' => $updatedVersion, 'distinctAuthorPermissions' => $normalizedPermissions];
        }, 3);
    }
}
