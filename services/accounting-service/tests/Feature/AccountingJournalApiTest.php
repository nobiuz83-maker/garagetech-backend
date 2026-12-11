<?php

namespace Tests\Feature;

use Illuminate\Http\Client\Request as OutgoingRequest;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Http;
use Illuminate\Support\Str;
use Tests\TestCase;

final class AccountingJournalApiTest extends TestCase
{
    private string $companyId;

    private string $keyFile;

    protected function setUp(): void
    {
        parent::setUp();
        config()->set('database.default', 'sqlite');
        config()->set('database.connections.sqlite.database', ':memory:');
        config()->set('database.connections.sqlite.url', null);
        DB::purge('sqlite');
        $this->artisan('migrate', ['--force' => true])->assertSuccessful();
        $this->companyId = (string) Str::uuid();
        DB::table('company_subjects')->insert(['company_id' => $this->companyId, 'status' => 'active', 'directory_version' => 1]);
        $this->keyFile = tempnam(sys_get_temp_dir(), 'accounting-auth-');
        file_put_contents($this->keyFile, str_repeat('k', 48));
        $serviceName = (string) config('company_security.service_name');
        config()->set('company_security.enabled', true);
        config()->set('company_security.auth_url', 'https://auth-service:8443');
        foreach (['ca_certificate_file', 'client_certificate_file', 'client_key_file', 'signing_key_file'] as $setting) {
            config()->set('company_security.'.$setting, $this->keyFile);
            config()->set('remote_auth.'.$setting, $this->keyFile);
            config()->set('company_service.'.$setting, $this->keyFile);
        }
        config()->set('remote_auth.url', 'https://auth-service:8443');
        config()->set('remote_auth.service_name', $serviceName);
        config()->set('company_service.url', 'https://company-service:8443');
        config()->set('company_service.service_name', $serviceName);
        Http::preventStrayRequests();
        Http::fake(fn (OutgoingRequest $request) => $this->companyIdentityResponse($request));
        $this->withHeaders(['X-Company-ID' => $this->companyId, 'X-Request-ID' => (string) Str::uuid()])->withCredentials();
    }

    protected function tearDown(): void
    {
        unlink($this->keyFile);
        parent::tearDown();
    }

    public function test_journal_entries_are_balanced_company_scoped_and_idempotent(): void
    {
        $this->withUnencryptedCookie('vicartech-auth-session', 'opaque')
            ->getJson('/api/v1/accounting/journal')->assertOk()
            ->assertJsonCount(29, 'accounts')->assertJsonCount(0, 'data');

        $entryId = (string) Str::uuid();
        $payload = $this->journalEntryPayload($entryId);
        $this->withHeaders(['X-XSRF-TOKEN' => 'csrf', 'Idempotency-Key' => 'accounting-journal-post-0001'])
            ->withUnencryptedCookie('vicartech-auth-session', 'opaque')
            ->postJson('/api/v1/accounting/journal', $payload)
            ->assertCreated()->assertJsonPath('data.id', $entryId)->assertJsonPath('data.actor', '17')
            ->assertJsonCount(2, 'data.lines');
        $this->postJson('/api/v1/accounting/journal', $payload)
            ->assertCreated()->assertJsonPath('data.id', $entryId);
        $this->assertDatabaseCount('accounting_journal_entries', 1);
        $this->assertDatabaseCount('accounting_journal_lines', 2);
        $this->assertDatabaseCount('accounting_accounts', 29);

        $otherCompanyId = (string) Str::uuid();
        DB::table('accounting_journal_entries')->insert([
            'company_id' => $otherCompanyId, 'id' => (string) Str::uuid(), 'entry_date' => '2026-12-10',
            'reference' => 'PRIVATE-1', 'description' => 'Other company entry', 'source' => 'manual',
            'actor_subject' => '18', 'reversal_of' => null, 'created_at' => now(),
        ]);
        $this->getJson('/api/v1/accounting/journal')->assertOk()->assertJsonCount(1, 'data')
            ->assertJsonPath('data.0.id', $entryId);
    }

