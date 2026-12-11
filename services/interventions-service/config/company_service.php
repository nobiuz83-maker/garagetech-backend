<?php

return [
    'url' => env('COMPANY_SERVICE_URL'),
    'service_name' => 'interventions-service',
    'ca_certificate_file' => env('COMPANY_CA_CERTIFICATE_FILE'),
    'client_certificate_file' => env('COMPANY_CLIENT_CERTIFICATE_FILE'),
    'client_key_file' => env('COMPANY_CLIENT_KEY_FILE'),
    'signing_key_file' => env('COMPANY_SIGNING_KEY_FILE'),
    'connect_timeout_seconds' => (float) env('COMPANY_CONNECT_TIMEOUT_SECONDS', 0.5),
    'timeout_seconds' => (float) env('COMPANY_TIMEOUT_SECONDS', 2),
];
