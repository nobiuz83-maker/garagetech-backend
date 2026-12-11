import pathlib
import re
import unittest


BACKEND_ROOT = pathlib.Path(__file__).resolve().parents[3]
GATEWAY_CONFIGURATION = BACKEND_ROOT / "infrastructure/local-test/nginx/gateway.conf"
COMPANY_VHOST_TEMPLATE = BACKEND_ROOT / "infrastructure/production-lite/nginx/internal-company.conf.template"
CONFIG_INSTALLER = BACKEND_ROOT / "infrastructure/local-test/scripts/install-configs.sh"
NGINX_SYNTAX_VALIDATOR = BACKEND_ROOT / "infrastructure/local-test/scripts/validate-nginx-1.18-syntax.sh"


class GatewayStaticProxyRegressionTest(unittest.TestCase):
    def test_company_authorization_route_allows_only_declared_consumer_post_mtls(self):
        company_template = COMPANY_VHOST_TEMPLATE.read_text(encoding="utf-8")
        installer = CONFIG_INSTALLER.read_text(encoding="utf-8")
        syntax_validator = NGINX_SYNTAX_VALIDATOR.read_text(encoding="utf-8")

        self.assertIn("location ~ ^/api/internal/v1/companies/", company_template)
        self.assertIn("/authorization$ {", company_template)
        self.assertIn('if ($request_method != POST) { return 403; }', company_template)
        self.assertIn(
            'if ($ssl_client_s_dn_cn !~ "^(clients-service|appointments-service|interventions-service|inventory-service|billing-service|accounting-service)$") { return 403; }',
            company_template,
        )
        self.assertIn('if ($ssl_client_s_dn_cn != "gateway") { return 403; }', company_template)
        self.assertIn("internal-company.conf.template", installer)
        self.assertIn("internal-company.conf.template", syntax_validator)

    def test_all_microservices_use_static_proxy_pass_without_dynamic_dns(self):
        gateway_configuration = GATEWAY_CONFIGURATION.read_text(encoding="utf-8")
        expected_services = (
            "auth",
            "clients",
            "appointments",
            "interventions",
            "inventory",
            "billing",
            "accounting",
            "company",
        )

        self.assertNotRegex(gateway_configuration, r"^\s*resolver\s+", re.MULTILINE)
        proxy_pass_directives = re.findall(
            r"^\s*proxy_pass\s+(https://[^\s;]+);\s*$",
            gateway_configuration,
            re.MULTILINE,
        )
        self.assertEqual(
            proxy_pass_directives,
            [f"https://{service}-service.internal:8444" for service in expected_services],
        )
        self.assertNotIn("$request_uri", gateway_configuration)

    def test_static_proxying_preserves_uri_and_gateway_security_headers(self):
        gateway_configuration = GATEWAY_CONFIGURATION.read_text(encoding="utf-8")

        self.assertIn("location ~ ^/", gateway_configuration)
        self.assertIn("proxy_set_header Host auth-service.internal;", gateway_configuration)
        self.assertIn("proxy_set_header X-XSRF-TOKEN $http_x_xsrf_token;", gateway_configuration)
        self.assertIn("proxy_ssl_verify on;", gateway_configuration)
        self.assertIn("proxy_ssl_trusted_certificate /etc/vicartech-local-test/pki/ca.crt;", gateway_configuration)
        self.assertIn("proxy_ssl_certificate /etc/vicartech-local-test/pki/gateway/client.crt;", gateway_configuration)
        self.assertIn("proxy_ssl_certificate_key /etc/vicartech-local-test/pki/gateway/client.key;", gateway_configuration)
        self.assertIn("proxy_ssl_server_name on;", gateway_configuration)

        for service_name in (
            "auth",
            "clients",
            "appointments",
            "interventions",
            "inventory",
            "billing",
            "accounting",
            "company",
        ):
            with self.subTest(service=service_name):
                service_host = f"{service_name}-service.internal"
                self.assertIn(f"proxy_set_header Host {service_host};", gateway_configuration)
                self.assertIn(f"proxy_ssl_name {service_host};", gateway_configuration)


if __name__ == "__main__":
    unittest.main()
