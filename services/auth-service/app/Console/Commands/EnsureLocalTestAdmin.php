<?php

namespace App\Console\Commands;

use App\Models\User;
use Illuminate\Console\Command;
use Illuminate\Support\Facades\DB;
use RuntimeException;

final class EnsureLocalTestAdmin extends Command
{
    protected $signature = 'auth:ensure-local-test-admin {--check : Verify the LOCAL-TEST administrator without changing data}';

    protected $description = 'Create the LOCAL-TEST administrator account idempotently';

    private const ADMIN_EMAIL = 'admin@vicartech-test.example';

    private const ADMIN_NAME = 'ViCarTech Admin';

    public function handle(): int
    {
        if (DB::connection()->getDatabaseName() !== 'vicartech_local_test_auth'
            && ! app()->environment('testing')) {
            $this->error('LOCAL-TEST administrator initialization requires vicartech_local_test_auth.');

            return self::FAILURE;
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

        $this->info('The LOCAL-TEST administrator account is ready. No company was created.');

        return $this->checkAdministrator();
    }

    private function checkAdministrator(): int
    {
        $administrator = User::query()->where('email', self::ADMIN_EMAIL)->first();
        if ($administrator === null) {
            $this->error('The LOCAL-TEST administrator account is missing.');

            return self::FAILURE;
        }

        $this->info('The LOCAL-TEST administrator account is verified.');

        return self::SUCCESS;
    }
}
