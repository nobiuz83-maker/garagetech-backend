<?php

return [
    'url' => env('AUTH_SERVICE_URL'),
    'service_name' => 'appointments-service',
    'session_cookie' => env('AUTH_SESSION_COOKIE_NAME', 'vicartech-auth-session'),
    'ca_certificate_file' => env('AUTH_CA_CERTIFICATE_FILE'),
    'client_certificate_file' => env('AUTH_CLIENT_CERTIFICATE_FILE'),
    'client_key_file' => env('AUTH_CLIENT_KEY_FILE'),
    'signing_key_file' => env('AUTH_SIGNING_KEY_FILE'),
    'permissions' => ['appointments.read', 'appointments.write'],
];
