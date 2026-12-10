<?php

namespace App\Models;

use Illuminate\Database\Eloquent\Concerns\HasUuids;
use Illuminate\Database\Eloquent\Model;

final class InventoryPurchaseReceiptLine extends Model
{
    use HasUuids;

    public $timestamps = false;

    protected $fillable = [
        'id', 'company_id', 'receipt_id', 'purchase_order_line_id', 'quantity_units',
        'unit_cost_cents', 'allocated_shipping_cents',
    ];

    protected function casts(): array
    {
        return [
            'quantity_units' => 'integer',
            'unit_cost_cents' => 'integer',
            'allocated_shipping_cents' => 'integer',
        ];
    }
}
