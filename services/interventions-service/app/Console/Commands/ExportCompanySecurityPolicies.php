<?php

namespace App\Console\Commands;

use Illuminate\Console\Command;
use Illuminate\Support\Facades\DB;
use RuntimeException;

final class ExportCompanySecurityPolicies extends Command
{
    protected $signature = 'security:export-company-policies {file : New JSON export path outside version control}';

    protected $description = 'Export the legacy company security policies without changing their source records';

    public function handle(): int
    {
        $filePath = (string) $this->argument('file');
        $directoryPath = realpath(dirname($filePath));
        $repositoryRoot = realpath(base_path());
        if ($directoryPath === false || $repositoryRoot === false || file_exists($filePath)
            || ! is_writable($directoryPath) || str_starts_with($directoryPath.DIRECTORY_SEPARATOR, $repositoryRoot.DIRECTORY_SEPARATOR)) {
            $this->error('Choose a new file in an existing writable directory outside the service repository.');

            return self::FAILURE;
        }

        try {
            $policies = DB::table('company_security_policies')->orderBy('company_id')
                ->get(['company_id', 'version', 'data'])
                ->map(fn (object $policy): array => [
                    'company_id' => $policy->company_id,
                    'version' => (int) $policy->version,
                    'data' => json_decode($policy->data, true, 512, JSON_THROW_ON_ERROR),
                ])->all();
            $temporaryPath = $filePath.'.'.bin2hex(random_bytes(8)).'.tmp';
            $export = [
                'schemaVersion' => 1,
                'service' => 'interventions-service',
                'policies' => $policies,
            ];
            $encodedExport = json_encode($export, JSON_PRETTY_PRINT | JSON_UNESCAPED_SLASHES | JSON_THROW_ON_ERROR);
            if (file_put_contents($temporaryPath, $encodedExport, LOCK_EX) === false
                || ! chmod($temporaryPath, 0600) || ! rename($temporaryPath, $filePath)) {
                @unlink($temporaryPath);
                throw new RuntimeException('The export could not be written securely.');
            }
        } catch (\Throwable $exception) {
            $this->error($exception instanceof RuntimeException ? $exception->getMessage() : 'The security policy export failed before completion.');

            return self::FAILURE;
        }

        $this->info(sprintf('Exported %d company policies; source data was left unchanged.', count($policies)));

        return self::SUCCESS;
    }
}
