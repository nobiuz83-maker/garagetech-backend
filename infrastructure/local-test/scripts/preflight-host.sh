#!/usr/bin/env bash
set -euo pipefail

fail() {
  printf 'LOCAL-TEST preflight stopped: %s\n' "$1" >&2
  exit 1
}

[[ "$(id -u)" -eq 0 ]] || fail "Run this read-only preflight with sudo so listener ownership is visible."
[[ -r /etc/os-release ]] || fail "Cannot identify the operating system."
# shellcheck disable=SC1091
. /etc/os-release
[[ "${ID:-}" == ubuntu && "${VERSION_ID:-}" == 22.04 ]] || fail "Expected Ubuntu 22.04; found ${NAME:-unknown} ${VERSION_ID:-unknown}."

systemctl is-active --quiet apache2 || fail "Apache must remain active on port 80."
systemctl is-active --quiet mariadb || fail "The existing MariaDB service is not active."
systemctl is-active --quiet php8.3-fpm || fail "The installed PHP 8.3-FPM service is not active."
if systemctl is-active --quiet nginx.service; then
  fail "The standard nginx.service must remain inactive; use only the dedicated LOCAL-TEST unit."
fi
if standard_nginx_enable_state="$(systemctl is-enabled nginx.service 2>&1)"; then
  fail "The standard nginx.service is enabled; disable it manually before LOCAL-TEST setup."
else
  [[ "$standard_nginx_enable_state" == disabled ]] \
    || fail "The standard nginx.service must be disabled; found state: $standard_nginx_enable_state."
fi

listener_output="$(ss -lntp)"
if ! apache_listener="$(printf '%s\n' "$listener_output" | grep -E '(:80[[:space:]]|\]:80[[:space:]])')"; then
  fail "No TCP listener was found on Apache port 80."
fi
printf '%s\n' "$apache_listener" | grep -Eq 'users:\(\("apache2"' \
  || fail "The listener on port 80 is not identified as Apache; preserve the current host configuration."
printf '%s\n' "$listener_output" | grep -Eq '127\.0\.0\.1:3306[[:space:]]' \
  || fail "MariaDB is not listening on 127.0.0.1:3306."
if printf '%s\n' "$listener_output" | grep -Eq '(:8444[[:space:]]|\]:8444[[:space:]])'; then
  printf '%s\n' "$listener_output" | grep -E '(:8444[[:space:]]|\]:8444[[:space:]])' >&2
  fail "Port 8444 is already listening; do not alter the owning service."
fi

php_fpm_version="$(php-fpm8.3 -v | head -n 1)"
mariadb_version="$(mariadb --version)"
printf 'OS=%s %s\n' "$NAME" "$VERSION_ID"
printf 'PHP_FPM=%s\n' "$php_fpm_version"
printf 'MARIADB=%s\n' "$mariadb_version"
printf '%s\n' "$listener_output" | grep -E '(:80[[:space:]]|\]:80[[:space:]])'
printf '%s\n' 'Port 8444 is free. Apache, MariaDB, PHP-FPM, and Docker were not changed.'

LC_ALL=C apt-get -s install --no-install-recommends nginx age acl
