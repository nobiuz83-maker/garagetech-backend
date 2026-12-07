#!/usr/bin/env bash
set -euo pipefail

readonly application_root="/srv/garagetech-local-test"
readonly releases_root="$application_root/releases"
readonly configuration_root="/etc/vicartech-local-test"
readonly service_names=(auth clients appointments interventions inventory billing accounting company)

fail() {
  printf 'LOCAL-TEST PHP-FPM validation stopped: %s\n' "$1" >&2
  exit 1
}

[[ "$(id -u)" -eq 0 ]] || fail "Run this read-only validation with sudo."
[[ -x /usr/sbin/php-fpm8.3 ]] || fail "PHP-FPM 8.3 is not installed."
[[ -f "$configuration_root/php-fpm.conf" ]] || fail "The dedicated LOCAL-TEST PHP-FPM configuration is missing."

current_link="$application_root/current"
[[ -L "$current_link" ]] || fail "Activate the first LOCAL-TEST release before validating PHP-FPM pools."
current_release="$(readlink -f "$current_link")"
[[ "$current_release" == "$releases_root/"* && -f "$current_release/.vicartech-release" ]] \
  || fail "The LOCAL-TEST current link does not resolve to a marked release."
[[ -f "$current_release/frontend/index.html" ]] \
  || fail "The activated LOCAL-TEST release has no compiled React index.html."

for service_name in "${service_names[@]}"; do
  account_name="vct-local-test-$service_name"
  application_link="$application_root/apps/$service_name"
  expected_application="$current_release/services/$service_name-service"

  getent passwd "$account_name" >/dev/null \
    || fail "The LOCAL-TEST service account is missing: $account_name."
  getent group "$account_name" >/dev/null \
    || fail "The LOCAL-TEST service group is missing: $account_name."
  [[ -L "$application_link" && "$(readlink -f "$application_link")" == "$expected_application" ]] \
    || fail "The app link for $service_name does not target the activated release."
  [[ -f "$application_link/artisan" && -d "$application_link" ]] \
    || fail "The Laravel application path for $service_name is missing."
  [[ -f "$configuration_root/php-fpm.d/$service_name.conf" ]] \
    || fail "The dedicated PHP-FPM pool configuration is missing for $service_name."
done

php-fpm8.3 -t --fpm-config "$configuration_root/php-fpm.conf"
