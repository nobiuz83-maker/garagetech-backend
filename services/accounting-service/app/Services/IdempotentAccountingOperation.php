<?php

namespace App\Services;

use App\Auth\CompanyActor;
use App\Auth\SecurityFailure;
use Closure;
use Illuminate\Support\Facades\DB;

final class IdempotentAccountingOperation
{
    /**
     * @param  Closure(): array<string, mixed>  $operation
     * @return array<string, mixed>
     */
    public function execute(CompanyActor $actor, string $operationName, ?string $key, string $requestBody, Closure $operation): array
    {
        if ($key === null || ! preg_match('/^[A-Za-z0-9._:-]{16,128}$/D', $key)
            || ! preg_match('/^[a-z][a-z0-9._-]{0,63}$/D', $operationName)) {
            throw new SecurityFailure('IDEMPOTENCY_KEY_REQUIRED', 400);
        }

        return DB::transaction(function () use ($actor, $operationName, $key, $requestBody, $operation): array {
            $identity = [
                'company_id' => $actor->companyId,
                'actor_subject' => $actor->subject,
                'operation' => $operationName,
                'idempotency_key' => $key,
            ];
            $requestHash = hash('sha256', $requestBody);
            $reservationCreated = DB::table('accounting_idempotency_keys')->insertOrIgnore([
                ...$identity,
                'request_hash' => $requestHash,
                'response' => '{}',
                'created_at' => now(),
            ]) === 1;
            $reservation = DB::table('accounting_idempotency_keys')->where($identity)->lockForUpdate()->first();
            if ($reservation === null || ! hash_equals($reservation->request_hash, $requestHash)) {
                throw new SecurityFailure('IDEMPOTENCY_CONFLICT', 409);
            }
            if (! $reservationCreated) {
                return json_decode($reservation->response, true, 512, JSON_THROW_ON_ERROR);
            }

            $response = $operation();
            DB::table('accounting_idempotency_keys')->where($identity)->update([
                'response' => json_encode($response, JSON_THROW_ON_ERROR),
            ]);

            return $response;
        });
    }
}
