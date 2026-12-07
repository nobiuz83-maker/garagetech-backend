#!/usr/bin/env bash
set -euo pipefail
umask 077

readonly application_root="/srv/garagetech-local-test"
readonly releases_root="$application_root/releases"
readonly configuration_root="/etc/vicartech-local-test"
readonly script_directory="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
readonly permission_validator="$script_directory/validate-release-permissions.sh"
readonly service_names=(auth clients appointments interventions inventory billing accounting company)
release_id=""
confirmation_id=""
apply_requested=false

fail() {
  printf 'LOCAL-TEST release switch stopped: %s\n' "$1" >&2
  exit 1
}

usage() {
  printf 'Usage: %s --release-id SHA256 [--apply --confirm-release-id SHA256]\n' "$0" >&2
  exit 2
}

while (($# > 0)); do
  case "$1" in
    --release-id)
      [[ $# -ge 2 ]] || usage
      release_id="$2"
      shift 2
      ;;
    --confirm-release-id)
      [[ $# -ge 2 ]] || usage
      confirmation_id="$2"
      shift 2
      ;;
    --apply)
      apply_requested=true
      shift
      ;;
    *) usage ;;
  esac
done

[[ "$(id -u)" -eq 0 ]] || fail "Run release activation with sudo after reviewing the prepared artifact."
[[ -f "$permission_validator" ]] || fail "The LOCAL-TEST release permission validator is missing."
[[ "$release_id" =~ ^[a-f0-9]{64}$ ]] || usage
release_directory="$releases_root/$release_id"
[[ -d "$release_directory" && ! -L "$release_directory" ]] || fail "The requested release directory is missing or is a symlink."
[[ ! -L "$release_directory/.vicartech-release" && -f "$release_directory/.vicartech-release" \
  && "$(cat "$release_directory/.vicartech-release")" == "$release_id" ]] \
  || fail "The content release marker does not match the requested SHA-256."
[[ ! -L "$release_directory/release-manifest.json" && -f "$release_directory/release-manifest.json" ]] \
  || fail "The release manifest is missing or is a symlink."
python3 - "$release_directory/release-manifest.json" "$release_id" <<'PY'
import json
import pathlib
import sys

manifest = json.loads(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8"))
if manifest.get("environment") != "local-test" or manifest.get("artifactId") != sys.argv[2]:
    raise SystemExit("The release manifest does not identify the requested LOCAL-TEST artifact.")
if manifest.get("databaseMigrationsApplied") is not False:
    raise SystemExit("The release manifest has unexpected migration state; manual review is required.")
if manifest.get("companyContext") != "dynamic":
    raise SystemExit("The release manifest does not confirm dynamic company selection.")
print("Frontend company selection is dynamic.")
PY
[[ -f "$release_directory/frontend/index.html" ]] || fail "The React index.html is missing."
for service_name in "${service_names[@]}"; do
  service_release="$release_directory/services/$service_name-service"
  [[ -f "$service_release/artisan" && -f "$service_release/vendor/autoload.php" \
    && -L "$service_release/.env" && -L "$service_release/storage" ]] \
    || fail "The prepared release is incomplete for $service_name."
done
bash "$permission_validator" published "$release_directory"

current_link="$application_root/current"
previous_release_id=""
if [[ -L "$current_link" ]]; then
  previous_release_path="$(readlink -f "$current_link")"
  [[ "$previous_release_path" == "$releases_root/"* ]] || fail "The current link points outside LOCAL-TEST releases."
  previous_release_id="$(basename "$previous_release_path")"
  [[ -f "$previous_release_path/.vicartech-release" ]] || fail "The active release has no trusted release marker."
elif [[ -e "$current_link" ]]; then
  fail "The current path exists and is not a symbolic link."
fi

printf 'Requested LOCAL-TEST release: %s\n' "$release_id"
printf 'Currently active release: %s\n' "${previous_release_id:-none}"
printf '%s\n' 'No database migration is run by this command.'
if [[ "$apply_requested" == false ]]; then
  printf '%s\n' 'Review only. No symlink or service was changed.'
  exit 0
fi
[[ "$confirmation_id" == "$release_id" ]] || fail "Live activation requires a matching --confirm-release-id."
[[ -s "$configuration_root/services/auth.env" ]] || fail "LOCAL-TEST service environments are missing."
nginx -t -c "$configuration_root/nginx.conf"

install -d -o root -g root -m 0755 "$application_root/apps" "$application_root/deployments"
for service_name in "${service_names[@]}"; do
  application_link="$application_root/apps/$service_name"
  expected_target="../current/services/$service_name-service"
  if [[ -L "$application_link" ]]; then
    [[ "$(readlink "$application_link")" == "$expected_target" ]] \
      || fail "The existing LOCAL-TEST application link has an unexpected target: $application_link."
  elif [[ -e "$application_link" ]]; then
    fail "The application path exists and is not a symlink: $application_link."
  else
    temporary_application_link="$application_root/apps/.$service_name.$$.next"
    ln -s "$expected_target" "$temporary_application_link"
    mv -T "$temporary_application_link" "$application_link"
  fi
done

temporary_current_link="$application_root/.current.$$.next"
ln -s "$release_directory" "$temporary_current_link"
mv -Tf "$temporary_current_link" "$current_link"

if ! bash "$permission_validator" active "$release_directory"; then
  if [[ -n "$previous_release_id" ]]; then
    ln -s "$releases_root/$previous_release_id" "$temporary_current_link"
    mv -Tf "$temporary_current_link" "$current_link"
  else
    rm -f -- "$current_link"
  fi
  fail "The active release permission check failed; the previous current link was restored. No service was reloaded and no database was changed."
fi

reload_failed=false
if systemctl is-active --quiet vicartech-local-test-php-fpm.service; then
  systemctl reload vicartech-local-test-php-fpm.service || reload_failed=true
fi
if [[ "$reload_failed" == false ]] && systemctl is-active --quiet vicartech-local-test-nginx.service; then
  systemctl reload vicartech-local-test-nginx.service || reload_failed=true
fi

if [[ "$reload_failed" == true ]]; then
  if [[ -n "$previous_release_id" ]]; then
    ln -s "$releases_root/$previous_release_id" "$temporary_current_link"
    mv -Tf "$temporary_current_link" "$current_link"
    systemctl reload vicartech-local-test-php-fpm.service \
      && systemctl reload vicartech-local-test-nginx.service \
      || fail "Release validation failed and the previous link was restored, but a service reload failed; stop for manual review."
  else
    rm -f -- "$current_link"
  fi
  fail "A LOCAL-TEST service reload failed; the previous release link was restored. No database was restored or changed."
fi

if [[ -n "$previous_release_id" && "$previous_release_id" != "$release_id" ]]; then
  printf '%s\n' "$previous_release_id" > "$application_root/deployments/.previous-release.$$.tmp"
  mv -f "$application_root/deployments/.previous-release.$$.tmp" "$application_root/deployments/previous-release"
fi
printf '%s\n' "$release_id" > "$application_root/deployments/.current-release.$$.tmp"
mv -f "$application_root/deployments/.current-release.$$.tmp" "$application_root/deployments/current-release"
printf 'LOCAL-TEST release %s is now active.\n' "$release_id"
printf '%s\n' 'Run the read-only LOCAL-TEST checks and Playwright suite before treating the release as validated.'
