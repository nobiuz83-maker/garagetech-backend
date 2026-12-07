#!/usr/bin/env bash
set -euo pipefail
umask 077

readonly configuration_root="/etc/vicartech-local-test"
readonly application_root="/srv/garagetech-local-test"
readonly identity_file="$configuration_root/backup.agekey"

fail() {
  printf 'LOCAL-TEST isolated restore rehearsal stopped: %s\n' "$1" >&2
  exit 1
}

encrypted_backup="${1:-}"
[[ "$(id -u)" -eq 0 ]] || fail "Run this rehearsal with sudo."
[[ -n "$encrypted_backup" && -s "$encrypted_backup" ]] || fail "Pass one existing encrypted LOCAL-TEST backup file."
[[ -s "$identity_file" ]] || fail "The LOCAL-TEST-only age identity is missing."
command -v age >/dev/null || fail "The age package is unavailable."

temporary_directory="$(mktemp -d /run/vicartech-local-test-restore.XXXXXX)"
chmod 0700 "$temporary_directory"
trap 'rm -rf -- "$temporary_directory"' EXIT
age --decrypt --identity "$identity_file" --output "$temporary_directory/backup.tar.gz" "$encrypted_backup"

python3 - "$temporary_directory/backup.tar.gz" <<'PY'
import pathlib
import sys
import tarfile

allowed_files = {
    'manifest.json',
    'local-test-storage.tar.gz',
    'local-test-configuration.tar.gz',
    'current-release.json',
}
with tarfile.open(sys.argv[1], 'r:gz') as archive:
    for member in archive.getmembers():
        path = pathlib.PurePosixPath(member.name)
        if path.is_absolute() or '..' in path.parts or not (member.isfile() or member.isdir()):
            raise SystemExit('Backup contains an unsafe archive entry; nothing was restored.')
        if path.parts and path.parts[0] == 'databases':
            if len(path.parts) != 2 or not path.name.startswith('vicartech_local_test_') or not path.name.endswith('.sql'):
                raise SystemExit('Backup contains an unexpected database dump; nothing was restored.')
        elif path.parts and path.parts[0] not in allowed_files and path.parts[0] != '.':
            raise SystemExit('Backup contains an unexpected top-level entry; nothing was restored.')
PY

tar -xzf "$temporary_directory/backup.tar.gz" -C "$temporary_directory"
[[ "$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("environment", ""))' "$temporary_directory/manifest.json")" == local-test ]] \
  || fail "The backup manifest does not identify LOCAL-TEST."
[[ -s "$temporary_directory/local-test-storage.tar.gz" ]] \
  || fail "The LOCAL-TEST storage archive is missing."
python3 - "$temporary_directory/local-test-storage.tar.gz" <<'PY'
import pathlib
import sys
import tarfile

with tarfile.open(sys.argv[1], 'r:gz') as archive:
    for member in archive.getmembers():
        path = pathlib.PurePosixPath(member.name)
        if path.is_absolute() or '..' in path.parts or not (member.isfile() or member.isdir()):
            raise SystemExit('Storage archive contains an unsafe entry; nothing was restored.')
PY

restore_id="$(date -u +%Y%m%d%H%M%S)"
restore_storage_root="$application_root/restore-rehearsals/$restore_id"
[[ ! -e "$restore_storage_root" ]] || fail "Isolated storage target already exists; no files were overwritten."
restore_databases=()
for service_name in auth clients appointments interventions inventory billing accounting company; do
  source_database="vicartech_local_test_$service_name"
  target_database="vicartech_local_test_restore_${restore_id}_$service_name"
  source_dump="$temporary_directory/databases/$source_database.sql"
  [[ -s "$source_dump" ]] || fail "Backup is missing $source_database.sql."
  existing_database="$(mariadb --user=root --batch --skip-column-names \
    -e "SELECT COUNT(*) FROM information_schema.schemata WHERE schema_name='$target_database'")"
  [[ "$existing_database" == 0 ]] || fail "Restore target $target_database already exists; no database was overwritten."
  mariadb --user=root -e "CREATE DATABASE \`$target_database\` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
  mariadb --user=root "$target_database" < "$source_dump"
  table_count="$(mariadb --user=root --batch --skip-column-names -e \
    "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='$target_database'")"
  [[ "$table_count" -gt 0 ]] || fail "Isolated restore $target_database has no tables."
  restore_databases+=("$target_database")
done

install -d -o root -g root -m 0700 "$restore_storage_root"
tar --same-owner -xzf "$temporary_directory/local-test-storage.tar.gz" -C "$restore_storage_root"

printf '%s\n' 'Restore rehearsal succeeded in new isolated databases; active LOCAL-TEST databases were not replaced.'
printf 'Restore databases retained for inspection: %s\n' "${restore_databases[*]}"
printf 'Isolated storage restore retained at: %s\n' "$restore_storage_root"
