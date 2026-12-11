<?php

return [
    'clock_skew_seconds' => 30,
    'require_mtls' => true,
    'nonce_lifetime_seconds' => 90,
    'identity_callers' => [
        'company-service', 'clients-service', 'appointments-service', 'interventions-service',
        'inventory-service', 'billing-service', 'accounting-service',
    ],
    'callers' => [
        'company-service' => [
            'key_file' => env('INTERNAL_AUTH_COMPANY_KEY_FILE'),
        ],
        'clients-service' => [
            'key_file' => env('INTERNAL_AUTH_CLIENTS_KEY_FILE'),
        ],
        'appointments-service' => [
            'key_file' => env('INTERNAL_AUTH_APPOINTMENTS_KEY_FILE'),
        ],
        'interventions-service' => ['key_file' => env('INTERNAL_AUTH_V2_INTERVENTIONS_KEY_FILE')],
        'inventory-service' => ['key_file' => env('INTERNAL_AUTH_V2_INVENTORY_KEY_FILE')],
        'billing-service' => ['key_file' => env('INTERNAL_AUTH_V2_BILLING_KEY_FILE')],
        'accounting-service' => ['key_file' => env('INTERNAL_AUTH_V2_ACCOUNTING_KEY_FILE')],
    ],
];
