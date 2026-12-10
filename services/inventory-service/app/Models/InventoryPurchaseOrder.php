<?php

namespace App\Models;

use Illuminate\Database\Eloquent\Concerns\HasUuids;
use Illuminate\Database\Eloquent\Model;
use Illuminate\Database\Eloquent\Relations\HasMany;

final class InventoryPurchaseOrder extends Model
{
    use HasUuids;

    protected $fillable = [
        'id', 'company_id', 'supplier_id', 'number', 'date', 'expected_date', 'status',
        'shipping_cents', 'taxes_cents', 'notes', 'acquisition_allocation', 'version',
    ];

    protected function casts(): array
    {
        return [
            'date' => 'immutable_date',
            'expected_date' => 'immutable_date',
            'shipping_cents' => 'integer',
            'taxes_cents' => 'integer',
            'version' => 'integer',
        ];
    }

    public function lines(): HasMany
    {
        return $this->hasMany(InventoryPurchaseOrderLine::class, 'purchase_order_id');
    }

    public function receipts(): HasMany
    {
        return $this->hasMany(InventoryPurchaseReceipt::class, 'purchase_order_id');
    }
}
