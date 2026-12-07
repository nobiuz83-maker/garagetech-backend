<?php

return [
    'clock_skew_seconds' => 30,
    'require_mtls' => true,
    'nonce_lifetime_seconds' => 90,
    'permissions' => [
        'companies.read',
        'companies.write',
        'members.read',
        'members.write',
    ],
    'callers' => [
        'clients-service' => ['key_file' => env('INTERNAL_AUTH_CLIENTS_KEY_FILE')],
        'appointments-service' => ['key_file' => env('INTERNAL_AUTH_APPOINTMENTS_KEY_FILE')],
        'interventions-service' => ['key_file' => env('INTERNAL_AUTH_INTERVENTIONS_KEY_FILE')],
        'inventory-service' => ['key_file' => env('INTERNAL_AUTH_INVENTORY_KEY_FILE')],
        'billing-service' => ['key_file' => env('INTERNAL_AUTH_BILLING_KEY_FILE')],
        'accounting-service' => ['key_file' => env('INTERNAL_AUTH_ACCOUNTING_KEY_FILE')],
    ],
];
