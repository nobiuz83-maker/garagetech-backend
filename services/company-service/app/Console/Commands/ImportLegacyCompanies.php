<?php

namespace App\Console\Commands;

use Illuminate\Console\Command;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Str;
use RuntimeException;

final class ImportLegacyCompanies extends Command
{
    protected $signature = 'company:import-legacy {file : Path to a schemaVersion 1 JSON export} {--apply : Persist validated records; otherwise perform a dry run}';

    protected $description = 'Validate and optionally import a legacy AuthService company export without deleting source data';

    public function handle(): int
    {
        $fileContents = @file_get_contents((string) $this->argument('file'));
        if (! is_string($fileContents)) {
            $this->error('The legacy company export could not be read.');

            return self::FAILURE;
        }

        try {
            $export = json_decode($fileContents, true, 512, JSON_THROW_ON_ERROR);
            $records = $this->validateExport($export);
            $this->validateAgainstTarget($records);
            if (! $this->option('apply')) {
                $this->info(sprintf('Dry run valid: %d companies and their memberships, roles, and grants.', count($records['companies'])));

                return self::SUCCESS;
            }

            $this->importRecords($records);
        } catch (RuntimeException|\JsonException $exception) {
            $this->error($exception->getMessage());

            return self::FAILURE;
        }

        $this->info(sprintf('Imported %d companies and their memberships, roles, and grants. The source export was retained.', count($records['companies'])));

        return self::SUCCESS;
    }

    /** @return array{companies: list<array<string, mixed>>, memberships: list<array<string, mixed>>, roles: list<array<string, mixed>>, grants: list<array<string, mixed>>} */
    private function validateExport(mixed $export): array
    {
        if (! is_array($export) || array_keys($export) !== ['schemaVersion', 'companies', 'memberships', 'roles', 'grants'] || $export['schemaVersion'] !== 1) {
            throw new RuntimeException('The export must contain exactly schemaVersion 1 and the companies, memberships, roles, and grants arrays.');
        }

        foreach (['companies', 'memberships', 'roles', 'grants'] as $recordType) {
            if (! is_array($export[$recordType]) || ! array_is_list($export[$recordType])) {
                throw new RuntimeException("The {$recordType} export must be a list.");
            }
        }

        $companies = $this->indexRecords($export['companies'], ['id', 'display_name', 'status', 'authorization_version'], 'company');
        $memberships = $this->indexRecords($export['memberships'], ['id', 'company_id', 'user_id', 'status'], 'membership');
        $roles = $this->indexRecords($export['roles'], ['id', 'membership_id', 'role_id', 'revoked_at'], 'role', false);
        $grants = $this->indexRecords($export['grants'], ['id', 'membership_id', 'permission', 'revoked_at'], 'permission grant', false);

        foreach ($companies as $company) {
            if (! is_string($company['display_name']) || trim($company['display_name']) === '' || mb_strlen($company['display_name']) > 200
                || ! in_array($company['status'], ['active', 'archived'], true) || ! is_numeric($company['authorization_version']) || (int) $company['authorization_version'] < 1) {
                throw new RuntimeException('A company contains invalid business fields.');
            }
        }
        $companyNames = array_map(fn (array $company): string => mb_strtolower($company['display_name']), $companies);
        if (count(array_unique($companyNames)) !== count($companyNames)) {
            throw new RuntimeException('The export contains company names that collide without regard to case.');
        }

        $companyIds = array_column($companies, 'id');
        $membershipIds = array_column($memberships, 'id');
        foreach ($memberships as $membership) {
            if (! in_array($membership['company_id'], $companyIds, true) || ! ctype_digit((string) $membership['user_id'])
                || ! in_array($membership['status'], ['active', 'suspended'], true)) {
                throw new RuntimeException('A membership references a missing company or contains invalid fields.');
            }
        }
        $membershipKeys = array_map(fn (array $membership): string => $membership['company_id'].'|'.$membership['user_id'], $memberships);
        if (count(array_unique($membershipKeys)) !== count($membershipKeys)) {
            throw new RuntimeException('The export contains duplicate company/user memberships.');
        }
        foreach ([...$roles, ...$grants] as $assignment) {
            if (! in_array($assignment['membership_id'], $membershipIds, true) || ! $this->isValidRevocationTime($assignment['revoked_at'])) {
                throw new RuntimeException('An authorization record references a missing membership or has an invalid revocation timestamp.');
            }
        }
        $supportedRoles = config('company_permissions.roles');
        $supportedPermissions = config('company_permissions.permissions');
        foreach ($roles as $role) {
            if (! is_string($role['role_id']) || ! is_array($supportedRoles) || ! isset($supportedRoles[$role['role_id']])) {
                throw new RuntimeException('A role assignment is outside the CompanyService role catalog.');
            }
        }
        $roleKeys = array_map(fn (array $role): string => $role['membership_id'].'|'.$role['role_id'], $roles);
        if (count(array_unique($roleKeys)) !== count($roleKeys)) {
            throw new RuntimeException('The export contains duplicate membership/role assignments.');
        }
        foreach ($grants as $grant) {
            if (! is_string($grant['permission']) || ! is_array($supportedPermissions) || ! isset($supportedPermissions[$grant['permission']])) {
                throw new RuntimeException('A permission grant is outside the CompanyService permission catalog.');
            }
        }
        $grantKeys = array_map(fn (array $grant): string => $grant['membership_id'].'|'.$grant['permission'], $grants);
        if (count(array_unique($grantKeys)) !== count($grantKeys)) {
            throw new RuntimeException('The export contains duplicate membership/permission grants.');
        }

        return compact('companies', 'memberships', 'roles', 'grants');
    }

