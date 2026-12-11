<?php

namespace App\Services;

use App\Auth\CompanyActor;
use App\Auth\SecurityFailure;
use Closure;
use Illuminate\Support\Facades\DB;

final class IdempotentBillingOperation
{
    /** @return array<string, mixed>|null */
    public function findCompleted(CompanyActor $actor, string $operationName, string $key, string $body): ?array
    {
        $existing = DB::table('billing_idempotency_keys')->where([
            'company_id' => $actor->companyId, 'actor_subject' => $actor->subject,
            'operation' => $operationName, 'idempotency_key' => $key,
        ])->first();
        if ($existing === null) {
            return null;
        }
        if (! hash_equals($existing->request_hash, hash('sha256', $body))) {
            throw new SecurityFailure('IDEMPOTENCY_CONFLICT', 409);
        }

        return json_decode($existing->response, true, 512, JSON_THROW_ON_ERROR);
    }

    /** @param Closure(): array<string, mixed> $operation
     * @return array<string, mixed>
     */
    public function execute(CompanyActor $actor, string $operationName, string $key, string $body, Closure $operation): array
    {
        return DB::transaction(function () use ($actor, $operationName, $key, $body, $operation): array {
            $identity = ['company_id' => $actor->companyId, 'actor_subject' => $actor->subject, 'operation' => $operationName, 'idempotency_key' => $key];
            $requestHash = hash('sha256', $body);
            $reservationCreated = DB::table('billing_idempotency_keys')->insertOrIgnore([
                ...$identity,
                'request_hash' => $requestHash,
                'response' => '{}',
                'created_at' => now(),
            ]) === 1;
            $reservation = DB::table('billing_idempotency_keys')->where($identity)->lockForUpdate()->first();
            if ($reservation === null || ! hash_equals($reservation->request_hash, $requestHash)) {
                throw new SecurityFailure('IDEMPOTENCY_CONFLICT', 409);
            }
            if (! $reservationCreated) {
                return json_decode($reservation->response, true, 512, JSON_THROW_ON_ERROR);
            }

            $response = $operation();
            DB::table('billing_idempotency_keys')->where($identity)->update(['response' => json_encode($response, JSON_THROW_ON_ERROR)]);

            return $response;
        });
    }
}
