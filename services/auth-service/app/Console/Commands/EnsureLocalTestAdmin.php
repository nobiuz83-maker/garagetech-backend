<?php

namespace App\Console\Commands;

use App\Models\User;
use Illuminate\Console\Command;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Schema;
use Illuminate\Support\Str;
use RuntimeException;

final class EnsureLocalTestAdmin extends Command
{
    protected $signature = 'auth:ensure-local-test-admin {--check : Verify the LOCAL-TEST owner without changing data}';

    protected $description = 'Create the LOCAL-TEST administrator and ViCarTech owner membership idempotently';

    private const ADMIN_EMAIL = 'admin@vicartech-test.example';

    private const ADMIN_NAME = 'ViCarTech Admin';

    private const COMPANY_NAME = 'ViCarTech';

    public function handle(): int
    {
        if (DB::connection()->getDatabaseName() !== 'vicartech_local_test_auth'
            && ! app()->environment('testing')) {
            $this->error('LOCAL-TEST administrator initialization requires vicartech_local_test_auth.');

            return self::FAILURE;
        }

        foreach (['users', 'companies', 'company_memberships', 'company_membership_roles', 'company_security_audits'] as $requiredTable) {
            if (! Schema::hasTable($requiredTable)) {
                $this->error('Auth and company migrations must finish before LOCAL-TEST administrator initialization.');

                return self::FAILURE;
            }
        }

        if ($this->option('check')) {
            return $this->checkAdministrator();
        }

        try {
            $administrator = User::query()->where('email', self::ADMIN_EMAIL)->first();
            if ($administrator === null) {
                $password = $this->secret('Password for the LOCAL-TEST administrator (minimum 12 characters)');
                $passwordConfirmation = $this->secret('Confirm the LOCAL-TEST administrator password');
                if (! is_string($password) || strlen($password) < 12 || $password !== $passwordConfirmation) {
                    throw new RuntimeException('The password confirmation failed or the password is shorter than 12 characters.');
                }

                $administrator = DB::transaction(function () use ($password): User {
                    $existingAdministrator = User::query()->where('email', self::ADMIN_EMAIL)->lockForUpdate()->first();
                    if ($existingAdministrator !== null) {
                        return $existingAdministrator;
                    }

                    $administrator = User::query()->create([
                        'name' => self::ADMIN_NAME,
                        'email' => self::ADMIN_EMAIL,
                        'password' => $password,
                    ]);
                    $administrator->forceFill(['email_verified_at' => now()])->save();

                    return $administrator;
                });
            }
        } catch (RuntimeException $exception) {
            $this->error($exception->getMessage());

            return self::FAILURE;
        }

        if (! $this->provisionCompanyForAdministrator($administrator)) {
            return self::FAILURE;
        }

        $this->info('The LOCAL-TEST administrator and ViCarTech owner membership are ready.');

        return $this->checkAdministrator();
    }

    private function checkAdministrator(): int
    {
        $administrator = User::query()->where('email', self::ADMIN_EMAIL)->first();
        if ($administrator === null) {
            $this->error('The LOCAL-TEST administrator account is missing.');

            return self::FAILURE;
        }

        $company = DB::table('companies')->where('display_name', self::COMPANY_NAME)->first();
        if ($company === null) {
            $this->error('The ViCarTech LOCAL-TEST company is missing.');

            return self::FAILURE;
        }

        $membership = DB::table('company_memberships')
            ->where('company_id', $company->id)
            ->where('user_id', $administrator->getKey())
            ->where('status', 'active')
            ->first();
        if ($membership === null
            || ! DB::table('company_membership_roles')
                ->where('membership_id', $membership->id)
                ->where('role_id', 'owner')
                ->whereNull('revoked_at')
                ->exists()) {
            $this->error('The administrator is not an active owner of the ViCarTech company.');

            return self::FAILURE;
        }

        $this->info('LOCAL-TEST administrator, ViCarTech company, active owner role, and permissions are verified.');

        return self::SUCCESS;
    }

    private function provisionCompanyForAdministrator(User $administrator): bool
    {
        try {
            DB::transaction(function () use ($administrator): void {
                $existingCompany = DB::table('companies')
                    ->whereRaw('LOWER(display_name) = ?', [mb_strtolower(self::COMPANY_NAME)])
                    ->lockForUpdate()
                    ->first();
                if ($existingCompany !== null) {
                    $membership = DB::table('company_memberships')
                        ->where('company_id', $existingCompany->id)
                        ->where('user_id', $administrator->getKey())
                        ->first();
                    $isOwner = $membership !== null && $membership->status === 'active'
                        && DB::table('company_membership_roles')
                            ->where('membership_id', $membership->id)
                            ->where('role_id', 'owner')
                            ->whereNull('revoked_at')
                            ->exists();
                    if ($existingCompany->display_name === self::COMPANY_NAME && $isOwner) {
                        return;
                    }

                    throw new RuntimeException('A company with this name already exists and was left unchanged.');
                }

                $companyId = (string) Str::uuid();
                $membershipId = (string) Str::uuid();
                DB::table('companies')->insert([
                    'id' => $companyId,
                    'display_name' => self::COMPANY_NAME,
                    'status' => 'active',
                    'authorization_version' => 1,
                ]);
                DB::table('company_memberships')->insert([
                    'id' => $membershipId,
                    'company_id' => $companyId,
                    'user_id' => $administrator->getKey(),
                    'status' => 'active',
                ]);
                DB::table('company_membership_roles')->insert([
                    'membership_id' => $membershipId,
                    'role_id' => 'owner',
                    'revoked_at' => null,
                ]);
                DB::table('company_security_audits')->insert([
                    'id' => (string) Str::uuid(),
                    'company_id' => $companyId,
                    'actor_subject' => (string) $administrator->getKey(),
                    'request_id' => (string) Str::uuid(),
                    'action' => 'company.provisioned',
                    'details' => json_encode([
                        'schemaVersion' => 1,
                        'displayName' => self::COMPANY_NAME,
                        'ownerSubject' => $administrator->getKey(),
                    ], JSON_THROW_ON_ERROR),
                    'occurred_at' => now(),
                ]);
            });
        } catch (RuntimeException $exception) {
            $this->error($exception->getMessage());

            return false;
        }

        return true;
    }
}
