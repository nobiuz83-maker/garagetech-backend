#!/usr/bin/env bash
set -euo pipefail

readonly application_root="/srv/garagetech-local-test"
readonly configuration_root="/etc/vicartech-local-test"
readonly gateway_url="https://vicartech-local.localhost:8444"
readonly ca_certificate="$configuration_root/pki/ca.crt"
readonly gateway_client_certificate="$configuration_root/pki/gateway/client.crt"
readonly gateway_client_key="$configuration_root/pki/gateway/client.key"
readonly script_directory="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
readonly database_inspector_source="$script_directory/inspect-local-test-database.php"
readonly service_names=(auth clients appointments interventions inventory billing accounting company)

fail() {
  printf 'LOCAL-TEST validation failed: %s\n' "$1" >&2
  exit 1
}

[[ "$(id -u)" -eq 0 ]] || fail "Run this read-only service validation with sudo to read the LOCAL-TEST mTLS identity."
for required_command in curl nginx systemctl python3 runuser php; do
  command -v "$required_command" >/dev/null || fail "Required validation command is missing: $required_command."
done
[[ -f "$database_inspector_source" && ! -L "$database_inspector_source" ]] || fail "The LOCAL-TEST database inspector is missing or is a symbolic link."
[[ -s "$ca_certificate" && -s "$gateway_client_certificate" && -s "$gateway_client_key" ]] \
  || fail "The LOCAL-TEST CA or gateway client identity is missing."
[[ -L "$application_root/current" && -f "$application_root/current/frontend/index.html" ]] \
  || fail "No complete frontend release is active."
systemctl is-active --quiet apache2 || fail "Apache is not active; preserve the existing DEV baseline."
systemctl is-active --quiet mariadb || fail "MariaDB is not active."
systemctl is-active --quiet vicartech-local-test-php-fpm.service || fail "The dedicated LOCAL-TEST PHP-FPM service is not active."
systemctl is-active --quiet vicartech-local-test-nginx.service || fail "The dedicated LOCAL-TEST Nginx service is not active."
if systemctl is-active --quiet nginx.service; then
  fail "The standard nginx.service is active; LOCAL-TEST requires its dedicated unit only."
fi
nginx -t -c "$configuration_root/nginx.conf"

[[ -L "$application_root/current" ]] || fail "No active LOCAL-TEST release is selected."
active_release="$(realpath "$application_root/current")"
[[ "$active_release" == "$application_root/releases/"* ]] || fail "The active release is outside LOCAL-TEST."
release_id="$(basename "$active_release")"
[[ -f "$active_release/.vicartech-release" && "$(cat "$active_release/.vicartech-release")" == "$release_id" ]] \
  || fail "The active LOCAL-TEST release marker is missing or mismatched."

gateway_health="$(curl --fail --silent --show-error --cacert "$ca_certificate" \
  --connect-timeout 3 --max-time 10 "$gateway_url/gateway-health")"
[[ "$gateway_health" == ok ]] || fail "The HTTPS Gateway health response was unexpected."

temporary_directory="$(mktemp -d /run/vicartech-local-test-validation.XXXXXX)"
inspector_directory="$(mktemp -d /run/vicartech-local-test-inspector.XXXXXX)"
chmod 0755 "$inspector_directory"
trap 'rm -rf -- "$temporary_directory" "$inspector_directory"' EXIT
database_inspector="$inspector_directory/inspect-local-test-database.php"
install -o root -g root -m 0644 "$database_inspector_source" "$database_inspector"
curl --fail --silent --show-error --cacert "$ca_certificate" \
  --connect-timeout 3 --max-time 15 "$gateway_url/" --output "$temporary_directory/index.html"
cp "$application_root/current/frontend/index.html" "$temporary_directory/expected-index.html"
cmp -s "$temporary_directory/index.html" "$temporary_directory/expected-index.html" \
  || fail "The Gateway did not serve the active release's React index.html."

python3 - "$temporary_directory/index.html" "$application_root/current/frontend" > "$temporary_directory/assets.txt" <<'PY'
import pathlib
import re
import sys

html = pathlib.Path(sys.argv[1]).read_text(encoding="utf-8")
frontend_root = pathlib.Path(sys.argv[2])
asset_paths = re.findall(r'(?:src|href)="(/?[^"?#]+\.(?:js|css))', html)
if not asset_paths:
    raise SystemExit("React index.html did not reference JS or CSS assets.")
for asset_path in asset_paths:
    relative_path = asset_path.lstrip("/")
    if not (frontend_root / relative_path).is_file():
        raise SystemExit(f"Active React build is missing asset {relative_path}.")
    print(relative_path)
PY
while IFS= read -r asset_path; do
  relative_asset_path="${asset_path#/}"
  curl --fail --silent --show-error --cacert "$ca_certificate" \
    --connect-timeout 3 --max-time 15 "$gateway_url/$relative_asset_path" --output /dev/null
done < "$temporary_directory/assets.txt"

csrf_status="$(curl --silent --show-error --cacert "$ca_certificate" \
  --cookie-jar "$temporary_directory/cookies.txt" \
  --dump-header "$temporary_directory/csrf-headers.txt" --output /dev/null --write-out '%{http_code}' \
  --connect-timeout 3 --max-time 15 "$gateway_url/sanctum/csrf-cookie")"
