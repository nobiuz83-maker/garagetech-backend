<?php

return [
    'service_name' => 'company-service',
    'enabled' => true,
    'clock_skew_seconds' => (int) env('INTERNAL_V2_CLOCK_SKEW_SECONDS', 30),
    'nonce_seconds' => (int) env('INTERNAL_V2_NONCE_SECONDS', 90),
    'absolute_session_seconds' => (int) env('COMPANY_ABSOLUTE_SESSION_SECONDS', 43200),
    'recent_authentication_seconds' => (int) env('COMPANY_RECENT_AUTHENTICATION_SECONDS', 300),
    'callers' => [
        'clients-service' => ['key_file' => env('INTERNAL_AUTH_V2_CLIENTS_KEY_FILE'), 'capabilities' => ['company.authorize']],
        'appointments-service' => ['key_file' => env('INTERNAL_AUTH_V2_APPOINTMENTS_KEY_FILE'), 'capabilities' => ['company.authorize']],
        'interventions-service' => ['key_file' => env('INTERNAL_AUTH_V2_INTERVENTIONS_KEY_FILE'), 'capabilities' => ['company.authorize']],
        'inventory-service' => ['key_file' => env('INTERNAL_AUTH_V2_INVENTORY_KEY_FILE'), 'capabilities' => ['company.authorize']],
        'billing-service' => ['key_file' => env('INTERNAL_AUTH_V2_BILLING_KEY_FILE'), 'capabilities' => ['company.authorize']],
        'accounting-service' => ['key_file' => env('INTERNAL_AUTH_V2_ACCOUNTING_KEY_FILE'), 'capabilities' => ['company.authorize']],
    ],
];
