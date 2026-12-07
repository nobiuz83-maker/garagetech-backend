<?php

namespace App\Models;

use Database\Factories\CompanyMembershipRoleFactory;
use Illuminate\Database\Eloquent\Concerns\HasUuids;
use Illuminate\Database\Eloquent\Factories\HasFactory;
use Illuminate\Database\Eloquent\Model;
use Illuminate\Database\Eloquent\Relations\BelongsTo;

final class CompanyMembershipRole extends Model
{
    /** @use HasFactory<CompanyMembershipRoleFactory> */
    use HasFactory;

    use HasUuids;

    protected $fillable = ['id', 'membership_id', 'role_id', 'revoked_at'];

    public $timestamps = false;

    protected function casts(): array
    {
        return ['revoked_at' => 'immutable_datetime'];
    }

    public function membership(): BelongsTo
    {
        return $this->belongsTo(CompanyMembership::class, 'membership_id');
    }
}