[[ "$csrf_status" == 204 ]] || fail "The CSRF bootstrap endpoint returned HTTP $csrf_status instead of 204."
grep -Eiq '^set-cookie: XSRF-TOKEN=.*;.*secure' "$temporary_directory/csrf-headers.txt" \
  || fail "The CSRF token cookie is missing or not marked Secure."

for service_name in "${service_names[@]}"; do
  service_path="$application_root/apps/$service_name"
  service_account="vct-local-test-$service_name"
  [[ "$(realpath "$service_path" 2>/dev/null || true)" == "$active_release/services/$service_name-service" ]] \
    || fail "The $service_name application link does not point to the active LOCAL-TEST release."
  getent passwd "$service_account" >/dev/null || fail "The dedicated Linux account is missing for $service_name."
  runuser -u "$service_account" -- php "$database_inspector" "$service_name" "$service_path" schema
  runuser -u "$service_account" -- php "$service_path/artisan" migrate:status --no-ansi \
    > "$temporary_directory/$service_name-migrations.txt"
  if grep -Eiq 'Pending|\[\s*\] Ran\?' "$temporary_directory/$service_name-migrations.txt"; then
    fail "Laravel reports pending migrations for $service_name."
  fi

  service_host="$service_name-service.internal"
  authenticated_status="$(curl --silent --show-error --cacert "$ca_certificate" \
    --cert "$gateway_client_certificate" --key "$gateway_client_key" \
    --resolve "$service_host:8444:127.0.0.1" \
    --connect-timeout 3 --max-time 10 --output /dev/null --write-out '%{http_code}' \
    "https://$service_host:8444/__internal-mtls-health")"
  [[ "$authenticated_status" == 204 ]] \
    || fail "The mTLS health route failed for $service_host (HTTP $authenticated_status)."
  unauthenticated_status="$(curl --silent --show-error --cacert "$ca_certificate" \
    --resolve "$service_host:8444:127.0.0.1" \
    --connect-timeout 3 --max-time 10 --output /dev/null --write-out '%{http_code}' \
    "https://$service_host:8444/__internal-mtls-health")"
  [[ "$unauthenticated_status" != 2* ]] \
    || fail "The mTLS health route accepted a request without a client certificate for $service_host."
  printf 'mTLS accepted/rejected checks passed for %s.\n' "$service_host"
done

runuser -u vct-local-test-auth -- php "$application_root/apps/auth/artisan" \
  auth:ensure-local-test-admin --check
unauthenticated_user_status="$(curl --silent --show-error --cacert "$ca_certificate" \
  --connect-timeout 3 --max-time 15 --output /dev/null --write-out '%{http_code}' "$gateway_url/api/user")"
[[ "$unauthenticated_user_status" == 401 ]] \
  || fail "An unauthenticated request to /api/user returned HTTP $unauthenticated_user_status instead of 401."

python3 - "$gateway_url" "$ca_certificate" <<'PY'
import getpass
import http.cookiejar
import json
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request

gateway_url, ca_certificate = sys.argv[1:]
ssl_context = ssl.create_default_context(cafile=ca_certificate)
cookie_jar = http.cookiejar.CookieJar()
opener = urllib.request.build_opener(
    urllib.request.HTTPCookieProcessor(cookie_jar),
    urllib.request.HTTPSHandler(context=ssl_context),
)
origin = gateway_url.rstrip('/')
common_headers = {
    'Accept': 'application/json',
    'Origin': origin,
    'Referer': origin + '/',
}

try:
    csrf_request = urllib.request.Request(origin + '/sanctum/csrf-cookie', headers=common_headers)
    with opener.open(csrf_request, timeout=15) as csrf_response:
        if csrf_response.status != 204:
            raise RuntimeError('The CSRF bootstrap did not return HTTP 204.')

    csrf_cookie = next((cookie.value for cookie in cookie_jar if cookie.name == 'XSRF-TOKEN'), None)
    if csrf_cookie is None:
        raise RuntimeError('The secure XSRF-TOKEN cookie was not issued.')

    administrator_password = getpass.getpass('LOCAL-TEST administrator password for login verification: ')
    login_payload = json.dumps({
        'email': 'admin@vicartech-test.example',
        'password': administrator_password,
    }).encode('utf-8')
    login_headers = {
        **common_headers,
        'Content-Type': 'application/json',
        'X-XSRF-TOKEN': urllib.parse.unquote(csrf_cookie),
    }
    login_request = urllib.request.Request(
        origin + '/login', data=login_payload, headers=login_headers, method='POST'
    )
    with opener.open(login_request, timeout=15) as login_response:
        if login_response.status != 204:
            raise RuntimeError('The administrator login did not return HTTP 204.')

    current_user_request = urllib.request.Request(origin + '/api/user', headers=common_headers)
    with opener.open(current_user_request, timeout=15) as current_user_response:
        current_user = json.load(current_user_response)
        if current_user_response.status != 200 or current_user.get('email') != 'admin@vicartech-test.example':
            raise RuntimeError('The authenticated /api/user response did not identify the LOCAL-TEST administrator.')
except (urllib.error.HTTPError, urllib.error.URLError, RuntimeError, ValueError) as error:
    raise SystemExit(f'LOCAL-TEST authentication verification failed: {type(error).__name__}.') from None

print('LOCAL-TEST CSRF login and authenticated /api/user checks passed; the password was not logged.')
PY

printf 'LOCAL-TEST HTTPS, Gateway, React assets, and eight mTLS gates passed at %s.\n' "$gateway_url"
printf '%s\n' 'All eight database connections, required tables, migration histories, and the administrator were verified.'
