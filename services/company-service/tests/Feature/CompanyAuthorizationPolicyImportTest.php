<?php

namespace Tests\Feature;

use App\Models\Company;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\DB;
use Tests\TestCase;

final class CompanyAuthorizationPolicyImportTest extends TestCase
{
    use RefreshDatabase;

    public function test_policy_exports_merge_and_import_idempotently_without_changing_company_ids(): void
    {
        $company = Company::factory()->create();
        $billingExportPath = $this->writePolicyExport('billing-service', $company->id, 'billing.invoices.issue');
        $accountingExportPath = $this->writePolicyExport('accounting-service', $company->id, 'accounting.bills.post');

        try {
            $this->artisan('company:import-authorization-policies', [
                'files' => [$billingExportPath, $accountingExportPath],
            ])->assertSuccessful();
            $this->assertDatabaseMissing('company_authorization_policies', ['company_id' => $company->id]);

            $this->artisan('company:import-authorization-policies', [
                'files' => [$billingExportPath, $accountingExportPath],
                '--apply' => true,
            ])->assertSuccessful();
            $this->artisan('company:import-authorization-policies', [
                'files' => [$billingExportPath, $accountingExportPath],
                '--apply' => true,
            ])->assertSuccessful();

            $this->assertDatabaseHas('companies', ['id' => $company->id]);
            $this->assertDatabaseCount('company_authorization_policies', 1);
            $policy = DB::table('company_authorization_policies')->where('company_id', $company->id)->first();
            $this->assertSame(1, (int) $policy->version);
            $this->assertSame([
                'accounting.bills.post' => true,
                'billing.invoices.issue' => true,
            ], json_decode($policy->data, true, 512, JSON_THROW_ON_ERROR)['distinctAuthorPermissions']);
        } finally {
            unlink($billingExportPath);
            unlink($accountingExportPath);
        }
    }

    public function test_policy_import_rejects_conflicts_without_overwriting_the_central_policy(): void
    {
        $company = Company::factory()->create();
        DB::table('company_authorization_policies')->insert([
            'company_id' => $company->id,
            'version' => 3,
            'data' => json_encode([
                'schemaVersion' => 1,
                'distinctAuthorPermissions' => ['billing.invoices.issue' => false],
            ], JSON_THROW_ON_ERROR),
            'created_at' => now(),
            'updated_at' => now(),
        ]);
        $exportPath = $this->writePolicyExport('billing-service', $company->id, 'billing.invoices.issue');

        try {
            $this->artisan('company:import-authorization-policies', [
                'files' => [$exportPath],
                '--apply' => true,
            ])->assertFailed();

            $policy = DB::table('company_authorization_policies')->where('company_id', $company->id)->first();
            $this->assertSame(3, (int) $policy->version);
            $this->assertSame(
                ['billing.invoices.issue' => false],
                json_decode($policy->data, true, 512, JSON_THROW_ON_ERROR)['distinctAuthorPermissions'],
            );
        } finally {
            unlink($exportPath);
        }
    }

    private function writePolicyExport(string $service, string $companyId, string $permission): string
    {
        $filePath = tempnam(sys_get_temp_dir(), 'company-policy-import-');
        file_put_contents($filePath, json_encode([
            'schemaVersion' => 1,
            'service' => $service,
            'policies' => [[
                'company_id' => $companyId,
                'version' => 7,
                'data' => [
                    'schemaVersion' => 1,
                    'distinctAuthorPermissions' => [$permission => true],
                ],
            ]],
        ], JSON_THROW_ON_ERROR));
        chmod($filePath, 0600);

        return $filePath;
    }
}
