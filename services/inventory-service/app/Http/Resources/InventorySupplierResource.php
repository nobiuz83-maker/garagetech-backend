<?php

namespace App\Http\Resources;

use Illuminate\Http\Request;
use Illuminate\Http\Resources\Json\JsonResource;

final class InventorySupplierResource extends JsonResource
{
    public function toArray(Request $request): array
    {
        return [
            'id' => $this->id,
            'tradeName' => $this->trade_name,
            'legalName' => $this->legal_name,
            'accountNumber' => $this->account_number,
            'contact' => $this->contact,
            'phone' => $this->phone,
            'email' => $this->email,
            'website' => $this->website,
            'address' => $this->address,
            'paymentTerms' => $this->payment_terms,
            'currency' => $this->currency,
            'notes' => $this->notes,
            'active' => $this->active,
            'version' => $this->version,
            'createdAt' => $this->created_at?->toISOString(),
            'updatedAt' => $this->updated_at?->toISOString(),
        ];
    }
}
