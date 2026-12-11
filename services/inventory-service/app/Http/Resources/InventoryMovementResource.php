<?php

namespace App\Http\Resources;

use Illuminate\Http\Request;
use Illuminate\Http\Resources\Json\JsonResource;

final class InventoryMovementResource extends JsonResource
{
    public function toArray(Request $request): array
    {
        return [
            'id' => $this->id, 'productId' => $this->product_id, 'type' => $this->type,
            'quantityDeltaUnits' => $this->quantity_delta_units, 'reason' => $this->reason,
            'locationId' => $this->location_id,
            'sourceType' => $this->source_type,
            'sourceId' => $this->source_id,
            'valueDeltaCents' => $this->value_delta_cents,
            'actorSubject' => $this->actor_subject, 'occurredAt' => $this->occurred_at?->toISOString(),
        ];
    }
}