    public function test_unbalanced_or_unknown_journal_payloads_are_rejected(): void
    {
        $entryId = (string) Str::uuid();
        $unbalancedPayload = $this->journalEntryPayload($entryId);
        $unbalancedPayload['lines'][1]['creditCents'] = 12000;
        $this->withUnencryptedCookie('vicartech-auth-session', 'opaque')
            ->withHeaders(['X-XSRF-TOKEN' => 'csrf', 'Idempotency-Key' => 'accounting-journal-invalid-001'])
            ->postJson('/api/v1/accounting/journal', $unbalancedPayload)->assertUnprocessable();

        $unknownPayload = [...$this->journalEntryPayload((string) Str::uuid()), 'actor' => 'spoofed'];
        $this->withHeader('Idempotency-Key', 'accounting-journal-unknown-001')
            ->postJson('/api/v1/accounting/journal', $unknownPayload)->assertUnprocessable();
        $this->assertDatabaseCount('accounting_journal_entries', 0);
    }

    public function test_closed_periods_reject_entries_and_overlapping_closures(): void
    {
        $periodId = (string) Str::uuid();
        $this->withUnencryptedCookie('vicartech-auth-session', 'opaque')
            ->withHeaders(['X-XSRF-TOKEN' => 'csrf', 'Idempotency-Key' => 'accounting-close-period-0001'])
            ->postJson('/api/v1/accounting/periods', ['id' => $periodId, 'start' => '2026-12-01', 'end' => '2026-12-31'])
            ->assertCreated()->assertJsonPath('data.id', $periodId);

        $this->withHeader('Idempotency-Key', 'accounting-close-period-overlap-1')
            ->postJson('/api/v1/accounting/periods', [
                'id' => (string) Str::uuid(), 'start' => '2026-12-15', 'end' => '2027-01-15',
            ])->assertStatus(409);

        $this->withHeader('Idempotency-Key', 'accounting-entry-in-closed-period-01')
            ->postJson('/api/v1/accounting/journal', $this->journalEntryPayload((string) Str::uuid()))
            ->assertStatus(409);
        $this->assertDatabaseCount('accounting_journal_entries', 0);
        $this->assertDatabaseCount('accounting_periods', 1);
    }

    public function test_expense_draft_posting_and_partial_bill_payment_are_atomic_and_company_scoped(): void
    {
        $this->withUnencryptedCookie('vicartech-auth-session', 'opaque')
            ->withHeaders(['X-XSRF-TOKEN' => 'csrf', 'Idempotency-Key' => 'accounting-tax-policy-save-001'])
            ->putJson('/api/v1/accounting/tax-policy', [
                'gstRegistered' => true, 'gstEffectiveDate' => null, 'qstRegistered' => true, 'qstEffectiveDate' => null,
                'taxFrequency' => 'quarterly', 'thresholdCents' => 3000000, 'thresholdExcludedInvoiceIds' => [], 'version' => 0,
            ])->assertOk()->assertJsonPath('data.version', 1);

        $billId = (string) Str::uuid();
        $billPayload = $this->accountingBillPayload($billId);
        $this->withHeader('Idempotency-Key', 'accounting-bill-save-operation-01')
            ->postJson('/api/v1/accounting/bills', $billPayload)->assertCreated()
            ->assertJsonPath('data.status', 'draft');

        $this->withHeader('Idempotency-Key', 'accounting-bill-post-operation-01')
            ->postJson('/api/v1/accounting/bills/'.$billId.'/post')->assertOk()
            ->assertJsonPath('data.status', 'posted')->assertJsonPath('data.postedTaxStatus.gstCreditCents', 500);
        $this->postJson('/api/v1/accounting/bills/'.$billId.'/post')->assertOk()->assertJsonPath('data.status', 'posted');

        $paymentId = (string) Str::uuid();
        $paymentPayload = ['id' => $paymentId, 'date' => '2026-12-11', 'amountCents' => 5000, 'accountId' => 'bank',
            'method' => 'bank', 'reference' => 'SYNTHETIC-EXPENSE-PAYMENT', 'notes' => 'Test partial payment'];
        $this->withHeader('Idempotency-Key', 'accounting-bill-payment-operation-01')
            ->postJson('/api/v1/accounting/bills/'.$billId.'/payments', $paymentPayload)
            ->assertCreated()->assertJsonPath('data.id', $paymentId);
        $this->postJson('/api/v1/accounting/bills/'.$billId.'/payments', $paymentPayload)
            ->assertCreated()->assertJsonPath('data.id', $paymentId);
        $overpaymentPayload = [...$paymentPayload, 'id' => (string) Str::uuid(), 'amountCents' => 7000,
            'reference' => 'SYNTHETIC-EXPENSE-OVERPAYMENT'];
        $this->withHeader('Idempotency-Key', 'accounting-bill-overpayment-operation-01')
            ->postJson('/api/v1/accounting/bills/'.$billId.'/payments', $overpaymentPayload)->assertStatus(409);

        $this->assertDatabaseCount('accounting_bills', 1);
        $this->assertDatabaseCount('accounting_bill_payments', 1);
        $this->assertDatabaseCount('accounting_journal_entries', 2);
        $this->assertDatabaseCount('accounting_journal_lines', 6);

        $this->getJson('/api/v1/accounting/bills')->assertOk()
            ->assertJsonPath('bills.0.id', $billId)->assertJsonPath('payments.0.amountCents', 5000);

        $otherCompanyId = (string) Str::uuid();
        $this->withHeader('X-Company-ID', $otherCompanyId)->getJson('/api/v1/accounting/bills')->assertOk()
            ->assertJsonCount(0, 'bills')->assertJsonCount(0, 'payments');
    }

