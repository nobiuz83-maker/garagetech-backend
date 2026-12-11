<?php

namespace App\Services;

use Illuminate\Support\Facades\DB;
use Illuminate\Support\Str;

final class SecurityAudit
{
    /** @param array<string, scalar|null> $details */
    public function record(string $action, string $companyId, ?string $actorUserId, string $requestId, array $details = []): void
    {
        DB::table('company_security_audits')->insert([
            'id' => (string) Str::uuid(),
            'company_id' => $companyId,
            'actor_user_id' => $actorUserId,
            'request_id' => $requestId,
            'action' => $action,
            'details' => json_encode($details, JSON_THROW_ON_ERROR),
            'occurred_at' => now(),
        ]);
    }
}
