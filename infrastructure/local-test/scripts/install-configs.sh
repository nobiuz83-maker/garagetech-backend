#!/usr/bin/env bash
set -euo pipefail

readonly application_root="/srv/garagetech-local-test"
readonly configuration_root="/etc/vicartech-local-test"
readonly repository_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
readonly source_root="$repository_root/infrastructure/local-test"
readonly unit_source="$source_root/systemd/vicartech-local-test-nginx.service"
readonly unit_target="/etc/systemd/system/vicartech-local-test-nginx.service"
readonly service_names=(auth clients appointments interventions inventory billing accounting company)

fail() {
  printf 'LOCAL-TEST configuration stopped: %s\n' "$1" >&2
  exit 1
}

install_immutable_file() {
  local source_file="$1"
  local target_file="$2"
  local target_mode="$3"
  local target_directory

  target_directory="$(dirname "$target_file")"
  if [[ -L "$target_directory" ]]; then
    fail "Refusing to install configuration through a symbolic-link parent: $target_directory."
  elif [[ ! -d "$target_directory" ]]; then
    install -d -o root -g root -m 0750 "$target_directory"
  fi
  [[ ! -L "$target_file" ]] || fail "Refusing to replace symbolic-link configuration $target_file."
  if [[ -e "$target_file" ]]; then
    cmp -s "$source_file" "$target_file" || fail "Refusing to replace existing configuration $target_file. Review it manually."
    return
  fi
  install -o root -g root -m "$target_mode" "$source_file" "$target_file"
}

render_service_vhost() {
  local service_name="$1"
  local template_file="$2"
  local target_file="$configuration_root/sites/$service_name.conf"
  local rendered_file

  rendered_file="$(mktemp)"
  sed \
    -e "s|AUTH_SERVICE_ROOT|$application_root/apps/auth|g" \
    -e "s|CLIENTS_SERVICE_ROOT|$application_root/apps/clients|g" \
    -e "s|APPOINTMENTS_SERVICE_ROOT|$application_root/apps/appointments|g" \
    -e "s|INTERVENTIONS_SERVICE_ROOT|$application_root/apps/interventions|g" \
    -e "s|INVENTORY_SERVICE_ROOT|$application_root/apps/inventory|g" \
    -e "s|BILLING_SERVICE_ROOT|$application_root/apps/billing|g" \
    -e "s|SERVICE_NAME|$service_name-service|g" \
    -e "s|SERVICE_ROOT|$application_root/apps/$service_name|g" \
    -e "s|/etc/vicartech/tls|$configuration_root/pki|g" \
    -e "s|/etc/nginx/snippets/vicartech/fastcgi-laravel.conf|$configuration_root/fastcgi-laravel.conf|g" \
    -e "s|/run/php/php8.3-fpm-$service_name-service.sock|/run/php/vicartech-local-test-$service_name.sock|g" \
    -e 's|:8443|:8444|g' \
    "$template_file" > "$rendered_file"

  install_immutable_file "$rendered_file" "$target_file" 0640
  rm -f "$rendered_file"
}

install_local_host_aliases() {
  python3 - <<'PY'
from pathlib import Path

hosts_path = Path('/etc/hosts')
aliases = [
    'vicartech-local.localhost',
    'auth-service', 'auth-service.internal',
    'clients-service', 'clients-service.internal',
    'appointments-service', 'appointments-service.internal',
    'interventions-service', 'interventions-service.internal',
    'inventory-service', 'inventory-service.internal',
    'billing-service', 'billing-service.internal',
    'accounting-service', 'accounting-service.internal',
    'company-service', 'company-service.internal',
]
existing_lines = hosts_path.read_text().splitlines()
for line in existing_lines:
    fields = line.split()
    if len(fields) < 2 or fields[0].startswith('#'):
        continue
    matching_aliases = set(fields[1:]) & set(aliases)
    if matching_aliases and fields[0] != '127.0.0.1':
        raise SystemExit('LOCAL-TEST host alias already points elsewhere; /etc/hosts was not changed.')

existing_aliases = {
    alias
    for line in existing_lines
    for alias in line.split()[1:]
}
missing_aliases = [alias for alias in aliases if alias not in existing_aliases]
if missing_aliases:
    with hosts_path.open('a', encoding='utf-8') as hosts_file:
        hosts_file.write('\n# ViCarTech LOCAL-TEST loopback aliases\n')
        hosts_file.write('127.0.0.1 ' + ' '.join(missing_aliases) + '\n')
PY
}

main() {
  [[ "$(id -u)" -eq 0 ]] || fail "Run this script with sudo."
  [[ -x /usr/sbin/nginx ]] || fail "Install the Nginx package with install-nginx-safe.sh first."
  [[ -d "$application_root/apps" ]] || fail "Create LOCAL-TEST service release links before installing Nginx configuration."
  [[ -f "$configuration_root/pki/ca.crt" ]] || fail "Generate the LOCAL-TEST CA and certificates before installing Nginx configuration."
  [[ -e "$unit_source" ]] || fail "The dedicated Nginx systemd unit source is missing."

  install -d -o root -g root -m 0711 "$configuration_root"
  install -d -o root -g root -m 0750 "$configuration_root/sites"
  install -d -o root -g root -m 0750 /var/log/vicartech-local-test

  install_immutable_file "$source_root/nginx/nginx.conf" "$configuration_root/nginx.conf" 0640
  install_immutable_file "$source_root/nginx/gateway.conf" "$configuration_root/sites/00-gateway.conf" 0640
  install_immutable_file "$source_root/nginx/fastcgi-laravel.conf" "$configuration_root/fastcgi-laravel.conf" 0640
  install_immutable_file "$unit_source" "$unit_target" 0644

  render_service_vhost auth "$repository_root/infrastructure/production-lite/nginx/internal-auth.conf.template"
  render_service_vhost clients "$repository_root/infrastructure/production-lite/nginx/internal-clients.conf.template"
  render_service_vhost appointments "$repository_root/infrastructure/production-lite/nginx/internal-appointments-review.conf.template"
  render_service_vhost interventions "$repository_root/infrastructure/production-lite/nginx/internal-interventions-review.conf.template"
  render_service_vhost inventory "$repository_root/infrastructure/production-lite/nginx/internal-inventory-review.conf.template"
  render_service_vhost billing "$repository_root/infrastructure/production-lite/nginx/internal-billing-review.conf.template"
  render_service_vhost accounting "$repository_root/infrastructure/production-lite/nginx/internal-service.conf.template"
  render_service_vhost company "$repository_root/infrastructure/production-lite/nginx/internal-company.conf.template"

  install_local_host_aliases
  systemctl daemon-reload
  nginx -t -c "$configuration_root/nginx.conf"

  printf '%s\n' 'LOCAL-TEST Nginx configuration is installed and syntax-checked.'
  printf '%s\n' 'Apache and the standard nginx.service were not restarted.'
  printf '%s\n' 'Start only the isolated service after verifying its TLS and FPM dependencies:'
  printf '%s\n' '  sudo systemctl enable --now vicartech-local-test-nginx.service'
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  main "$@"
fi
