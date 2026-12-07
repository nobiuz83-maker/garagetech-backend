<?php

namespace Tests\Feature;

use Tests\TestCase;

final class RetiredAuthCompanyAuthorizationTest extends TestCase
{
    public function test_authservice_no_longer_exposes_the_legacy_static_permission_probe(): void
    {
        $this->getJson('/api/internal/identity-check')->assertNotFound();
        $this->postJson('/api/internal/identity-check')->assertNotFound();
    }
}
