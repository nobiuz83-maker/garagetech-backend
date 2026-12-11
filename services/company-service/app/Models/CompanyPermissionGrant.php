<?php

namespace App\Models;

use Database\Factories\CompanyPermissionGrantFactory;
use Illuminate\Database\Eloquent\Concerns\HasUuids;
use Illuminate\Database\Eloquent\Factories\HasFactory;
use Illuminate\Database\Eloquent\Model;
use Illuminate\Database\Eloquent\Relations\BelongsTo;

final class CompanyPermissionGrant extends Model
{
    /** @use HasFactory<CompanyPermissionGrantFactory> */
    use HasFactory;

    use HasUuids;

    protected $fillable = ['id', 'membership_id', 'permission', 'revoked_at'];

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
