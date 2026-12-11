<?php

namespace Tests;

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
            config()->set('remote_auth.'.$setting, $filename);
            config()->set('company_service.'.$setting, $filename);
        }
        config()->set('remote_auth.url', 'https://auth-service:8443');
        config()->set('company_service.url', 'https://company-service:8443');
        config()->set('company_service.service_name', 'clients-service');
        config()->set('company_security.enabled', true);
        if (DB::connection()->getDriverName() === 'sqlite') {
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
        }
        $this->withUnencryptedCookie(config('company_security.session_cookie'), 'opaque-session')
            ->withHeaders([
                'X-Company-ID' => $this->companyTestId,
                'Idempotency-Key' => (string) Str::uuid(),
                'X-XSRF-TOKEN' => 'browser-csrf',
            ]);
    }

    protected function fakeCompanyIdentity(?callable $otherRequest = null): void
    {
        Http::swap(new Factory);
        Http::fake(function (OutgoingRequest $request) use ($otherRequest) {
            if (str_contains($request->url(), '/api/internal/v1/identity/validate')) {
                return Http::response(['subject' => $this->companyTestSubject]);
            }

            if (str_contains($request->url(), '/api/internal/v1/companies/') && str_ends_with(parse_url($request->url(), PHP_URL_PATH) ?: '', '/authorization')) {
                $requestData = $request->data();
                $companyId = $request->header('X-Company-ID')[0] ?? null;

                return Http::response(['data' => [
                    'companyId' => $companyId,
                    'companyStatus' => 'active',
                    'membershipStatus' => 'active',
                    'membershipId' => '11111111-1111-4111-8111-111111111111',
                    'authorized' => true,
                    'permissions' => $requestData['requiredPermissions'] ?? [],
                    'authorizationVersion' => 1,
                ]]);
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
