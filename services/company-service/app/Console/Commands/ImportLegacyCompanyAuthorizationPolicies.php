<?php

namespace App\Console\Commands;

use Illuminate\Console\Command;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Str;
use JsonException;
use RuntimeException;

final class ImportLegacyCompanyAuthorizationPolicies extends Command
{
    protected $signature = 'company:import-authorization-policies {files* : Private policy export files} {--apply : Persist validated policies; otherwise perform a dry run}';

    protected $description = 'Validate and optionally import company authorization policies without deleting source data';

    public function handle(): int
    {
        try {
            $policies = $this->readAndValidateExports($this->argument('files'));
            $this->validateAgainstTarget($policies);
            if (! $this->option('apply')) {
                $this->info(sprintf('Dry run valid: %d company authorization policies.', count($policies)));

                return self::SUCCESS;
            }

            $this->importPolicies($policies);
        } catch (RuntimeException|JsonException $exception) {
            $this->error($exception->getMessage());

            return self::FAILURE;
        }

        $this->info(sprintf('Imported %d company authorization policies. Source exports and legacy database rows were retained.', count($policies)));

        return self::SUCCESS;
    }

    /** @param list<string> $filePaths
     * @return array<string, array<string, bool>>
     */
    private function readAndValidateExports(array $filePaths): array
    {
        if ($filePaths === []) {
            throw new RuntimeException('At least one private policy export file is required.');
        }

        $servicePrefixes = [
            'billing-service' => 'billing',
            'inventory-service' => 'inventory',
            'interventions-service' => 'interventions',
            'accounting-service' => 'accounting',
        ];
        $permissionCatalog = config('company_permissions.permissions');
        $policies = [];

        foreach ($filePaths as $filePath) {
            $realPath = realpath($filePath);
            $repositoryRoot = realpath(base_path());
            if ($realPath === false || $repositoryRoot === false || ! is_file($realPath) || ! is_readable($realPath) || is_link($filePath)
                || str_starts_with($realPath, $repositoryRoot.DIRECTORY_SEPARATOR)
                || (fileperms($realPath) & 0077) !== 0) {
                throw new RuntimeException('Policy exports must be regular private files outside the repository.');
            }

            $export = json_decode((string) file_get_contents($realPath), true, 512, JSON_THROW_ON_ERROR);
            if (! is_array($export) || array_keys($export) !== ['schemaVersion', 'service', 'policies']
                || $export['schemaVersion'] !== 1 || ! isset($servicePrefixes[$export['service']])
                || ! is_array($export['policies']) || ! array_is_list($export['policies'])) {
                throw new RuntimeException('A policy export has an unsupported format or service identity.');
            }

            $servicePrefix = $servicePrefixes[$export['service']];
            $seenCompanyIds = [];
            foreach ($export['policies'] as $policy) {
                if (! is_array($policy) || array_keys($policy) !== ['company_id', 'version', 'data']
                    || ! is_string($policy['company_id']) || ! Str::isUuid($policy['company_id'])
                    || ! is_int($policy['version']) || $policy['version'] < 1
                    || ! is_array($policy['data'])
                    || array_keys($policy['data']) !== ['schemaVersion', 'distinctAuthorPermissions']
                    || $policy['data']['schemaVersion'] !== 1 || ! is_array($policy['data']['distinctAuthorPermissions'])
                    || isset($seenCompanyIds[$policy['company_id']])) {
                    throw new RuntimeException('A company policy record is malformed or duplicated.');
                }
                $seenCompanyIds[$policy['company_id']] = true;

                foreach ($policy['data']['distinctAuthorPermissions'] as $permission => $isRequired) {
                    if (! is_string($permission) || ! str_starts_with($permission, $servicePrefix.'.')
                        || ! isset($permissionCatalog[$permission]) || ! $permissionCatalog[$permission]['mutating']
                        || ! is_bool($isRequired)) {
                        throw new RuntimeException('A company policy contains an unsupported permission or value.');
                    }
                    if (isset($policies[$policy['company_id']][$permission])
                        && $policies[$policy['company_id']][$permission] !== $isRequired) {
                        throw new RuntimeException("Company {$policy['company_id']} has conflicting policies for {$permission}.");
                    }
                    $policies[$policy['company_id']][$permission] = $isRequired;
                }
                $policies[$policy['company_id']] ??= [];
            }
        }

        foreach ($policies as &$companyPermissions) {
            ksort($companyPermissions);
        }
        unset($companyPermissions);

        return $policies;
    }

    /** @param array<string, array<string, bool>> $policies */
    private function validateAgainstTarget(array $policies): void
    {
        foreach ($policies as $companyId => $permissions) {
            if (! DB::table('companies')->where('id', $companyId)->exists()) {
                throw new RuntimeException("Company {$companyId} must be imported before its authorization policy.");
            }

            $existingPolicy = DB::table('company_authorization_policies')->where('company_id', $companyId)->first();
            if ($existingPolicy === null) {
                continue;
            }

            $existingData = json_decode($existingPolicy->data, true, 512, JSON_THROW_ON_ERROR);
            if (! is_array($existingData) || ($existingData['schemaVersion'] ?? null) !== 1
                || ! is_array($existingData['distinctAuthorPermissions'] ?? null)) {
                throw new RuntimeException("Company {$companyId} already has a malformed authorization policy.");
            }

            foreach ($permissions as $permission => $isRequired) {
                if (array_key_exists($permission, $existingData['distinctAuthorPermissions'])
                    && $existingData['distinctAuthorPermissions'][$permission] !== $isRequired) {
                    throw new RuntimeException("Company {$companyId} already has a conflicting policy for {$permission}.");
                }
            }
        }
    }

    /** @param array<string, array<string, bool>> $policies */
    private function importPolicies(array $policies): void
    {
        DB::transaction(function () use ($policies): void {
            foreach ($policies as $companyId => $importedPermissions) {
                $company = DB::table('companies')->where('id', $companyId)->lockForUpdate()->first();
                if ($company === null) {
                    throw new RuntimeException("Company {$companyId} disappeared before its policy could be imported.");
                }
                $existingPolicy = DB::table('company_authorization_policies')->where('company_id', $companyId)->lockForUpdate()->first();
                $existingData = $existingPolicy === null
                    ? ['schemaVersion' => 1, 'distinctAuthorPermissions' => []]
                    : json_decode($existingPolicy->data, true, 512, JSON_THROW_ON_ERROR);
                foreach ($importedPermissions as $permission => $isRequired) {
                    if (array_key_exists($permission, $existingData['distinctAuthorPermissions'])
                        && $existingData['distinctAuthorPermissions'][$permission] !== $isRequired) {
                        throw new RuntimeException("Company {$companyId} policy changed during import for {$permission}.");
                    }
                }
                $mergedPermissions = [...$existingData['distinctAuthorPermissions'], ...$importedPermissions];
                ksort($mergedPermissions);

                if ($existingPolicy !== null && $mergedPermissions === $existingData['distinctAuthorPermissions']) {
                    continue;
                }

                $now = now();
                DB::table('company_authorization_policies')->updateOrInsert(
                    ['company_id' => $companyId],
                    [
                        'version' => $existingPolicy === null ? 1 : (int) $existingPolicy->version + 1,
                        'data' => json_encode(['schemaVersion' => 1, 'distinctAuthorPermissions' => $mergedPermissions], JSON_THROW_ON_ERROR),
                        'created_at' => $existingPolicy?->created_at ?? $now,
                        'updated_at' => $now,
                    ],
                );
            }
        }, 3);
    }
}
