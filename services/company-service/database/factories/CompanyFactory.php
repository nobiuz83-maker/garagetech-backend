<?php

namespace Database\Factories;

use App\Models\Company;
use Illuminate\Database\Eloquent\Factories\Factory;
use Illuminate\Support\Str;

/** @extends Factory<Company> */
final class CompanyFactory extends Factory
{
    protected $model = Company::class;

    public function definition(): array
    {
        return [
            'id' => (string) Str::uuid(),
            'display_name' => fake()->company(),
            'status' => 'active',
            'authorization_version' => 1,
            'data' => ['schemaVersion' => 1],
        ];
    }
}
