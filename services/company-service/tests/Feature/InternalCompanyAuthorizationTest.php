<?php

namespace Tests\Feature;

use App\Models\Company;
use App\Models\CompanyMembership;
use App\Services\CompanyRequestSignature;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Str;
use Illuminate\Testing\TestResponse;
use Tests\TestCase;

final class InternalCompanyAuthorizationTest extends TestCase
{
    use RefreshDatabase;

    private string $signingKeyFile;

    protected function setUp(): void
    {
        parent::setUp();

        $this->signingKeyFile = tempnam(sys_get_temp_dir(), 'company-service-key-');
        file_put_contents($this->signingKeyFile, str_repeat('k', 48));
        config()->set('company_security.callers.clients-service.key_file', $this->signingKeyFile);
    }

    protected function tearDown(): void
    {
        unlink($this->signingKeyFile);

        parent::tearDown();
    }

    public function test_internal_authorization_checks_company_membership_and_permissions_in_one_response(): void
    {
        $company = Company::factory()->create();
        $requestPayload = ['userId' => '17', 'requiredPermissions' => ['clients.read']];
        $unauthorizedResponse = $this->requestAuthorization($company->id, $requestPayload);

        $unauthorizedResponse->assertOk()
            ->assertJsonPath('data.companyId', $company->id)
            ->assertJsonPath('data.companyStatus', 'active')
            ->assertJsonPath('data.membershipStatus', null)
            ->assertJsonPath('data.authorized', false)
            ->assertJsonPath('data.authorizationVersion', 1);

        $membership = CompanyMembership::factory()->create([
            'company_id' => $company->id,
            'user_id' => '17',
            'status' => 'active',
        ]);
        DB::table('company_membership_roles')->insert([
            'id' => (string) Str::uuid(),
            'membership_id' => $membership->id,
            'role_id' => 'owner',
            'revoked_at' => null,
        ]);
        DB::table('company_authorization_policies')->insert([
            'company_id' => $company->id,
            'version' => 4,
            'data' => json_encode([
                'schemaVersion' => 1,
                'distinctAuthorPermissions' => [
                    'clients.write' => true,
                    'billing.invoices.issue' => true,
                ],
            ], JSON_THROW_ON_ERROR),
            'created_at' => now(),
            'updated_at' => now(),
        ]);

        $authorizedResponse = $this->requestAuthorization($company->id, $requestPayload);

        $authorizedResponse->assertOk()
            ->assertJsonPath('data.membershipStatus', 'active')
            ->assertJsonPath('data.membershipId', $membership->id)
            ->assertJsonPath('data.authorized', true);
        $authorizedResponse->assertJsonPath('data.authorizationPolicy.version', 4);
        $this->assertSame(
            ['clients.write' => true],
            $authorizedResponse->json('data.authorizationPolicy.distinctAuthorPermissions'),
        );
        $this->assertContains('clients.read', $authorizedResponse->json('data.permissions'));
    }

    /** @param array{userId: string, requiredPermissions: list<string>} $payload */
    private function requestAuthorization(string $companyId, array $payload): TestResponse
    {
        $requestTarget = '/api/internal/v1/companies/'.$companyId.'/authorization';
        $requestId = (string) Str::uuid();
        $requestBody = json_encode($payload, JSON_THROW_ON_ERROR);
        $requestTimestamp = (string) now()->timestamp;
        $requestNonce = Str::random(32);
        $headers = [
            'Accept' => 'application/json',
            'Content-Type' => 'application/json',
            'X-Internal-Service' => 'clients-service',
            'X-Company-ID' => $companyId,
            'X-Request-ID' => $requestId,
            'X-Internal-Timestamp' => $requestTimestamp,
            'X-Internal-Nonce' => $requestNonce,
        ];
        $headers['X-Internal-Signature'] = hash_hmac(
            'sha256',
            app(CompanyRequestSignature::class)->canonical('POST', $requestTarget, $headers, $requestBody),
            str_repeat('k', 48),
        );

        return $this->withServerVariables([
            'SSL_CLIENT_VERIFY' => 'SUCCESS',
            'SSL_CLIENT_S_DN_CN' => 'clients-service',
        ])->withHeaders($headers)
            ->postJson('https://localhost'.$requestTarget, $payload);
    }
}
