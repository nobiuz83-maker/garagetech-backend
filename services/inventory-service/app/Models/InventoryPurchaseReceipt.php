<?php

namespace App\Models;

use Illuminate\Database\Eloquent\Concerns\HasUuids;
use Illuminate\Database\Eloquent\Model;
use Illuminate\Database\Eloquent\Relations\HasMany;

final class InventoryPurchaseReceipt extends Model
{
    use HasUuids;

    protected $fillable = [
        'id', 'company_id', 'purchase_order_id', 'location_id', 'reference', 'date',
    ];

    protected function casts(): array
    {
        return ['date' => 'immutable_date'];
    }

    public function lines(): HasMany
    {
        return $this->hasMany(InventoryPurchaseReceiptLine::class, 'receipt_id');
    }
}
