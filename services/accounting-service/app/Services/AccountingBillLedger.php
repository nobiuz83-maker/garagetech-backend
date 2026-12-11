<?php

namespace App\Services;

use App\Auth\CompanyActor;
use App\Auth\SecurityFailure;
use Illuminate\Support\Carbon;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Str;

final class AccountingBillLedger
{
    public function __construct(private readonly DefaultAccountingChart $chart) {}

    /** @return array{accounts: list<array<string, mixed>>, bills: list<array<string, mixed>>, payments: list<array<string, mixed>>, credits: list<array<string, mixed>>, financialAccounts: list<array<string, mixed>>, taxPolicy: array<string, mixed>} */
    public function snapshot(CompanyActor $actor): array
    {
        $this->chart->ensureForCompany($actor);
        $this->ensureDefaultFinancialAccounts($actor);
        $bills = DB::table('accounting_bills')->where('company_id', $actor->companyId)->orderByDesc('bill_date')->orderBy('id')->get();
        $payments = DB::table('accounting_bill_payments')->where('company_id', $actor->companyId)->orderBy('payment_date')->get();
        $credits = DB::table('accounting_bill_credits')->where('company_id', $actor->companyId)->orderBy('credit_date')->get();

        return [
            'accounts' => $this->chart->accountsForCompany($actor),
            'bills' => $bills->map(fn (object $bill): array => $this->billResource($bill))->all(),
            'payments' => $payments->map(fn (object $payment): array => $this->paymentResource($payment))->all(),
            'credits' => $credits->map(fn (object $credit): array => [
                'id' => $credit->id, 'billId' => $credit->bill_id, 'date' => $credit->credit_date, 'reason' => $credit->reason,
            ])->all(),
            'financialAccounts' => DB::table('accounting_financial_accounts')->where('company_id', $actor->companyId)
                ->orderBy('account_id')->get()->map(fn (object $account): array => [
                    'id' => $account->account_id, 'name' => $account->name, 'type' => $account->type,
                    'currency' => 'CAD', 'openingDate' => $account->opening_date,
                    'openingCents' => (int) $account->opening_cents, 'active' => (bool) $account->active,
                ])->all(),
            'taxPolicy' => $this->taxPolicy($actor),
        ];
    }

    /** @param array<string, mixed> $input
     * @return array<string, mixed>
     */
    public function saveDraft(CompanyActor $actor, array $input): array
    {
        return DB::transaction(function () use ($actor, $input): array {
            $this->lockCompany($actor);
            $this->chart->ensureForCompany($actor);
            $existing = DB::table('accounting_bills')->where('company_id', $actor->companyId)->where('id', $input['id'])->first();
            if ($existing !== null && ($existing->status !== 'draft' || ! isset($input['updatedAt'])
                || $input['updatedAt'] !== $this->timestamp($existing->updated_at))) {
                throw new SecurityFailure('RESOURCE_CONFLICT', 409);
            }

            $this->validateBillCategory($actor, $input);
            $this->ensureBillAssociationsAreNotUnverified($input);
            $duplicateNumber = DB::table('accounting_bills')->where('company_id', $actor->companyId)
                ->where('kind', $input['kind'])->where('number', trim($input['number']))
                ->where('status', '!=', 'cancelled')->where('id', '!=', $input['id']);
            $input['supplierId'] === null
                ? $duplicateNumber->whereNull('supplier_id')
                : $duplicateNumber->where('supplier_id', $input['supplierId']);
            if ($duplicateNumber->exists()) {
                throw new SecurityFailure('ACCOUNTING_BILL_NUMBER_CONFLICT', 409);
            }
            $now = now();
            $record = $this->billColumns($actor, $input) + [
                'status' => 'draft', 'posted_gst_registered' => null, 'posted_qst_registered' => null,
                'posted_gst_credit_cents' => null, 'posted_qst_credit_cents' => null,
                'created_at' => $existing?->created_at ?? $now, 'updated_at' => $now,
            ];
            if ($existing === null) {
                DB::table('accounting_bills')->insert($record);
            } else {
                unset($record['created_at']);
                DB::table('accounting_bills')->where('company_id', $actor->companyId)->where('id', $input['id'])->update($record);
            }

            return $this->billResource(DB::table('accounting_bills')->where('company_id', $actor->companyId)->where('id', $input['id'])->firstOrFail());
        });
    }

