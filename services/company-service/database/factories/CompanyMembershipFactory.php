<?php

namespace Database\Factories;

use App\Models\Company;
use App\Models\CompanyMembership;
use Illuminate\Database\Eloquent\Factories\Factory;
use Illuminate\Support\Str;

/** @extends Factory<CompanyMembership> */
final class CompanyMembershipFactory extends Factory
{
    protected $model = CompanyMembership::class;

    public function definition(): array
    {
        return [
            'id' => (string) Str::uuid(),
            'company_id' => Company::factory(),
            'user_id' => fake()->unique()->numberBetween(1, 1_000_000),
            'status' => 'active',
        ];
    }
}