    /** @return list<array<string, mixed>> */
    private function indexRecords(array $records, array $fields, string $recordType, bool $requireIdentifier = true): array
    {
        $identifiers = [];
        foreach ($records as $record) {
            if (! is_array($record) || array_diff(array_keys($record), $fields) !== [] || array_diff($fields, array_keys($record)) !== []) {
                throw new RuntimeException("Each {$recordType} record must contain exactly the declared fields.");
            }
            $identifier = $record['id'] ?? null;
            if ($identifier !== null) {
                if (! is_string($identifier) || ! Str::isUuid($identifier) || in_array($identifier, $identifiers, true)) {
                    throw new RuntimeException("A {$recordType} record has a missing, invalid, or duplicate UUID.");
                }
                $identifiers[] = $identifier;
            } elseif ($requireIdentifier) {
                throw new RuntimeException("A {$recordType} record is missing its UUID.");
            }
        }

        return $records;
    }

    private function isValidRevocationTime(mixed $revokedAt): bool
    {
        return $revokedAt === null || (is_string($revokedAt) && strtotime($revokedAt) !== false);
    }

    /** @param array{companies: list<array<string, mixed>>, memberships: list<array<string, mixed>>, roles: list<array<string, mixed>>, grants: list<array<string, mixed>>} $records */
    private function validateAgainstTarget(array $records): void
    {
        foreach (['companies', 'company_memberships', 'company_membership_roles', 'company_permission_grants'] as $table) {
            if (! DB::getSchemaBuilder()->hasTable($table)) {
                throw new RuntimeException("The target table {$table} is not available; run CompanyService migrations first.");
            }
        }

        foreach ($records['companies'] as $company) {
            $existingCompany = DB::table('companies')->where('id', $company['id'])->first();
            if ($existingCompany !== null && ($existingCompany->display_name !== $company['display_name'] || $existingCompany->status !== $company['status']
                || (int) $existingCompany->authorization_version !== (int) $company['authorization_version'])) {
                throw new RuntimeException("Company {$company['id']} already exists with conflicting values.");
            }
            if ($existingCompany !== null) {
                $this->assertSameRecord('companies', 'id', $company['id'], [
                    'display_name' => $company['display_name'],
                    'status' => $company['status'],
                    'authorization_version' => (int) $company['authorization_version'],
                ]);
            }
        }
        foreach ($records['memberships'] as $membership) {
            $existingMembership = DB::table('company_memberships')->where('id', $membership['id'])->first();
            if ($existingMembership !== null && ($existingMembership->company_id !== $membership['company_id'] || (string) $existingMembership->user_id !== (string) $membership['user_id']
                || $existingMembership->status !== $membership['status'])) {
                throw new RuntimeException("Membership {$membership['id']} already exists with conflicting values.");
            }
            if ($existingMembership !== null) {
                $this->assertSameRecord('company_memberships', 'id', $membership['id'], [
                    'company_id' => $membership['company_id'],
                    'user_id' => $membership['user_id'],
                    'status' => $membership['status'],
                ]);
            }
        }
        foreach ($records['companies'] as $company) {
            $matchingName = DB::table('companies')->whereRaw('LOWER(display_name) = ?', [mb_strtolower($company['display_name'])])
                ->where('id', '!=', $company['id'])->exists();
            if ($matchingName) {
                throw new RuntimeException("Company name {$company['display_name']} already belongs to another target company.");
            }
        }
        foreach ($records['memberships'] as $membership) {
            $duplicateMembership = DB::table('company_memberships')->where('company_id', $membership['company_id'])
                ->where('user_id', $membership['user_id'])->where('id', '!=', $membership['id'])->exists();
            if ($duplicateMembership) {
                throw new RuntimeException("Company/user membership for {$membership['company_id']} already exists under another identifier.");
            }
        }
        foreach ($records['roles'] as $role) {
            $this->assertAssignmentCanBeImported('company_membership_roles', $role['id'], $role['membership_id'], 'role_id', $role['role_id'], $role['revoked_at']);
        }
        foreach ($records['grants'] as $grant) {
            $this->assertAssignmentCanBeImported('company_permission_grants', $grant['id'], $grant['membership_id'], 'permission', $grant['permission'], $grant['revoked_at']);
        }
    }

