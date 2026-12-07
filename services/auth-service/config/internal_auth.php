<?php

return [
    'clock_skew_seconds' => 30,
    'require_mtls' => true,
    'nonce_lifetime_seconds' => 90,
    'permissions' => [
        'clients.read',
        'clients.write',
        'appointments.read',
        'appointments.write',
    ],
    'identity_callers' => [
        'company-service', 'clients-service', 'appointments-service', 'interventions-service',
        'inventory-service', 'billing-service', 'accounting-service',
    ],
    'callers' => [
        'company-service' => [
            'key_file' => env('INTERNAL_AUTH_COMPANY_KEY_FILE'),
            'permissions' => [],
        ],
        'clients-service' => [
            'key_file' => env('INTERNAL_AUTH_CLIENTS_KEY_FILE'),
            'permissions' => ['clients.read', 'clients.write'],
        ],
        'appointments-service' => [
            'key_file' => env('INTERNAL_AUTH_APPOINTMENTS_KEY_FILE'),
            'permissions' => ['appointments.read', 'appointments.write'],
        ],
        'interventions-service' => ['key_file' => env('INTERNAL_AUTH_V2_INTERVENTIONS_KEY_FILE'), 'permissions' => []],
        'inventory-service' => ['key_file' => env('INTERNAL_AUTH_V2_INVENTORY_KEY_FILE'), 'permissions' => []],
        'billing-service' => ['key_file' => env('INTERNAL_AUTH_V2_BILLING_KEY_FILE'), 'permissions' => []],
        'accounting-service' => ['key_file' => env('INTERNAL_AUTH_V2_ACCOUNTING_KEY_FILE'), 'permissions' => []],
    ],
];
