#!/usr/bin/env bash
set -euo pipefail

readonly configuration_root="/etc/vicartech-local-test"
readonly source_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
readonly source_file="$source_root/nginx/gateway.conf"
readonly target_file="$configuration_root/sites/00-gateway.conf"
readonly nginx_binary="/usr/sbin/nginx"
readonly nginx_configuration="$configuration_root/nginx.conf"

fail() {
  printf 'LOCAL-TEST Gateway update stopped: %s\n' "$1" >&2
  exit 1
}

[[ "$(id -u)" -eq 0 ]] || fail "Run this script as root."
[[ -x "$nginx_binary" ]] || fail "Nginx is not installed at $nginx_binary."
[[ -f "$source_file" && ! -L "$source_file" ]] || fail "The versioned Gateway source is missing or is a symbolic link."
[[ -f "$target_file" && ! -L "$target_file" ]] || fail "The installed Gateway is missing or is a symbolic link."
[[ -f "$nginx_configuration" && ! -L "$nginx_configuration" ]] || fail "The LOCAL-TEST Nginx configuration is missing or is a symbolic link."

backup_file="$target_file.pre-$(date -u +%Y%m%dT%H%M%SZ)"
temporary_file="$(mktemp "$configuration_root/sites/.00-gateway.conf.XXXXXX")"
restore_backup() {
  if [[ -e "$backup_file" ]]; then
    cp -p -- "$backup_file" "$temporary_file"
    mv -f -- "$temporary_file" "$target_file"
  fi
}
trap 'rm -f -- "$temporary_file"' EXIT

cp -p -- "$target_file" "$backup_file"
if ! cmp -s "$source_file" "$backup_file"; then
  install -o "$(stat -c '%U' "$target_file")" \
    -g "$(stat -c '%G' "$target_file")" \
    -m "$(stat -c '%a' "$target_file")" \
    "$source_file" "$temporary_file"
  mv -f -- "$temporary_file" "$target_file"
fi

if ! "$nginx_binary" -t -c "$nginx_configuration"; then
  restore_backup
  fail "Nginx rejected the updated configuration; the previous Gateway was restored from $backup_file."
fi

printf 'LOCAL-TEST Gateway updated and syntax-checked. Backup: %s\n' "$backup_file"
printf 'No service was reloaded. To restore manually: cp -p -- %q %q\n' "$backup_file" "$target_file"
printf 'Then validate with: %q -t -c %q\n' "$nginx_binary" "$nginx_configuration"