    public function test_bill_rejects_unverified_inventory_links(): void
    {
        $billId = (string) Str::uuid();
        $payload = $this->accountingBillPayload($billId);
        $payload['purchaseId'] = (string) Str::uuid();
        $this->withUnencryptedCookie('vicartech-auth-session', 'opaque')
            ->withHeaders(['X-XSRF-TOKEN' => 'csrf', 'Idempotency-Key' => 'accounting-bill-linked-operation-01'])
            ->postJson('/api/v1/accounting/bills', $payload)->assertUnprocessable();
        $this->assertDatabaseCount('accounting_bills', 0);
    }

    /**
     * @return array<string, mixed>
     */
    private function journalEntryPayload(string $entryId): array
    {
        return [
            'id' => $entryId,
            'date' => '2026-12-10',
            'reference' => 'SYNTHETIC-'.$entryId,
            'description' => 'Synthetic test journal entry',
            'source' => 'manual',
            'lines' => [
                ['accountId' => 'bank', 'debitCents' => 12500, 'creditCents' => 0],
                ['accountId' => 'otherRevenue', 'debitCents' => 0, 'creditCents' => 12500],
            ],
        ];
    }

    /** @return array<string, mixed> */
    private function accountingBillPayload(string $billId): array
    {
        return [
            'id' => $billId, 'kind' => 'expense', 'date' => '2026-12-10', 'documentDate' => '2026-12-10', 'dueDate' => '2026-12-20',
            'supplierId' => null, 'number' => 'SYNTHETIC-EXPENSE-1', 'description' => 'Synthetic office supplies',
            'categoryId' => 'supplies', 'classification' => 'current', 'netCents' => 10000, 'gstCents' => 500,
            'qstCents' => 998, 'otherTaxCents' => 0, 'businessPercent' => 100, 'gstEligiblePercent' => 100,
            'qstEligiblePercent' => 100, 'eligibilityReason' => 'Business purchase', 'evidenceReference' => 'SYNTHETIC-RECEIPT-1',
            'purchaseId' => null, 'receiptId' => null, 'notes' => '',
        ];
    }

    private function companyIdentityResponse(OutgoingRequest $request): mixed
    {
        $requestPath = parse_url($request->url(), PHP_URL_PATH) ?: '';
        if (str_ends_with($requestPath, '/api/internal/v1/identity/validate')) {
            return Http::response(['subject' => '17']);
        }
        if (str_ends_with($requestPath, '/authorization')) {
            return Http::response(['data' => [
                'companyId' => $request->header('X-Company-ID')[0] ?? null,
                'companyStatus' => 'active',
                'membershipStatus' => 'active',
                'membershipId' => '11111111-1111-4111-8111-111111111111',
                'authorizationVersion' => 1,
                'permissions' => $request->data()['requiredPermissions'] ?? [],
                'authorizationPolicy' => ['version' => 1, 'distinctAuthorPermissions' => []],
                'authorized' => true,
            ]]);
        }

        return null;
    }
}
