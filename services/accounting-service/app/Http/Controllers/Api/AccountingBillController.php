<?php

namespace App\Http\Controllers\Api;

use App\Auth\CompanyActor;
use App\Http\Requests\RecordAccountingBillPaymentRequest;
use App\Http\Requests\SaveAccountingBillRequest;
use App\Http\Requests\SaveAccountingTaxPolicyRequest;
use App\Services\AccountingBillLedger;
use App\Services\IdempotentAccountingOperation;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;

class AccountingBillController
{
    public function index(Request $request, AccountingBillLedger $ledger): JsonResponse
    {
        /** @var CompanyActor $actor */
        $actor = $request->user();

        return response()->json($ledger->snapshot($actor));
    }

    public function store(SaveAccountingBillRequest $request, AccountingBillLedger $ledger, IdempotentAccountingOperation $idempotency): JsonResponse
    {
        /** @var CompanyActor $actor */
        $actor = $request->user();
        $input = $request->validated();
        $result = $idempotency->execute($actor, 'bill.save', $request->header('Idempotency-Key'), $request->getContent(),
            fn (): array => $ledger->saveDraft($actor, $input));

        return response()->json(['data' => $result], 201);
    }

    public function post(Request $request, string $billId, AccountingBillLedger $ledger, IdempotentAccountingOperation $idempotency): JsonResponse
    {
        /** @var CompanyActor $actor */
        $actor = $request->user();
        $result = $idempotency->execute($actor, 'bill.post', $request->header('Idempotency-Key'), $request->getContent().$billId,
            fn (): array => $ledger->postDraft($actor, $billId));

        return response()->json(['data' => $result]);
    }

    public function cancel(Request $request, string $billId, AccountingBillLedger $ledger, IdempotentAccountingOperation $idempotency): JsonResponse
    {
        /** @var CompanyActor $actor */
        $actor = $request->user();
        $result = $idempotency->execute($actor, 'bill.cancel', $request->header('Idempotency-Key'), $request->getContent().$billId,
            fn (): array => $ledger->cancelDraft($actor, $billId));

        return response()->json(['data' => $result]);
    }

    public function payment(RecordAccountingBillPaymentRequest $request, string $billId, AccountingBillLedger $ledger, IdempotentAccountingOperation $idempotency): JsonResponse
    {
        /** @var CompanyActor $actor */
        $actor = $request->user();
        $input = $request->validated();
        $result = $idempotency->execute($actor, 'bill.payment', $request->header('Idempotency-Key'), $request->getContent().$billId,
            fn (): array => $ledger->recordPayment($actor, $billId, $input));

        return response()->json(['data' => $result], 201);
    }

    public function taxPolicy(Request $request, AccountingBillLedger $ledger): JsonResponse
    {
        /** @var CompanyActor $actor */
        $actor = $request->user();

        return response()->json(['data' => $ledger->taxPolicy($actor)]);
    }

    public function saveTaxPolicy(SaveAccountingTaxPolicyRequest $request, AccountingBillLedger $ledger, IdempotentAccountingOperation $idempotency): JsonResponse
    {
        /** @var CompanyActor $actor */
        $actor = $request->user();
        $input = $request->validated();
        $result = $idempotency->execute($actor, 'tax-policy.save', $request->header('Idempotency-Key'), $request->getContent(),
            fn (): array => $ledger->saveTaxPolicy($actor, $input));

        return response()->json(['data' => $result]);
    }
}
