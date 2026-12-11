<?php

namespace Database\Factories;

use App\Models\CompanyMembershipRole;
use Illuminate\Database\Eloquent\Factories\Factory;
use Illuminate\Support\Str;

/** @extends Factory<CompanyMembershipRole> */
final class CompanyMembershipRoleFactory extends Factory
{
    protected $model = CompanyMembershipRole::class;

    public function definition(): array
    {
        return ['id' => (string) Str::uuid(), 'membership_id' => CompanyMembershipFactory::new(), 'role_id' => 'owner', 'revoked_at' => null];
    }
}