    /** @param array<string, mixed> $expectedValues */
    private function assertSameRecord(string $table, string $identifierColumn, string $identifier, array $expectedValues): void
    {
        $existingRecord = DB::table($table)->where($identifierColumn, $identifier)->first();
        foreach ($expectedValues as $column => $expectedValue) {
            if ((string) ($existingRecord->{$column} ?? '') !== (string) $expectedValue) {
                throw new RuntimeException("Record {$identifier} in {$table} conflicts with the legacy export.");
            }
        }
    }

    private function assertAssignmentCanBeImported(string $table, string $identifier, string $membershipId, string $valueColumn, string $value, ?string $revokedAt): void
    {
        $existingRecord = DB::table($table)->where('membership_id', $membershipId)->where($valueColumn, $value)->first();
        if ($existingRecord !== null && $existingRecord->revoked_at !== $revokedAt) {
            throw new RuntimeException("Authorization assignment {$identifier} in {$table} conflicts with the legacy export.");
        }
        if ($existingRecord !== null && $existingRecord->id !== $identifier) {
            throw new RuntimeException("Authorization assignment {$identifier} already exists under a different identifier in {$table}.");
        }
    }

    /** @param array{companies: list<array<string, mixed>>, memberships: list<array<string, mixed>>, roles: list<array<string, mixed>>, grants: list<array<string, mixed>>} $records */
    private function importRecords(array $records): void
    {
        DB::transaction(function () use ($records): void {
            foreach ($records['companies'] as $company) {
                DB::table('companies')->insertOrIgnore([
                    'id' => $company['id'],
                    'display_name' => $company['display_name'],
                    'status' => $company['status'],
                    'authorization_version' => (int) $company['authorization_version'],
                    'data' => null,
                    'archived_at' => null,
                    'created_at' => now(),
                    'updated_at' => now(),
                ]);
            }
            foreach ($records['memberships'] as $membership) {
                DB::table('company_memberships')->insertOrIgnore([
                    'id' => $membership['id'],
                    'company_id' => $membership['company_id'],
                    'user_id' => $membership['user_id'],
                    'status' => $membership['status'],
                    'created_at' => now(),
                    'updated_at' => now(),
                ]);
            }
            foreach ($records['roles'] as $role) {
                DB::table('company_membership_roles')->insertOrIgnore([
                    'id' => $role['id'],
                    'membership_id' => $role['membership_id'],
                    'role_id' => $role['role_id'],
                    'revoked_at' => $role['revoked_at'],
                ]);
            }
            foreach ($records['grants'] as $grant) {
                DB::table('company_permission_grants')->insertOrIgnore([
                    'id' => $grant['id'],
                    'membership_id' => $grant['membership_id'],
                    'permission' => $grant['permission'],
                    'revoked_at' => $grant['revoked_at'],
                ]);
            }
        }, 3);
    }
}
