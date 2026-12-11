<?php

namespace Tests\Unit;

use Tests\TestCase;

class SecurityContractTest extends TestCase
{
    public function test_remote_auth_uses_the_shared_auth_session_cookie_setting(): void
    {
        $environmentVariable = 'AUTH_SESSION_COOKIE_NAME';
        $previousValue = $_ENV[$environmentVariable] ?? null;
        $previousServerValue = $_SERVER[$environmentVariable] ?? null;
        $previousProcessValue = getenv($environmentVariable);
        $_ENV[$environmentVariable] = 'vicartech-local-test-auth-session';
        $_SERVER[$environmentVariable] = 'vicartech-local-test-auth-session';
        putenv($environmentVariable.'=vicartech-local-test-auth-session');

        try {
            $remoteAuthConfiguration = require config_path('remote_auth.php');
        } finally {
            if ($previousValue === null) {
                unset($_ENV[$environmentVariable]);
            } else {
                $_ENV[$environmentVariable] = $previousValue;
            }
            if ($previousServerValue === null) {
                unset($_SERVER[$environmentVariable]);
            } else {
                $_SERVER[$environmentVariable] = $previousServerValue;
            }
            if ($previousProcessValue === false) {
                putenv($environmentVariable);
            } else {
                putenv($environmentVariable.'='.$previousProcessValue);
            }
        }

        $this->assertSame('vicartech-local-test-auth-session', $remoteAuthConfiguration['session_cookie']);
    }

    public function test_role_templates_keep_financial_and_governance_boundaries_explicit(): void
    {
        $permissions = config('company_permissions.permissions');
        $roles = config('company_permissions.roles');
        $this->assertCount(65, $permissions);
        $this->assertSame(['owner', 'administrator', 'service_advisor', 'technician', 'inventory_manager', 'accountant', 'auditor'], array_keys($roles));
        $this->assertEqualsCanonicalizing(array_keys($permissions), $roles['owner']);
        foreach (['billing.credit_notes.issue', 'billing.refunds.record', 'identity.owners.manage'] as $permission) {
            $this->assertNotContains($permission, $roles['administrator']);
            $this->assertNotContains($permission, $roles['service_advisor']);
        }
        foreach ($roles['administrator'] as $permission) {
            $this->assertFalse(str_starts_with($permission, 'accounting.'));
        }
        $this->assertNotContains('inventory.valuation.read', $roles['technician']);
        $this->assertNotContains('identity.roles.assign', $roles['accountant']);
        foreach ($roles['auditor'] as $permission) {
            $this->assertFalse($permissions[$permission]['mutating']);
        }
        foreach ($roles as $grants) {
            foreach ($grants as $permission) {
                $this->assertArrayHasKey($permission, $permissions);
                $this->assertEmpty(array_diff($permissions[$permission]['requires'], $grants));
            }
        }
    }
}
