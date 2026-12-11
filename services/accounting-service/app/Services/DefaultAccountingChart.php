<?php

namespace App\Services;

use App\Auth\CompanyActor;
use Illuminate\Support\Facades\DB;

final class DefaultAccountingChart
{
    /**
     * @return list<array{id: string, number: string, name: string, type: string, active: bool}>
     */
    public function ensureForCompany(CompanyActor $actor): array
    {
        $records = array_map(fn (array $account): array => [
            'company_id' => $actor->companyId,
            'account_id' => $account['id'],
            'account_number' => $account['number'],
            'name' => $account['name'],
            'type' => $account['type'],
            'active' => $account['active'],
        ], $this->defaultAccounts());

        DB::table('accounting_accounts')->insertOrIgnore($records);

        return $this->accountsForCompany($actor);
    }

    /** @return list<array{id: string, number: string, name: string, type: string, active: bool}> */
    public function accountsForCompany(CompanyActor $actor): array
    {
        $storedAccounts = DB::table('accounting_accounts')->where('company_id', $actor->companyId)
            ->orderBy('account_number')->get()
            ->map(fn (object $account): array => [
                'id' => $account->account_id,
                'number' => $account->account_number,
                'name' => $account->name,
                'type' => $account->type,
                'active' => (bool) $account->active,
            ])->all();

        return $storedAccounts === [] ? $this->defaultAccounts() : $storedAccounts;
    }

    /**
     * @return list<array{id: string, number: string, name: string, type: string, active: bool}>
     */
    private function defaultAccounts(): array
    {
        $accounts = [
            ['bank', 'asset'], ['cash', 'asset'], ['receivables', 'asset'], ['inventory', 'asset'], ['equipment', 'asset'],
            ['gstRecoverable', 'asset'], ['qstRecoverable', 'asset'], ['payables', 'liability'], ['creditCard', 'liability'],
            ['gstPayable', 'liability'], ['qstPayable', 'liability'], ['capital', 'equity'], ['contributions', 'equity'],
            ['drawings', 'equity'], ['retainedEarnings', 'equity'], ['mechanics', 'revenue'], ['locksmith', 'revenue'],
            ['diagnostics', 'revenue'], ['parts', 'revenue'], ['otherRevenue', 'revenue'], ['costOfParts', 'expense'],
            ['supplies', 'expense'], ['fuel', 'expense'], ['insurance', 'expense'], ['advertising', 'expense'],
            ['telecommunications', 'expense'], ['software', 'expense'], ['bankFees', 'expense'], ['otherExpense', 'expense'],
        ];
        $accountNumbers = ['asset' => 1000, 'liability' => 2000, 'equity' => 3000, 'revenue' => 4000, 'expense' => 5000];
        $records = [];
        foreach ($accounts as [$accountId, $type]) {
            $accountNumbers[$type] += 10;
            $records[] = [
                'id' => $accountId,
                'name' => $accountId,
                'type' => $type,
                'active' => true,
                'number' => (string) $accountNumbers[$type],
            ];
        }

        return array_map(fn (array $account): array => [
            'id' => $account['id'], 'number' => $account['number'], 'name' => $account['name'],
            'type' => $account['type'], 'active' => $account['active'],
        ], $records);
    }
}
