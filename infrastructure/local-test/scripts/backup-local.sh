#!/usr/bin/env bash
set -euo pipefail
umask 077

readonly application_root="/srv/garagetech-local-test"
readonly configuration_root="/etc/vicartech-local-test"
readonly backup_directory="$application_root/backups"
readonly recipient_file="$configuration_root/backup-recipient.txt"
readonly service_names=(auth clients appointments interventions inventory billing accounting company)

fail() {
  printf 'LOCAL-TEST backup stopped: %s\n' "$1" >&2
  exit 1
}

[[ "$(id -u)" -eq 0 ]] || fail "Run this backup with sudo."
command -v mariadb-dump >/dev/null || fail "MariaDB client tools are unavailable."
command -v age >/dev/null || fail "Install age before creating encrypted LOCAL-TEST backups."
[[ -s "$recipient_file" ]] || fail "The LOCAL-TEST age recipient is missing."
[[ -d "$application_root/shared/storage" && -d "$configuration_root/services" ]] \
  || fail "LOCAL-TEST storage or service configuration is not initialized."

temporary_directory="$(mktemp -d /run/vicartech-local-test-backup.XXXXXX)"
chmod 0700 "$temporary_directory"
trap 'rm -rf -- "$temporary_directory"' EXIT
install -d -o root -g root -m 0700 "$temporary_directory/payload/databases"

for service_name in "${service_names[@]}"; do
  database_name="vicartech_local_test_$service_name"
  database_exists="$(mariadb --user=root --batch --skip-column-names \
    -e "SELECT COUNT(*) FROM information_schema.schemata WHERE schema_name='$database_name'")"
  [[ "$database_exists" == 1 ]] || fail "Expected LOCAL-TEST database $database_name is missing."
  mariadb-dump --user=root --single-transaction --routines --events --triggers "$database_name" \
    > "$temporary_directory/payload/databases/$database_name.sql"
done

for service_name in "${service_names[@]}"; do
  [[ -d "$application_root/shared/storage/$service_name" ]] \
    || fail "Persistent storage for $service_name is missing."
done

tar -czf "$temporary_directory/payload/local-test-storage.tar.gz" \
  -C "$application_root/shared" storage
tar -czf "$temporary_directory/payload/local-test-configuration.tar.gz" \
  -C / etc/vicartech-local-test
if [[ -f "$application_root/deployments/current.json" ]]; then
  install -m 0600 "$application_root/deployments/current.json" "$temporary_directory/payload/current-release.json"
fi

python3 - "$temporary_directory/payload/manifest.json" <<'PY'
import json
import pathlib
import sys
from datetime import datetime, timezone

pathlib.Path(sys.argv[1]).write_text(json.dumps({
    'environment': 'local-test',
    'createdAt': datetime.now(timezone.utc).isoformat(),
}, indent=2) + '\n')
PY

install -d -o root -g root -m 0700 "$backup_directory"
backup_name="vicartech-local-test-$(date -u +%Y%m%dT%H%M%SZ).tar.gz.age"
tar -czf - -C "$temporary_directory/payload" . \
  | age --encrypt --recipients-file "$recipient_file" --output "$backup_directory/$backup_name"
chmod 0600 "$backup_directory/$backup_name"
sha256sum "$backup_directory/$backup_name" > "$backup_directory/$backup_name.sha256"
chmod 0600 "$backup_directory/$backup_name.sha256"
printf 'Encrypted LOCAL-TEST backup created: %s\n' "$backup_directory/$backup_name"
printf 'Checksum file: %s\n' "$backup_directory/$backup_name.sha256"
