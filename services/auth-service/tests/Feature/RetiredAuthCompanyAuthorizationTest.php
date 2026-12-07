<?php

namespace Tests\Feature;

use Tests\TestCase;

final class RetiredAuthCompanyAuthorizationTest extends TestCase
{
    public function test_authservice_does_not_expose_company_membership_authorization_endpoints(): void
    {
        $this->getJson('/api/internal/v1/session/validate?permission=clients.read')->assertNotFound();
        $this->postJson('/api/internal/v1/session/validate?permission=clients.read')->assertNotFound();
        $this->getJson('/api/internal/v2/session/validate')->assertNotFound();
        $this->postJson('/api/internal/v2/session/validate')->assertNotFound();
    }
}
