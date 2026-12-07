#!/usr/bin/env bash
set -euo pipefail

readonly configuration_root="/etc/vicartech-local-test"
readonly pki_root="$configuration_root/pki"
readonly nginx_unit="$(dirname "${BASH_SOURCE[0]}")/../systemd/vicartech-local-test-nginx.service"
readonly service_names=(auth clients appointments interventions inventory billing accounting company)

fail() {
  printf 'LOCAL-TEST PKI permission validation stopped: %s\n' "$1" >&2
  exit 1
}

diagnose_path() {
  local path="$1"

  printf '\nPKI permission diagnosis: %s\n' "$path" >&2
  namei -l "$path" >&2 || true
  getfacl -p -- "$path" >&2 || true
  stat -c '%A %U:%G %a %n' -- "$path" >&2 || true
}

require_access() {
  local account_name="$1"
  local access_mode="$2"
  local path="$3"

  if ! (cd / && runuser -u "$account_name" -- test "$access_mode" "$path"); then
    diagnose_path "$path"
    fail "$account_name cannot satisfy test $access_mode for $path."
  fi
}

require_denied() {
  local account_name="$1"
  local access_mode="$2"
  local path="$3"

  if (cd / && runuser -u "$account_name" -- test "$access_mode" "$path"); then
    diagnose_path "$path"
    fail "$account_name has forbidden test $access_mode access to $path."
  fi
}

require_metadata() {
  local path="$1"
  local expected_metadata="$2"
  local actual_metadata

  if [[ ! -f "$path" || -L "$path" ]]; then
    diagnose_path "$path"
    fail "Expected a regular, non-symlink PKI file: $path."
  fi
  actual_metadata="$(stat -c '%U:%G:%a' -- "$path")"
  [[ "$actual_metadata" == "$expected_metadata" ]] || {
    diagnose_path "$path"
    fail "Unexpected PKI ownership/mode for $path: expected $expected_metadata, got $actual_metadata."
  }
}

[[ "$(id -u)" -eq 0 ]] || fail "Run this quick PKI validation with sudo."
[[ -d "$pki_root" && ! -L "$pki_root" ]] || fail "The LOCAL-TEST PKI directory is missing or is a symlink."
if [[ "$(stat -c '%U:%G:%a' -- "$pki_root")" != root:root:755 ]]; then
  diagnose_path "$pki_root"
  fail "The LOCAL-TEST PKI root must be root:root 0755."
fi
[[ -d "$pki_root/gateway" && ! -L "$pki_root/gateway" ]] \
  || fail "The Gateway PKI directory is missing or is a symlink."
if [[ "$(stat -c '%U:%G:%a' -- "$pki_root/gateway")" != root:www-data:750 ]]; then
  diagnose_path "$pki_root/gateway"
  fail "The Gateway PKI directory must be root:www-data 0750 for worker access to public certificates."
fi
[[ -f "$nginx_unit" ]] || fail "The LOCAL-TEST Nginx unit template is missing."
grep -Fxq 'User=root' "$nginx_unit" || fail "The dedicated Nginx master must run as root to load private keys."
command -v runuser >/dev/null || fail "The runuser command is required."
command -v namei >/dev/null || fail "The namei command is required."
command -v getfacl >/dev/null || fail "The getfacl command is required."
command -v openssl >/dev/null || fail "OpenSSL is required to distinguish public certificates from private keys."
getent passwd www-data >/dev/null || fail "The www-data account is missing."

require_metadata "$pki_root/ca.key" root:root:600
require_metadata "$pki_root/ca.crt" root:root:644
require_metadata "$pki_root/gateway/server.key" root:root:600
require_metadata "$pki_root/gateway/client.key" root:root:600
require_metadata "$pki_root/gateway/server.crt" root:root:644
require_metadata "$pki_root/gateway/client.crt" root:root:644

for certificate_path in "$pki_root/ca.crt" "$pki_root/gateway/server.crt" "$pki_root/gateway/client.crt"; do
  if ! openssl x509 -in "$certificate_path" -noout >/dev/null 2>&1; then
    diagnose_path "$certificate_path"
    fail "Expected a valid public X.509 certificate at $certificate_path."
  fi
done

for key_path in "$pki_root/ca.key" "$pki_root/gateway/server.key" "$pki_root/gateway/client.key"; do
  require_access root -r "$key_path"
  require_denied www-data -r "$key_path"
  for service_name in "${service_names[@]}"; do
    require_denied "vct-local-test-$service_name" -r "$key_path"
  done
done

require_access www-data -r "$pki_root/ca.crt"
require_access www-data -r "$pki_root/gateway/server.crt"
require_access www-data -r "$pki_root/gateway/client.crt"
printf '\nGateway and CA PKI ACL summary (private keys stay unreadable by www-data):\n'
getfacl -cp -- "$pki_root" "$pki_root/ca.key" "$pki_root/ca.crt" \
  "$pki_root/gateway" "$pki_root/gateway/server.key" "$pki_root/gateway/server.crt" \
  "$pki_root/gateway/client.key" "$pki_root/gateway/client.crt"

for service_name in "${service_names[@]}"; do
  account_name="vct-local-test-$service_name"
  identity_directory="$pki_root/$service_name-service"
  [[ -d "$identity_directory" && ! -L "$identity_directory" ]] \
    || fail "The PKI identity directory is missing or is a symlink: $identity_directory."
  [[ "$(stat -c '%U:%G:%a' -- "$identity_directory")" == "root:$account_name:750" ]] \
    || {
      diagnose_path "$identity_directory"
      fail "Expected $identity_directory to be root:$account_name 0750."
    }

  client_key="$identity_directory/client.key"
  client_certificate="$identity_directory/client.crt"
  server_key="$identity_directory/server.key"
  server_certificate="$identity_directory/server.crt"
  require_metadata "$client_key" "$account_name:$account_name:640"
  require_metadata "$client_certificate" root:root:644
  require_metadata "$server_key" root:root:600
  require_metadata "$server_certificate" root:root:644
  for certificate_path in "$client_certificate" "$server_certificate"; do
    if ! openssl x509 -in "$certificate_path" -noout >/dev/null 2>&1; then
      diagnose_path "$certificate_path"
      fail "Expected a valid public X.509 certificate at $certificate_path."
    fi
  done

  require_access "$account_name" -x "$identity_directory"
  require_access "$account_name" -r "$client_key"
  require_access "$account_name" -r "$client_certificate"
  require_access "$account_name" -r "$pki_root/ca.crt"
  require_denied "$account_name" -r "$server_key"
  require_denied www-data -x "$identity_directory"
  require_denied www-data -r "$client_key"
  for other_service_name in "${service_names[@]}"; do
    [[ "$other_service_name" == "$service_name" ]] && continue
    require_denied "vct-local-test-$other_service_name" -x "$identity_directory"
    require_denied "vct-local-test-$other_service_name" -r "$client_key"
  done

  printf 'PKI access passed for %s; private key remains service-isolated.\n' "$account_name"
  getfacl -cp -- "$identity_directory" "$server_key" "$server_certificate" \
    "$client_key" "$client_certificate"
done

printf '%s\n' 'LOCAL-TEST PKI permissions passed. Public certificates are distinguished from private keys.'
