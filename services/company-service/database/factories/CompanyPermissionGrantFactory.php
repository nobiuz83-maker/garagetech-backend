<?php

namespace Database\Factories;

use App\Models\CompanyPermissionGrant;
use Illuminate\Database\Eloquent\Factories\Factory;
use Illuminate\Support\Str;

/** @extends Factory<CompanyPermissionGrant> */
final class CompanyPermissionGrantFactory extends Factory
{
    protected $model = CompanyPermissionGrant::class;

    public function definition(): array
    {
        return ['id' => (string) Str::uuid(), 'membership_id' => CompanyMembershipFactory::new(), 'permission' => 'identity.companies.read', 'revoked_at' => null];
    }
}
