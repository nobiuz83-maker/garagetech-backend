<?php

namespace Database\Factories;

use App\Models\Company;
use App\Models\Establishment;
use Illuminate\Database\Eloquent\Factories\Factory;
use Illuminate\Support\Str;

/** @extends Factory<Establishment> */
final class EstablishmentFactory extends Factory
{
    protected $model = Establishment::class;

    public function definition(): array
    {
        return [
            'id' => (string) Str::uuid(),
            'company_id' => Company::factory(),
            'display_name' => fake()->company().' Branch',
            'status' => 'active',
            'data' => ['schemaVersion' => 1],
        ];
    }
}
