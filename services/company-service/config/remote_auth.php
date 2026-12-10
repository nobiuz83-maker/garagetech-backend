<?php

return [
    'url' => env('AUTH_SERVICE_URL'),
    'session_cookie' => env('AUTH_SESSION_COOKIE_NAME', env('AUTH_SESSION_COOKIE', 'vicartech-auth-session')),
    'ca_certificate_file' => env('AUTH_CA_CERTIFICATE_FILE'),
    'client_certificate_file' => env('AUTH_CLIENT_CERTIFICATE_FILE'),
    'client_key_file' => env('AUTH_CLIENT_KEY_FILE'),
    'signing_key_file' => env('AUTH_SIGNING_KEY_FILE'),
    'identity_callers' => ['company-service'],
    'connect_timeout_seconds' => (float) env('AUTH_CONNECT_TIMEOUT_SECONDS', 0.5),
    'timeout_seconds' => (float) env('AUTH_TIMEOUT_SECONDS', 2),
];
