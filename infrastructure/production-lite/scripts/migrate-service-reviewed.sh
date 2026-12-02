#!/usr/bin/env bash
set -euo pipefail

service_name=""
release_sha=""
backup_path=""
confirmation_service=""
apply_requested=false
backup_verified=false

usage() {
  echo "Usage: $0 --service NAME --release SHA --backup FILE [--backup-verified --apply --confirm-service NAME]" >&2
}

while (($# > 0)); do
  case "$1" in
    --service)
      [[ $# -ge 2 ]] || { usage; exit 2; }
      service_name="$2"
      shift 2
      ;;
    --release)
      [[ $# -ge 2 ]] || { usage; exit 2; }
      release_sha="$2"
      shift 2
      ;;
    --backup)
      [[ $# -ge 2 ]] || { usage; exit 2; }
      backup_path="$2"
      shift 2
      ;;
    --confirm-service)
      [[ $# -ge 2 ]] || { usage; exit 2; }
      confirmation_service="$2"
      shift 2
      ;;
    --apply)
      apply_requested=true
      shift
      ;;
    --backup-verified)
      backup_verified=true
      shift
      ;;
    *) usage; exit 2 ;;
  esac
done

case "$service_name" in
  auth|clients|appointments|interventions|inventory|billing|accounting) ;;
  *) usage; exit 2 ;;
esac
if [[ ! "$release_sha" =~ ^[a-f0-9]{40}$ ]]; then
  usage
  exit 2
fi
[[ -s "$backup_path" && "$backup_path" == *.age ]] || {
  echo "A non-empty encrypted .age backup file is required." >&2
  exit 1
}
release_directory="${VICARTECH_RELEASE_ROOT:-/srv/vicartech/releases}/$release_sha"
service_directory="$release_directory/services/${service_name}-service"
[[ -f "$service_directory/artisan" && -f "$service_directory/.env" ]] || {
  echo "Service source or its private .env link is missing." >&2
  exit 1
}

echo "Prepared migration: service=$service_name release=$release_sha backup=$(basename "$backup_path")"
echo "No other database is migrated by this command. Verify that the encrypted backup can be decrypted before applying."
if [[ "$apply_requested" != true ]]; then
  echo "Dry run only. No migration was run."
  exit 0
fi
if [[ "$confirmation_service" != "$service_name" ]]; then
  echo "Migration requires --confirm-service with the same service name." >&2
  exit 2
fi
if [[ "$backup_verified" != true ]]; then
  echo "Migration requires --backup-verified after a successful isolated decrypt/restore check." >&2
  exit 2
fi
[[ "$(id -u)" -eq 0 ]] || { echo "Run the approved migration as root." >&2; exit 1; }
command -v runuser >/dev/null || { echo "runuser is unavailable." >&2; exit 1; }

service_user="vicartech-$service_name"
getent passwd "$service_user" >/dev/null || {
  echo "Dedicated service account $service_user is missing." >&2
  exit 1
}
runuser -u "$service_user" -- /usr/bin/php "$service_directory/artisan" migrate --force --no-interaction
