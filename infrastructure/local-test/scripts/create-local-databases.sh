#!/usr/bin/env bash
set -euo pipefail
umask 077

readonly configuration_root="/etc/vicartech-local-test"
readonly credential_root="$configuration_root/database"
readonly service_names=(auth clients appointments interventions inventory billing accounting company)

fail() {
  printf 'LOCAL-TEST database setup stopped: %s\n' "$1" >&2
  exit 1
}

[[ "$(id -u)" -eq 0 ]] || fail "Run this script with sudo."
command -v mariadb >/dev/null || fail "MariaDB client is unavailable."
command -v openssl >/dev/null || fail "OpenSSL is required to create independent SQL passwords."
[[ -d "$configuration_root" ]] || fail "Create the LOCAL-TEST configuration root first."

for service_name in "${service_names[@]}"; do
  getent passwd "vct-local-test-$service_name" >/dev/null \
    || fail "Create all eight LOCAL-TEST service users before creating SQL accounts."
done

server_version="$(mariadb --user=root --batch --skip-column-names -e 'SELECT VERSION()')"
[[ "$server_version" == 10.6.23* ]] || fail "Expected the existing MariaDB 10.6.23 server; found a different version. No database was changed."

existing_count=0
missing_count=0
for service_name in "${service_names[@]}"; do
  database_name="vicartech_local_test_$service_name"
  database_user="$database_name"
  database_exists="$(mariadb --user=root --batch --skip-column-names \
    -e "SELECT COUNT(*) FROM information_schema.schemata WHERE schema_name='$database_name'")"
  account_exists="$(mariadb --user=root --batch --skip-column-names \
    -e "SELECT COUNT(*) FROM mysql.user WHERE User='$database_user' AND Host='127.0.0.1'")"
  credentials_exist=false
  [[ -s "$credential_root/$service_name.env" ]] && credentials_exist=true

  if [[ "$database_exists" == 1 && "$account_exists" == 1 && "$credentials_exist" == true ]]; then
    existing_count=$((existing_count + 1))
  elif [[ "$database_exists" == 0 && "$account_exists" == 0 && "$credentials_exist" == false ]]; then
    missing_count=$((missing_count + 1))
  else
    fail "LOCAL-TEST database state is partial for $service_name; no existing database or account was changed. Review it manually."
  fi
done

if [[ "$existing_count" -eq "${#service_names[@]}" ]]; then
  printf '%s\n' 'All eight LOCAL-TEST databases, SQL accounts, and credential files already exist; no data or grants were changed.'
  exit 0
fi
[[ "$missing_count" -eq "${#service_names[@]}" ]] \
  || fail "Some LOCAL-TEST databases already exist while others do not. No partial repair was attempted."

install -d -o root -g root -m 0711 "$credential_root"
temporary_directory="$(mktemp -d "$configuration_root/.database-setup.XXXXXX")"
trap 'rm -rf -- "$temporary_directory"' EXIT

for service_name in "${service_names[@]}"; do
  database_name="vicartech_local_test_$service_name"
  database_password="$(openssl rand -hex 32)"
  credential_file="$temporary_directory/$service_name.env"
  sql_file="$temporary_directory/$service_name.sql"

  cat > "$credential_file" <<ENVIRONMENT
DB_CONNECTION=mysql
DB_HOST=127.0.0.1
DB_PORT=3306
DB_DATABASE=$database_name
DB_USERNAME=$database_name
DB_PASSWORD=$database_password
DB_CHARSET=utf8mb4
DB_COLLATION=utf8mb4_unicode_ci
ENVIRONMENT
  chmod 0600 "$credential_file"

  cat > "$sql_file" <<SQL
CREATE DATABASE \`$database_name\` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER '$database_name'@'127.0.0.1' IDENTIFIED BY '$database_password';
GRANT ALL PRIVILEGES ON \`$database_name\`.* TO '$database_name'@'127.0.0.1';
SQL
  chmod 0600 "$sql_file"
done

for service_name in "${service_names[@]}"; do
  database_name="vicartech_local_test_$service_name"
  service_account="vct-local-test-$service_name"
  mariadb --user=root < "$temporary_directory/$service_name.sql"
  install -o root -g "$service_account" -m 0640 \
    "$temporary_directory/$service_name.env" "$credential_root/$service_name.env"
  printf 'Created isolated database and least-privilege account for %s.\n' "$service_name"
done

printf '%s\n' 'No migration or data import was performed.'
