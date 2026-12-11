<?php

namespace App\Http\Controllers\Api;

use App\Auth\CompanyActor;
use App\Auth\SecurityFailure;
use App\Http\Requests\SaveServiceCatalogOverrideRequest;
use App\Policies\CompanyResourceAccess;
use App\Services\IdempotentInterventionOperation;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\DB;

final class ServiceCatalogController
{
    public function index(Request $request): JsonResponse
    {
        /** @var CompanyActor $actor */
        $actor = $request->user();
        $services = DB::table('company_service_catalog_overrides')
            ->where('company_id', $actor->companyId)
            ->orderBy('service_id')
            ->get()
            ->map(fn (object $service): array => $this->toResource($service))
            ->values();

        return response()->json(['data' => $services]);
    }

    public function save(SaveServiceCatalogOverrideRequest $request, string $service, CompanyResourceAccess $access, IdempotentInterventionOperation $idempotency): JsonResponse
    {
        /** @var CompanyActor $actor */
        $actor = $request->user();
        $input = $request->validated();
        abort_unless($input['serviceId'] === $service, 422, 'SERVICE_ID_MISMATCH');
        $result = $idempotency->execute(
            $actor,
            'catalog.override',
            $request->header('Idempotency-Key'),
            $request->getContent(),
            function () use ($actor, $input, $access): array {
                $existing = DB::table('company_service_catalog_overrides')
                    ->where('company_id', $actor->companyId)
                    ->where('service_id', $input['serviceId'])
                    ->lockForUpdate()
                    ->first();

                if ($existing === null && array_key_exists('version', $input)) {
                    throw new SecurityFailure('VERSION_CONFLICT', 409);
                }
                if ($existing !== null && (! array_key_exists('version', $input) || $existing->version !== $input['version'])) {
                    throw new SecurityFailure('VERSION_CONFLICT', 409);
                }

                $access->authorize($actor, $actor->companyId, 'interventions.catalog.manage');
                $now = now();
                $values = [
                    'code' => $input['code'],
                    'category_id' => $input['categoryId'],
                    'category_ids' => json_encode(array_values(array_unique($input['categoryIds'])), JSON_THROW_ON_ERROR),
                    'name_fr' => $input['nameFr'],
                    'name_en' => $input['nameEn'],
                    'keywords' => json_encode(array_values(array_unique($input['keywords'])), JSON_THROW_ON_ERROR),
                    'active' => $input['active'],
                    'custom' => $input['custom'],
                    'version' => $existing === null ? 1 : $existing->version + 1,
                    'updated_at' => $now,
                ];

                if ($existing === null) {
                    DB::table('company_service_catalog_overrides')->insert([
                        'company_id' => $actor->companyId,
                        'service_id' => $input['serviceId'],
                        ...$values,
                        'created_at' => $now,
                    ]);
                } else {
                    DB::table('company_service_catalog_overrides')
                        ->where('company_id', $actor->companyId)
                        ->where('service_id', $input['serviceId'])
                        ->update($values);
                }

                $saved = DB::table('company_service_catalog_overrides')
                    ->where('company_id', $actor->companyId)
                    ->where('service_id', $input['serviceId'])
                    ->first();

                return $this->toResource($saved);
            },
        );

        return response()->json(['data' => $result]);
    }

    /**
     * @return array<string, mixed>
     */
    private function toResource(object $service): array
    {
        return [
            'id' => $service->service_id,
            'code' => $service->code,
            'categoryId' => $service->category_id,
            'categoryIds' => json_decode($service->category_ids, true, 512, JSON_THROW_ON_ERROR),
            'nameFr' => $service->name_fr,
            'nameEn' => $service->name_en,
            'keywords' => json_decode($service->keywords, true, 512, JSON_THROW_ON_ERROR),
            'active' => (bool) $service->active,
            'custom' => (bool) $service->custom,
            'version' => (int) $service->version,
            'createdAt' => $service->created_at,
        ];
    }
}
