<?php

namespace App\Models;

use Illuminate\Database\Eloquent\Concerns\HasUuids;
use Illuminate\Database\Eloquent\Model;

final class InventoryPurchaseOrderLine extends Model
{
    use HasUuids;

    public $timestamps = false;

    protected $fillable = [
        'id', 'company_id', 'purchase_order_id', 'product_id', 'quantity_units',
        'received_units', 'unit_price_cents', 'discount_cents',
    ];

    protected function casts(): array
    {
        return [
            'quantity_units' => 'integer',
            'received_units' => 'integer',
            'unit_price_cents' => 'integer',
            'discount_cents' => 'integer',
        ];
    }
}