    /** @return array<string, mixed> */
    public function postDraft(CompanyActor $actor, string $billId): array
    {
        return DB::transaction(function () use ($actor, $billId): array {
            $this->lockCompany($actor);
            $this->chart->ensureForCompany($actor);
            $bill = DB::table('accounting_bills')->where('company_id', $actor->companyId)->where('id', $billId)->lockForUpdate()->first();
            if ($bill === null || $bill->status !== 'draft') {
                throw new SecurityFailure('RESOURCE_CONFLICT', 409);
            }
            $this->validateBillCategory($actor, $this->billInput($bill));
            $taxPolicy = $this->taxPolicy($actor);
            $gstRegistered = $taxPolicy['gstRegistered'] && ($taxPolicy['gstEffectiveDate'] === null || $bill->document_date >= $taxPolicy['gstEffectiveDate']);
            $qstRegistered = $taxPolicy['qstRegistered'] && ($taxPolicy['qstEffectiveDate'] === null || $bill->document_date >= $taxPolicy['qstEffectiveDate']);
            $gstCredit = $this->percentageOf((int) $bill->gst_cents, (float) $bill->gst_eligible_percent);
            $qstCredit = $this->percentageOf((int) $bill->qst_cents, (float) $bill->qst_eligible_percent);
            $total = $this->safeSum([(int) $bill->net_cents, (int) $bill->gst_cents, (int) $bill->qst_cents, (int) $bill->other_tax_cents]);
            $business = $this->percentageOf($total, (float) $bill->business_percent);
            if (($bill->gst_eligible_percent > 0 && ! $gstRegistered)
                || ($bill->qst_eligible_percent > 0 && ! $qstRegistered)
                || ($bill->classification === 'personal' && ($bill->gst_eligible_percent > 0 || $bill->qst_eligible_percent > 0))
                || $gstCredit + $qstCredit > $business
                || (($bill->gst_eligible_percent > 0 || $bill->qst_eligible_percent > 0)
                    && (trim($bill->eligibility_reason) === '' || trim($bill->evidence_reference) === ''))) {
                throw new SecurityFailure('ACCOUNTING_TAX_ELIGIBILITY_INVALID', 422);
            }

            $lines = [
                ['account_id' => $bill->category_id, 'debit_cents' => $business - $gstCredit - $qstCredit, 'credit_cents' => 0],
                ['account_id' => 'drawings', 'debit_cents' => $total - $business, 'credit_cents' => 0],
                ['account_id' => 'gstRecoverable', 'debit_cents' => $gstCredit, 'credit_cents' => 0],
                ['account_id' => 'qstRecoverable', 'debit_cents' => $qstCredit, 'credit_cents' => 0],
                ['account_id' => 'payables', 'debit_cents' => 0, 'credit_cents' => $total],
            ];
            $entryId = (string) Str::uuid();
            $this->insertJournalEntry($actor, $entryId, $bill->bill_date, $billId, $bill->description, 'bill', $lines);
            DB::table('accounting_bills')->where('company_id', $actor->companyId)->where('id', $billId)->update([
                'status' => 'posted', 'posted_gst_registered' => $gstRegistered, 'posted_qst_registered' => $qstRegistered,
                'posted_gst_credit_cents' => $gstCredit, 'posted_qst_credit_cents' => $qstCredit, 'updated_at' => now(),
            ]);

            return $this->billResource(DB::table('accounting_bills')->where('company_id', $actor->companyId)->where('id', $billId)->firstOrFail());
        });
    }

