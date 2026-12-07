<?php

namespace App\Console\Commands;

use Illuminate\Console\Command;
use Illuminate\Support\Facades\DB;
use RuntimeException;

final class ExportLegacyCompanies extends Command
{
    protected $signature = 'auth:export-legacy-companies {file : New JSON export path outside version control}';

    protected $description = 'Export existing AuthService companies and membership authorization records without modifying source data';

    public function handle(): int
    {
        $filePath = (string) $this->argument('file');
        if (file_exists($filePath) || ! is_dir(dirname($filePath)) || ! is_writable(dirname($filePath))) {
            $this->error('Choose a new file in an existing writable directory outside version control.');

            return self::FAILURE;
        }

        try {
            $export = DB::transaction(function (): array {
                $companies = DB::table('companies')->orderBy('id')->get(['id', 'display_name', 'status', 'authorization_version'])
                    ->map(fn (object $company): array => ['id' => $company->id, 'display_name' => $company->display_name, 'status' => $company->status, 'authorization_version' => (int) $company->authorization_version])->all();
                $memberships = DB::table('company_memberships')->orderBy('id')->get(['id', 'company_id', 'user_id', 'status'])
                    ->map(fn (object $membership): array => ['id' => $membership->id, 'company_id' => $membership->company_id, 'user_id' => (string) $membership->user_id, 'status' => $membership->status])->all();
                $membershipIds = array_column($memberships, 'id');
                $roles = $membershipIds === [] ? [] : DB::table('company_membership_roles')->whereIn('membership_id', $membershipIds)->orderBy('membership_id')->orderBy('role_id')
                    ->get(['membership_id', 'role_id', 'revoked_at'])->map(fn (object $role): array => [
                        'id' => $this->authorizationRecordId('role', $role->membership_id, $role->role_id),
                        'membership_id' => $role->membership_id,
                        'role_id' => $role->role_id,
                        'revoked_at' => $role->revoked_at === null ? null : (string) $role->revoked_at,
                    ])->all();
                $grants = $membershipIds === [] ? [] : DB::table('company_permission_grants')->whereIn('membership_id', $membershipIds)->orderBy('membership_id')->orderBy('permission')
                    ->get(['membership_id', 'permission', 'revoked_at'])->map(fn (object $grant): array => [
                        'id' => $this->authorizationRecordId('grant', $grant->membership_id, $grant->permission),
                        'membership_id' => $grant->membership_id,
                        'permission' => $grant->permission,
                        'revoked_at' => $grant->revoked_at === null ? null : (string) $grant->revoked_at,
                    ])->all();

                return ['schemaVersion' => 1, 'companies' => $companies, 'memberships' => $memberships, 'roles' => $roles, 'grants' => $grants];
            }, 3);
            $temporaryPath = $filePath.'.'.bin2hex(random_bytes(8)).'.tmp';
            if (file_put_contents($temporaryPath, json_encode($export, JSON_PRETTY_PRINT | JSON_UNESCAPED_SLASHES | JSON_THROW_ON_ERROR), LOCK_EX) === false
                || ! chmod($temporaryPath, 0600) || ! rename($temporaryPath, $filePath)) {
                @unlink($temporaryPath);
                throw new RuntimeException('The export could not be written securely.');
            }
        } catch (\Throwable $exception) {
            $this->error($exception instanceof RuntimeException ? $exception->getMessage() : 'The legacy company export failed before completion.');

            return self::FAILURE;
        }

        $this->info(sprintf('Exported %d companies to the requested private path. Source data was left unchanged.', count($export['companies'])));

        return self::SUCCESS;
    }

    private function authorizationRecordId(string $recordType, string $membershipId, string $value): string
    {
        $namespace = 'a4dd53b0-0948-5fa9-84ab-16114d5d70b6';
        $hash = sha1(hex2bin(str_replace('-', '', $namespace)).$recordType.'|'.$membershipId.'|'.$value);
        $hash[12] = '5';
        $hash[16] = dechex((hexdec($hash[16]) & 0x3) | 0x8);

        return sprintf('%s-%s-%s-%s-%s', substr($hash, 0, 8), substr($hash, 8, 4), substr($hash, 12, 4), substr($hash, 16, 4), substr($hash, 20, 12));
    }
}
