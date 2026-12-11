<?php

namespace Tests\Unit;

use PHPUnit\Framework\TestCase;

final class LegacyCompanyImportCommandTest extends TestCase
{
    public function test_company_service_permission_catalog_accepts_every_legacy_role_and_permission_identifier(): void
    {
        $permissionConfiguration = require __DIR__.'/../../config/company_permissions.php';
        $permissionIdentifiers = array_keys($permissionConfiguration['permissions']);

        $this->assertNotEmpty($permissionConfiguration['roles']);
        foreach ($permissionConfiguration['roles'] as $roleIdentifier => $permissions) {
            $this->assertNotEmpty($roleIdentifier);
            $this->assertNotEmpty($permissions);
            $this->assertSame([], array_diff($permissions, $permissionIdentifiers));
        }
        foreach ($permissionConfiguration['recent_authentication_permissions'] as $permissionIdentifier) {
            $this->assertContains($permissionIdentifier, $permissionIdentifiers);
        }
    }
}
