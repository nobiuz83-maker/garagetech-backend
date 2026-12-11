#!/usr/bin/env bash
set -euo pipefail

readonly application_root="/srv/garagetech-local-test"
readonly releases_root="$application_root/releases"
readonly script_directory="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
readonly database_inspector_source="$script_directory/inspect-local-test-database.php"
# Each service owns an independent database; Auth and Company run first for identity and organization data.
readonly service_names=(auth clients appointments interventions inventory billing accounting company)

fail() {
  printf 'LOCAL-TEST database initialization stopped: %s\n' "$1" >&2
  exit 1
}

[[ "$(id -u)" -eq 0 ]] || fail "Run this script with sudo."
command -v runuser >/dev/null || fail "The runuser command is unavailable."
command -v php >/dev/null || fail "PHP CLI is unavailable."
command -v systemctl >/dev/null || fail "systemctl is unavailable."
command -v rg >/dev/null || fail "The ripgrep command is unavailable."
[[ -f "$database_inspector_source" && ! -L "$database_inspector_source" ]] || fail "The LOCAL-TEST database inspector is missing or is a symbolic link."
[[ "$(realpath "$application_root")" == "$application_root" ]] || fail "The LOCAL-TEST application root is not a real directory."
[[ -L "$application_root/current" ]] || fail "No active LOCAL-TEST release is selected."
[[ "$(realpath "$application_root/current")" == "$releases_root/"* ]] || fail "The active release is outside LOCAL-TEST."

active_release="$(realpath "$application_root/current")"
release_id="$(basename "$active_release")"
[[ "$release_id" =~ ^[a-f0-9]{64}$ ]] || fail "The active release identifier is invalid."
[[ -f "$active_release/.vicartech-release" && "$(cat "$active_release/.vicartech-release")" == "$release_id" ]] \
  || fail "The active release marker is missing or does not match its path."
[[ -f "$active_release/services/auth-service/database/migrations/2026_11_13_170739_create_auth_tables.php" ]] \
  || fail "The active Auth migration is missing."
[[ -f "$active_release/services/auth-service/app/Console/Commands/EnsureLocalTestAdmin.php" ]] \
  || fail "The active release does not contain LOCAL-TEST administrator initialization; prepare and activate a backend release first."
rg -q "vicartech_local_test_auth" \
  "$active_release/services/auth-service/database/migrations/2026_11_13_170739_create_auth_tables.php" \
  || fail "The active release does not contain the LOCAL-TEST Auth migration guard correction; prepare and activate a backend release first."
[[ -f "$active_release/services/company-service/database/migrations/2026_12_07_144524_create_companies_table.php" ]] \
  || fail "The active release does not contain the CompanyService schema."

systemctl is-active --quiet mariadb || fail "The existing MariaDB service is not active."

temporary_root="$(mktemp -d /run/vicartech-local-test-database-init.XXXXXX)"
chmod 0755 "$temporary_root"
trap 'rm -rf -- "$temporary_root"' EXIT
database_inspector="$temporary_root/inspect-local-test-database.php"
install -o root -g root -m 0644 "$database_inspector_source" "$database_inspector"

for service_name in "${service_names[@]}"; do
  service_account="vct-local-test-$service_name"
  service_path="$application_root/apps/$service_name"
  [[ "$(realpath "$service_path" 2>/dev/null || true)" == "$active_release/services/$service_name-service" ]] \
    || fail "The $service_name application link does not point to the active LOCAL-TEST release."
  [[ -f "$service_path/artisan" && -f "$service_path/vendor/autoload.php" ]] \
    || fail "The active Laravel application is incomplete for $service_name."
  getent passwd "$service_account" >/dev/null || fail "The dedicated Linux account is missing for $service_name."
  getent group "$service_account" >/dev/null || fail "The dedicated Linux group is missing for $service_name."
  [[ -s "/etc/vicartech-local-test/database/$service_name.env" ]] \
    || fail "The LOCAL-TEST database credential file is missing for $service_name."
done

printf 'Preflighting effective Laravel configuration and MariaDB identity for release %s.\n' "$release_id"
for service_name in "${service_names[@]}"; do
  runuser -u "vct-local-test-$service_name" -- php "$database_inspector" \
    "$service_name" "$application_root/apps/$service_name" preflight
done

for service_name in "${service_names[@]}"; do
  service_path="$application_root/apps/$service_name"
  service_account="vct-local-test-$service_name"
  runuser -u "$service_account" -- php "$database_inspector" \
    "$service_name" "$service_path" preflight
  printf 'Applying additive migrations for %s.\n' "$service_name"
  runuser -u "$service_account" -- php "$service_path/artisan" migrate --force --no-interaction
  runuser -u "$service_account" -- php "$database_inspector" \
    "$service_name" "$service_path" schema
done

printf '%s\n' 'Creating or verifying only the LOCAL-TEST administrator account.'
runuser -u vct-local-test-auth -- php "$application_root/apps/auth/artisan" auth:ensure-local-test-admin
runuser -u vct-local-test-company -- php "$database_inspector" \
  company "$application_root/apps/company" empty

printf '%s\n' 'All eight LOCAL-TEST databases are migrated; no company was created.'
printf '%s\n' 'Only databases named vicartech_local_test_* were accessed; no database was dropped or reset.'