    /** @param array<string, mixed> $input
     * @return array<string, mixed>
     */
    public function recordPayment(CompanyActor $actor, string $billId, array $input): array
    {
        return DB::transaction(function () use ($actor, $billId, $input): array {
            $this->lockCompany($actor);
            $this->chart->ensureForCompany($actor);
            $this->ensureDefaultFinancialAccounts($actor);
            $bill = DB::table('accounting_bills')->where('company_id', $actor->companyId)->where('id', $billId)->lockForUpdate()->first();
            if ($bill === null || $bill->status !== 'posted' || $input['date'] < $bill->bill_date) {
                throw new SecurityFailure('RESOURCE_CONFLICT', 409);
            }
            $account = DB::table('accounting_financial_accounts')->where('company_id', $actor->companyId)
                ->where('account_id', $input['accountId'])->where('active', true)->where('opening_date', '<=', $input['date'])->first();
            if ($account === null) {
                throw new SecurityFailure('ACCOUNTING_FINANCIAL_ACCOUNT_UNAVAILABLE', 422);
            }
            $billTotal = $this->safeSum([(int) $bill->net_cents, (int) $bill->gst_cents, (int) $bill->qst_cents, (int) $bill->other_tax_cents]);
            $paidCents = (int) DB::table('accounting_bill_payments')->where('company_id', $actor->companyId)->where('bill_id', $billId)->sum('amount_cents');
            $isCredited = DB::table('accounting_bill_credits')->where('company_id', $actor->companyId)->where('bill_id', $billId)->exists();
            if ($isCredited || $input['amountCents'] > $billTotal - $paidCents) {
                throw new SecurityFailure('ACCOUNTING_BILL_OVERPAYMENT', 409);
            }
            $paymentId = $input['id'];
            if (DB::table('accounting_bill_payments')->where('company_id', $actor->companyId)->where('id', $paymentId)->exists()
                || DB::table('accounting_bill_payments')->where('company_id', $actor->companyId)->where('reference', $input['reference'])->exists()) {
                throw new SecurityFailure('RESOURCE_CONFLICT', 409);
            }
            $lines = [
                ['account_id' => 'payables', 'debit_cents' => $input['amountCents'], 'credit_cents' => 0],
                ['account_id' => $input['accountId'], 'debit_cents' => 0, 'credit_cents' => $input['amountCents']],
            ];
            $this->insertJournalEntry($actor, $paymentId, $input['date'], $input['reference'], $input['reference'], 'billPayment', $lines);
            DB::table('accounting_bill_payments')->insert([
                'company_id' => $actor->companyId, 'id' => $paymentId, 'bill_id' => $billId,
                'payment_date' => $input['date'], 'amount_cents' => $input['amountCents'], 'account_id' => $input['accountId'],
                'method' => trim($input['method']), 'reference' => trim($input['reference']), 'notes' => trim($input['notes'] ?? ''),
                'actor_subject' => $actor->subject, 'created_at' => now(),
            ]);

            return $this->paymentResource(DB::table('accounting_bill_payments')->where('company_id', $actor->companyId)->where('id', $paymentId)->firstOrFail());
        });
    }

    /** @return array<string, mixed> */
    public function cancelDraft(CompanyActor $actor, string $billId): array
    {
        return DB::transaction(function () use ($actor, $billId): array {
            $this->lockCompany($actor);
            $bill = DB::table('accounting_bills')->where('company_id', $actor->companyId)->where('id', $billId)->lockForUpdate()->first();
            if ($bill === null || $bill->status !== 'draft') {
                throw new SecurityFailure('RESOURCE_CONFLICT', 409);
            }
            DB::table('accounting_bills')->where('company_id', $actor->companyId)->where('id', $billId)
                ->update(['status' => 'cancelled', 'updated_at' => now()]);

            return $this->billResource(DB::table('accounting_bills')->where('company_id', $actor->companyId)->where('id', $billId)->firstOrFail());
        });
    }

    /** @return array<string, mixed> */
    public function taxPolicy(CompanyActor $actor): array
    {
        $policy = DB::table('accounting_tax_policies')->where('company_id', $actor->companyId)->first();
        if ($policy === null) {
            return ['gstRegistered' => false, 'gstEffectiveDate' => null, 'qstRegistered' => false,
                'qstEffectiveDate' => null, 'taxFrequency' => 'quarterly', 'thresholdCents' => 3000000,
                'thresholdExcludedInvoiceIds' => [], 'version' => 0];
        }

        return ['gstRegistered' => (bool) $policy->gst_registered, 'gstEffectiveDate' => $policy->gst_effective_date,
            'qstRegistered' => (bool) $policy->qst_registered, 'qstEffectiveDate' => $policy->qst_effective_date,
            'taxFrequency' => $policy->tax_frequency, 'thresholdCents' => (int) $policy->threshold_cents,
            'thresholdExcludedInvoiceIds' => json_decode($policy->threshold_excluded_invoice_ids, true, 512, JSON_THROW_ON_ERROR),
            'version' => (int) $policy->version];
    }

