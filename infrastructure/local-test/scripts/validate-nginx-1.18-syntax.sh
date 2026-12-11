#!/usr/bin/env bash
set -euo pipefail

readonly repository_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
readonly local_test_root="$repository_root/infrastructure/local-test"
readonly production_lite_root="$repository_root/infrastructure/production-lite"
readonly service_names=(auth clients appointments interventions inventory billing accounting company)

fail() {
  printf 'LOCAL-TEST Nginx syntax validation stopped: %s\n' "$1" >&2
  exit 1
}

command -v nginx >/dev/null || fail "Nginx is not installed."
command -v openssl >/dev/null || fail "OpenSSL is not installed."
[[ "$(nginx -v 2>&1)" == *"nginx/1.18."* ]] || fail "This syntax check is specifically for Nginx 1.18.x."

temporary_root="$(mktemp -d "${TMPDIR:-/tmp}/vicartech-local-test-nginx.XXXXXX")"
trap 'rm -rf -- "$temporary_root"' EXIT
install -d -m 0755 "$temporary_root/sites" "$temporary_root/frontend" "$temporary_root/fastcgi" "$temporary_root/logs"
openssl req -x509 -newkey rsa:2048 -nodes -days 1 \
  -subj '/CN=LOCAL-TEST syntax-only certificate' \
  -keyout "$temporary_root/test.key" -out "$temporary_root/test.crt" >/dev/null 2>&1
install -d -m 0755 "$temporary_root/pki"
ln -s "$temporary_root/test.crt" "$temporary_root/pki/ca.crt"
for identity_name in gateway auth-service clients-service appointments-service interventions-service inventory-service billing-service accounting-service company-service; do
  install -d -m 0755 "$temporary_root/pki/$identity_name"
  ln -s "$temporary_root/test.crt" "$temporary_root/pki/$identity_name/server.crt"
  ln -s "$temporary_root/test.key" "$temporary_root/pki/$identity_name/server.key"
  ln -s "$temporary_root/test.crt" "$temporary_root/pki/$identity_name/client.crt"
  ln -s "$temporary_root/test.key" "$temporary_root/pki/$identity_name/client.key"
done
cp "$local_test_root/nginx/gateway.conf" "$temporary_root/sites/00-gateway.conf"
cp "$local_test_root/nginx/fastcgi-laravel.conf" "$temporary_root/fastcgi-laravel.conf"

for service_name in "${service_names[@]}"; do
  case "$service_name" in
    auth) template_name=internal-auth.conf.template ;;
    clients) template_name=internal-clients.conf.template ;;
    appointments) template_name=internal-appointments-review.conf.template ;;
    interventions) template_name=internal-interventions-review.conf.template ;;
    inventory) template_name=internal-inventory-review.conf.template ;;
    billing) template_name=internal-billing-review.conf.template ;;
    accounting) template_name=internal-service.conf.template ;;
    company) template_name=internal-company.conf.template ;;
  esac
  sed \
    -e "s|AUTH_SERVICE_ROOT|$temporary_root/services/auth|g" \
    -e "s|CLIENTS_SERVICE_ROOT|$temporary_root/services/clients|g" \
    -e "s|APPOINTMENTS_SERVICE_ROOT|$temporary_root/services/appointments|g" \
    -e "s|INTERVENTIONS_SERVICE_ROOT|$temporary_root/services/interventions|g" \
    -e "s|INVENTORY_SERVICE_ROOT|$temporary_root/services/inventory|g" \
    -e "s|BILLING_SERVICE_ROOT|$temporary_root/services/billing|g" \
    -e "s|SERVICE_NAME|$service_name-service|g" \
    -e "s|SERVICE_ROOT|$temporary_root/services/$service_name|g" \
    -e "s|/etc/vicartech/tls|$temporary_root/pki|g" \
    -e "s|/etc/nginx/snippets/vicartech/fastcgi-laravel.conf|$temporary_root/fastcgi-laravel.conf|g" \
    -e "s|/run/php/php8.3-fpm-$service_name-service.sock|$temporary_root/php-$service_name.sock|g" \
    -e 's|:8443|:8444|g' \
    "$production_lite_root/nginx/$template_name" > "$temporary_root/sites/$service_name.conf"
done

python3 - "$temporary_root" <<'PY'
import pathlib
import re
import sys

temporary_root = pathlib.Path(sys.argv[1])
for configuration_path in (temporary_root / "sites").glob("*.conf"):
    configuration = configuration_path.read_text(encoding="utf-8")
    configuration = re.sub(r"https://[A-Za-z0-9.-]+:8444", "https://127.0.0.1:8444", configuration)
    configuration = configuration.replace(
        "/etc/vicartech-local-test/pki/ca.crt", str(temporary_root / "test.crt")
    )
    configuration = configuration.replace(
        "/etc/vicartech-local-test/pki/gateway/client.crt", str(temporary_root / "test.crt")
    )
    configuration = configuration.replace(
        "/etc/vicartech-local-test/pki/gateway/client.key", str(temporary_root / "test.key")
    )
    configuration = configuration.replace(
        "/etc/vicartech-local-test/pki/auth-service/server.crt", str(temporary_root / "test.crt")
    )
    configuration = configuration.replace(
        "/etc/vicartech-local-test/pki/auth-service/server.key", str(temporary_root / "test.key")
    )
    configuration_path.write_text(configuration, encoding="utf-8")

gateway_path = temporary_root / "sites" / "00-gateway.conf"
gateway_configuration = gateway_path.read_text(encoding="utf-8")
gateway_configuration = gateway_configuration.replace(
    "/etc/vicartech-local-test/pki/gateway/server.crt", str(temporary_root / "test.crt")
).replace(
    "/etc/vicartech-local-test/pki/gateway/server.key", str(temporary_root / "test.key")
)
gateway_path.write_text(gateway_configuration, encoding="utf-8")

for service_path in (temporary_root / "services").glob("*"):
    service_path.mkdir(parents=True, exist_ok=True)

main_configuration = (temporary_root / "nginx.conf")
main_configuration.write_text(
    "\n".join(
        [
            f"pid {temporary_root / 'nginx.pid'};",
            f"error_log {temporary_root / 'nginx-error.log'} warn;",
            "events { worker_connections 128; }",
            "http {",
            "  include /etc/nginx/mime.types;",
            "  default_type application/octet-stream;",
            "  map $ssl_client_s_dn $ssl_client_s_dn_cn { default \"\"; ~CN=(?<client_cn>[^,/]+) $client_cn; }",
            f"  include {temporary_root / 'sites' / '*.conf'};",
            "}",
            "",
        ]
    ),
    encoding="utf-8",
)
PY

nginx -t -p "$temporary_root/" -c "$temporary_root/nginx.conf"
printf '%s\n' 'Nginx 1.18 parsed the LOCAL-TEST Gateway and eight rendered service vhosts.'
printf '%s\n' 'This syntax-only check used temporary certificates and loopback proxy placeholders; it did not access /etc or start Nginx.'
