<?php

namespace App\Http\Controllers\Api;

use App\Auth\CompanyActor;
use App\Auth\SecurityFailure;
use App\Http\Requests\CloseAccountingPeriodRequest;
use App\Http\Requests\PostJournalEntryRequest;
use App\Services\DefaultAccountingChart;
use App\Services\IdempotentAccountingOperation;
use Carbon\Carbon;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\DB;

final class AccountingJournalController
{
    public function index(Request $request, DefaultAccountingChart $chart): JsonResponse
    {
        /** @var CompanyActor $actor */
        $actor = $request->user();
        $page = $request->validate(['page' => ['sometimes', 'integer', 'min:1']])['page'] ?? 1;
        $entries = DB::table('accounting_journal_entries')
            ->where('company_id', $actor->companyId)
            ->orderByDesc('entry_date')->orderByDesc('id')->paginate(50, ['*'], 'page', $page);
        $entryIds = $entries->getCollection()->pluck('id')->all();
        $lines = DB::table('accounting_journal_lines')
            ->where('company_id', $actor->companyId)
            ->whereIn('entry_id', $entryIds)
            ->orderBy('line_number')->get()->groupBy('entry_id');

        return response()->json([
            'data' => $entries->getCollection()->map(fn (object $entry): array => $this->entryResource($entry, $lines->get($entry->id, collect())->all()))->all(),
            'accounts' => $chart->accountsForCompany($actor),
            'periods' => DB::table('accounting_periods')->where('company_id', $actor->companyId)
                ->orderBy('start_date')->get()->map(fn (object $period): array => $this->periodResource($period))->all(),
            'meta' => ['currentPage' => $entries->currentPage(), 'lastPage' => $entries->lastPage(), 'total' => $entries->total()],
        ]);
    }

    public function store(PostJournalEntryRequest $request, DefaultAccountingChart $chart, IdempotentAccountingOperation $idempotency): JsonResponse
    {
        /** @var CompanyActor $actor */
        $actor = $request->user();
        $input = $request->validated();
        $result = $idempotency->execute($actor, 'journal.post', $request->header('Idempotency-Key'), $request->getContent(), function () use ($actor, $input, $chart): array {
            $this->lockCompanyAccountingData($actor);
            if (DB::table('accounting_journal_entries')->where('company_id', $actor->companyId)
                ->where('source', $input['source'])->where('reference', $input['reference'])->exists()) {
                throw new SecurityFailure('ACCOUNTING_REFERENCE_CONFLICT', 409);
            }
            if (DB::table('accounting_journal_entries')->where('company_id', $actor->companyId)->where('id', $input['id'])->exists()) {
                throw new SecurityFailure('RESOURCE_CONFLICT', 409);
            }
            if (DB::table('accounting_periods')->where('company_id', $actor->companyId)
                ->where('start_date', '<=', $input['date'])->where('end_date', '>=', $input['date'])->exists()) {
                throw new SecurityFailure('ACCOUNTING_PERIOD_CLOSED', 409);
            }

            $accounts = collect($chart->ensureForCompany($actor))->keyBy('id');
            foreach ($input['lines'] as $line) {
                if (! isset($accounts[$line['accountId']]) || ! $accounts[$line['accountId']]['active']) {
                    throw new SecurityFailure('ACCOUNTING_ACCOUNT_UNAVAILABLE', 422);
                }
            }

            DB::table('accounting_journal_entries')->insert([
                'company_id' => $actor->companyId,
                'id' => $input['id'],
                'entry_date' => $input['date'],
                'reference' => trim($input['reference']),
                'description' => trim($input['description']),
                'source' => $input['source'],
                'actor_subject' => $actor->subject,
                'reversal_of' => null,
                'created_at' => now(),
            ]);
            $lineRecords = [];
            foreach (array_values($input['lines']) as $lineNumber => $line) {
                $lineRecords[] = [
                    'company_id' => $actor->companyId,
                    'entry_id' => $input['id'],
                    'line_number' => $lineNumber + 1,
                    'account_id' => $line['accountId'],
                    'debit_cents' => $line['debitCents'],
                    'credit_cents' => $line['creditCents'],
                ];
            }
            DB::table('accounting_journal_lines')->insert($lineRecords);

            return $this->entryResource(
                DB::table('accounting_journal_entries')->where('company_id', $actor->companyId)->where('id', $input['id'])->firstOrFail(),
                DB::table('accounting_journal_lines')->where('company_id', $actor->companyId)->where('entry_id', $input['id'])->orderBy('line_number')->get()->all(),
            );
        });

        return response()->json(['data' => $result], 201);
    }

    public function closePeriod(CloseAccountingPeriodRequest $request, IdempotentAccountingOperation $idempotency): JsonResponse
    {
        /** @var CompanyActor $actor */
        $actor = $request->user();
        $input = $request->validated();
        $result = $idempotency->execute($actor, 'period.close', $request->header('Idempotency-Key'), $request->getContent(), function () use ($actor, $input): array {
            $this->lockCompanyAccountingData($actor);
            $existing = DB::table('accounting_periods')->where('company_id', $actor->companyId)->where('id', $input['id'])->first();
            if ($existing !== null) {
                throw new SecurityFailure('RESOURCE_CONFLICT', 409);
            }
            $overlaps = DB::table('accounting_periods')->where('company_id', $actor->companyId)
                ->where('start_date', '<=', $input['end'])->where('end_date', '>=', $input['start'])->exists();
            if ($overlaps) {
                throw new SecurityFailure('ACCOUNTING_PERIOD_OVERLAP', 409);
            }

            $period = [
                'company_id' => $actor->companyId,
                'id' => $input['id'],
                'start_date' => $input['start'],
                'end_date' => $input['end'],
                'closed_at' => now(),
            ];
            DB::table('accounting_periods')->insert($period);

            return $this->periodResource((object) $period);
        });

        return response()->json(['data' => $result], 201);
    }

    /**
     * @param  list<object>  $lines
     * @return array<string, mixed>
     */
    private function entryResource(object $entry, array $lines): array
    {
        return [
            'id' => $entry->id,
            'date' => $entry->entry_date,
            'reference' => $entry->reference,
            'description' => $entry->description,
            'source' => $entry->source,
            'actor' => $entry->actor_subject ?? '',
            'reversalOf' => $entry->reversal_of,
            'createdAt' => Carbon::parse((string) $entry->created_at)->toISOString(),
            'lines' => array_map(fn (object $line): array => [
                'accountId' => $line->account_id,
                'debitCents' => (int) $line->debit_cents,
                'creditCents' => (int) $line->credit_cents,
            ], $lines),
        ];
    }

    /** @return array<string, mixed> */
    private function periodResource(object $period): array
    {
        return ['id' => $period->id, 'start' => $period->start_date, 'end' => $period->end_date,
            'closedAt' => Carbon::parse((string) $period->closed_at)->toISOString()];
    }

    private function lockCompanyAccountingData(CompanyActor $actor): void
    {
        DB::table('accounting_company_locks')->insertOrIgnore(['company_id' => $actor->companyId]);
        DB::table('accounting_company_locks')->where('company_id', $actor->companyId)->lockForUpdate()->first();
    }
}
