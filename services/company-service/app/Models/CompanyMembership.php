<?php

namespace App\Models;

use Database\Factories\CompanyMembershipFactory;
use Illuminate\Database\Eloquent\Concerns\HasUuids;
use Illuminate\Database\Eloquent\Factories\HasFactory;
use Illuminate\Database\Eloquent\Model;
use Illuminate\Database\Eloquent\Relations\BelongsTo;
use Illuminate\Database\Eloquent\Relations\HasMany;

final class CompanyMembership extends Model
{
    /** @use HasFactory<CompanyMembershipFactory> */
    use HasFactory;

    use HasUuids;

    protected $fillable = ['id', 'company_id', 'user_id', 'status'];

    public function company(): BelongsTo
    {
        return $this->belongsTo(Company::class);
    }

    public function roles(): HasMany
    {
        return $this->hasMany(CompanyMembershipRole::class, 'membership_id');
    }

    public function permissionGrants(): HasMany
    {
        return $this->hasMany(CompanyPermissionGrant::class, 'membership_id');
    }
}