    /** @param array<string, mixed> $input
     * @return array<string, mixed>
     */
    public function saveTaxPolicy(CompanyActor $actor, array $input): array
    {
        return DB::transaction(function () use ($actor, $input): array {
            $this->lockCompany($actor);
            $existing = DB::table('accounting_tax_policies')->where('company_id', $actor->companyId)->lockForUpdate()->first();
            $expectedVersion = $existing === null ? 0 : (int) $existing->version;
            if ($input['version'] !== $expectedVersion) {
                throw new SecurityFailure('RESOURCE_CONFLICT', 409);
            }
            DB::table('accounting_tax_policies')->updateOrInsert(['company_id' => $actor->companyId], [
                'gst_registered' => $input['gstRegistered'], 'gst_effective_date' => $input['gstEffectiveDate'],
                'qst_registered' => $input['qstRegistered'], 'qst_effective_date' => $input['qstEffectiveDate'],
                'tax_frequency' => $input['taxFrequency'], 'threshold_cents' => $input['thresholdCents'],
                'threshold_excluded_invoice_ids' => json_encode(array_values(array_unique($input['thresholdExcludedInvoiceIds'])), JSON_THROW_ON_ERROR),
                'version' => $expectedVersion + 1, 'updated_at' => now(),
            ]);

            return $this->taxPolicy($actor);
        });
    }

    /** @param array<string, mixed> $input */
    private function validateBillCategory(CompanyActor $actor, array $input): void
    {
        $account = DB::table('accounting_accounts')->where('company_id', $actor->companyId)->where('account_id', $input['categoryId'])->first();
        $isValid = match ($input['classification']) {
            'inventory' => $input['categoryId'] === 'inventory',
            'capital' => $input['categoryId'] === 'equipment',
            'personal' => $input['categoryId'] === 'drawings',
            default => $account !== null && $account->type === 'expense',
        };
        if (! $isValid || $account === null || ! $account->active) {
            throw new SecurityFailure('ACCOUNTING_CATEGORY_UNAVAILABLE', 422);
        }
    }

    /** @param array<string, mixed> $input */
    private function ensureBillAssociationsAreNotUnverified(array $input): void
    {
        if (($input['purchaseId'] ?? null) !== null || ($input['receiptId'] ?? null) !== null) {
            throw new SecurityFailure('ACCOUNTING_INVENTORY_ASSOCIATION_UNAVAILABLE', 422);
        }
    }

    private function ensureDefaultFinancialAccounts(CompanyActor $actor): void
    {
        foreach ([['bank', 'bank'], ['cash', 'cash'], ['creditCard', 'creditCard']] as [$accountId, $type]) {
            DB::table('accounting_financial_accounts')->insertOrIgnore([
                'company_id' => $actor->companyId, 'account_id' => $accountId, 'name' => $accountId,
                'type' => $type, 'opening_date' => '1900-01-01', 'opening_cents' => 0, 'active' => true,
            ]);
        }
    }

    /** @param array<string, mixed> $input */
    private function billColumns(CompanyActor $actor, array $input): array
    {
        return ['company_id' => $actor->companyId, 'id' => $input['id'], 'kind' => $input['kind'],
            'bill_date' => $input['date'], 'document_date' => $input['documentDate'], 'due_date' => $input['dueDate'],
            'supplier_id' => $input['supplierId'], 'number' => trim($input['number']), 'description' => trim($input['description']),
            'category_id' => $input['categoryId'], 'classification' => $input['classification'],
            'net_cents' => $input['netCents'], 'gst_cents' => $input['gstCents'], 'qst_cents' => $input['qstCents'],
            'other_tax_cents' => $input['otherTaxCents'], 'business_percent' => $input['businessPercent'],
            'gst_eligible_percent' => $input['gstEligiblePercent'], 'qst_eligible_percent' => $input['qstEligiblePercent'],
            'eligibility_reason' => trim($input['eligibilityReason'] ?? ''), 'evidence_reference' => trim($input['evidenceReference'] ?? ''),
            'purchase_id' => $input['purchaseId'] ?? null, 'receipt_id' => $input['receiptId'] ?? null, 'notes' => trim($input['notes'] ?? '')];
    }

