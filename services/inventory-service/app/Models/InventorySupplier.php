<?php

namespace App\Models;

use Illuminate\Database\Eloquent\Concerns\HasUuids;
use Illuminate\Database\Eloquent\Model;

final class InventorySupplier extends Model
{
    use HasUuids;

    protected $fillable = [
        'id', 'company_id', 'trade_name', 'legal_name', 'account_number', 'contact', 'phone', 'email',
        'website', 'address', 'payment_terms', 'currency', 'notes', 'active', 'version',
    ];

    protected function casts(): array
    {
        return ['address' => 'array', 'active' => 'boolean', 'version' => 'integer'];
    }
}
