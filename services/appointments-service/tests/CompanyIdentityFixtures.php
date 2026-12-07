<?php

namespace Tests;

use GuzzleHttp\Promise\PromiseInterface;
use Illuminate\Http\Client\Factory;
use Illuminate\Http\Client\Request as OutgoingRequest;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Http;
use Illuminate\Support\Str;

trait CompanyIdentityFixtures
{
    private string $companySecurityDirectory;

    protected string $companyTestId;

    protected string $companyTestSubject = '17';

    protected function configureCompanyIdentity(): void
    {
        $this->companyTestId = (string) Str::uuid();
        $this->companySecurityDirectory = sys_get_temp_dir().'/company-identity-'.Str::random(16);
        mkdir($this->companySecurityDirectory);
        foreach (['ca_certificate_file', 'client_certificate_file', 'client_key_file', 'signing_key_file'] as $setting) {
            $filename = $this->companySecurityDirectory.'/'.$setting;
            file_put_contents($filename, str_repeat('k', 48));
            config()->set('company_security.'.$setting, $filename);
            config()->set('remote_auth.'.$setting, $filename);
            config()->set('company_service.'.$setting, $filename);
        }
        config()->set('company_security.enabled', true);
        config()->set('company_security.auth_url', 'https://auth-service:8443');
        config()->set('remote_auth.url', 'https://auth-service:8443');
        config()->set('remote_auth.service_name', (string) config('company_security.service_name'));
        config()->set('company_service.url', 'https://company-service:8443');
        config()->set('company_service.service_name', (string) config('company_security.service_name'));
        DB::table('company_subjects')->insert([
            'company_id' => $this->companyTestId,
            'status' => 'active',
            'directory_version' => 1,
        ]);
        DB::table('company_security_policies')->insert([
            'company_id' => $this->companyTestId,
            'version' => 1,
            'data' => json_encode(['schemaVersion' => 1, 'distinctAuthorPermissions' => []], JSON_THROW_ON_ERROR),
        ]);
        $this->withUnencryptedCookie(config('company_security.session_cookie'), 'opaque-session')
            ->withHeaders([
                'X-Company-ID' => $this->companyTestId,
                'Idempotency-Key' => (string) Str::uuid(),
                'X-XSRF-TOKEN' => 'browser-csrf',
            ]);
    }

    protected function sessionValidationResponse(): PromiseInterface
    {
        return Http::response(['subject' => $this->companyTestSubject]);
    }

    protected function companyAuthorizationResponse(OutgoingRequest $request): PromiseInterface
    {
        return Http::response(['data' => [
            'companyId' => $request->header('X-Company-ID')[0] ?? null,
            'companyStatus' => 'active',
            'membershipStatus' => 'active',
            'membershipId' => '11111111-1111-4111-8111-111111111111',
            'authorizationVersion' => 1,
            'permissions' => $request->data()['requiredPermissions'] ?? [],
            'authorized' => true,
        ]]);
    }

    protected function fakeCompanyIdentity(?callable $otherRequest = null): void
    {
        Http::swap(new Factory);
        Http::fake(function (OutgoingRequest $request) use ($otherRequest) {
            if (str_contains($request->url(), '/api/internal/v1/identity/validate')) {
                return $this->sessionValidationResponse();
            }
            if (str_contains($request->url(), '/api/internal/v1/companies/')) {
                return $this->companyAuthorizationResponse($request);
            }

            return $otherRequest ? $otherRequest($request) : Http::response([], 404);
        });
    }

    protected function cleanupCompanyIdentity(): void
    {
        foreach (glob($this->companySecurityDirectory.'/*') ?: [] as $filename) {
            unlink($filename);
        }
        rmdir($this->companySecurityDirectory);
    }
}