    private function insertJournalEntry(CompanyActor $actor, string $id, string $date, string $reference, string $description, string $source, array $lines): void
    {
        if (DB::table('accounting_journal_entries')->where('company_id', $actor->companyId)->where('source', $source)->where('reference', $reference)->exists()) {
            throw new SecurityFailure('ACCOUNTING_REFERENCE_CONFLICT', 409);
        }
        if (DB::table('accounting_periods')->where('company_id', $actor->companyId)->where('start_date', '<=', $date)->where('end_date', '>=', $date)->exists()) {
            throw new SecurityFailure('ACCOUNTING_PERIOD_CLOSED', 409);
        }
        DB::table('accounting_journal_entries')->insert(['company_id' => $actor->companyId, 'id' => $id,
            'entry_date' => $date, 'reference' => $reference, 'description' => $description, 'source' => $source,
            'actor_subject' => $actor->subject, 'reversal_of' => null, 'created_at' => now()]);
        $records = [];
        foreach (array_values(array_filter($lines, fn (array $line): bool => $line['debit_cents'] > 0 || $line['credit_cents'] > 0)) as $lineNumber => $line) {
            $records[] = ['company_id' => $actor->companyId, 'entry_id' => $id, 'line_number' => $lineNumber + 1,
                'account_id' => $line['account_id'], 'debit_cents' => $line['debit_cents'], 'credit_cents' => $line['credit_cents']];
        }
        DB::table('accounting_journal_lines')->insert($records);
    }

    private function lockCompany(CompanyActor $actor): void
    {
        DB::table('accounting_company_locks')->insertOrIgnore(['company_id' => $actor->companyId]);
        DB::table('accounting_company_locks')->where('company_id', $actor->companyId)->lockForUpdate()->first();
    }

    private function percentageOf(int $amount, float $percentage): int
    {
        $basisPoints = (int) round($percentage * 100);
        $whole = intdiv($amount, 10000) * $basisPoints;
        $remainder = intdiv(($amount % 10000) * $basisPoints + 5000, 10000);

        return $this->safeSum([$whole, $remainder]);
    }

    /** @param list<int> $amounts */
    private function safeSum(array $amounts): int
    {
        $total = 0;
        foreach ($amounts as $amount) {
            if ($amount < 0 || $total > 9007199254740991 - $amount) {
                throw new SecurityFailure('ACCOUNTING_AMOUNT_OUT_OF_RANGE', 422);
            }
            $total += $amount;
        }

        return $total;
    }

    /** @return array<string, mixed> */
    private function billResource(object $bill): array
    {
        return ['id' => $bill->id, 'kind' => $bill->kind, 'date' => $bill->bill_date, 'documentDate' => $bill->document_date,
            'dueDate' => $bill->due_date, 'supplierId' => $bill->supplier_id, 'number' => $bill->number,
            'description' => $bill->description, 'categoryId' => $bill->category_id, 'classification' => $bill->classification,
            'netCents' => (int) $bill->net_cents, 'gstCents' => (int) $bill->gst_cents, 'qstCents' => (int) $bill->qst_cents,
            'otherTaxCents' => (int) $bill->other_tax_cents, 'businessPercent' => (float) $bill->business_percent,
            'gstEligiblePercent' => (float) $bill->gst_eligible_percent, 'qstEligiblePercent' => (float) $bill->qst_eligible_percent,
            'eligibilityReason' => $bill->eligibility_reason, 'evidenceReference' => $bill->evidence_reference,
            'purchaseId' => $bill->purchase_id, 'receiptId' => $bill->receipt_id, 'notes' => $bill->notes, 'status' => $bill->status,
            'createdAt' => $this->timestamp($bill->created_at), 'updatedAt' => $this->timestamp($bill->updated_at),
            ...($bill->status === 'posted' ? ['postedTaxStatus' => ['gstRegistered' => (bool) $bill->posted_gst_registered,
                'qstRegistered' => (bool) $bill->posted_qst_registered, 'gstCreditCents' => (int) $bill->posted_gst_credit_cents,
                'qstCreditCents' => (int) $bill->posted_qst_credit_cents]] : [])];
    }

    /** @return array<string, mixed> */
    private function billInput(object $bill): array
    {
        return ['categoryId' => $bill->category_id, 'classification' => $bill->classification];
    }

    /** @return array<string, mixed> */
    private function paymentResource(object $payment): array
    {
        return ['id' => $payment->id, 'billId' => $payment->bill_id, 'date' => $payment->payment_date,
            'amountCents' => (int) $payment->amount_cents, 'accountId' => $payment->account_id,
            'method' => $payment->method, 'reference' => $payment->reference, 'notes' => $payment->notes];
    }

    private function timestamp(string $value): string
    {
        return Carbon::parse($value)->toISOString();
    }
}
