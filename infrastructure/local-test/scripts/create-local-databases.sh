#!/usr/bin/env bash
set -euo pipefail
umask 077

readonly configuration_root="/etc/vicartech-local-test"
readonly credential_root="$configuration_root/database"
readonly service_names=(auth clients appointments interventions inventory billing accounting company)
add_company=false

if [[ "${1:-}" == "--add-company" ]]; then
  add_company=true
elif [[ "$#" -gt 0 ]]; then
  printf 'Usage: %s [--add-company]\n' "$0" >&2
  exit 2
fi

fail() {
  printf 'LOCAL-TEST database setup stopped: %s\n' "$1" >&2
  exit 1
}

validate_existing_company_setup() {
  local credential_file="$credential_root/company.env"
  local file_metadata
  local database_password
  local grants
  local database_grant

  [[ -f "$credential_file" && ! -L "$credential_file" ]] \
    || fail "Existing CompanyService database credentials are not a regular file. Preserve and inspect them manually."
  file_metadata="$(stat -c '%U:%G:%a' "$credential_file")"
  [[ "$file_metadata" == root:vct-local-test-company:640 ]] \
    || fail "Existing CompanyService database credential ownership/mode needs manual review."
  for expected_line in \
    'DB_CONNECTION=mysql' \
    'DB_HOST=127.0.0.1' \
    'DB_PORT=3306' \
    'DB_DATABASE=vicartech_local_test_company' \
    'DB_USERNAME=vicartech_local_test_company' \
    'DB_CHARSET=utf8mb4' \
    'DB_COLLATION=utf8mb4_unicode_ci'; do
    [[ "$(grep -Fxc "$expected_line" "$credential_file")" -eq 1 ]] \
      || fail "Existing CompanyService database credentials need manual review."
  done
  database_password="$(sed -n 's/^DB_PASSWORD=//p' "$credential_file")"
  [[ "$(grep -c '^DB_PASSWORD=' "$credential_file")" -eq 1 && "$database_password" =~ ^[a-f0-9]{64}$ ]] \
    || fail "Existing CompanyService database password entry needs manual review."

  grants="$(mariadb --user=root --batch --skip-column-names \
    -e "SHOW GRANTS FOR 'vicartech_local_test_company'@'127.0.0.1'")"
  database_grant='GRANT ALL PRIVILEGES ON `vicartech_local_test_company`.* TO `vicartech_local_test_company`@`127.0.0.1`'
  [[ "$(printf '%s\n' "$grants" | grep -Fxc "$database_grant")" -eq 1 \
    && "$(printf '%s\n' "$grants" | wc -l)" -eq 2 ]] \
    || fail "Existing CompanyService SQL grants are broader or different from the dedicated database grant."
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
company_exists=false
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
    [[ "$service_name" != company ]] || company_exists=true
  elif [[ "$database_exists" == 0 && "$account_exists" == 0 && "$credentials_exist" == false ]]; then
    missing_count=$((missing_count + 1))
  else
    fail "LOCAL-TEST database state is partial for $service_name; no existing database or account was changed. Review it manually."
  fi
done

if [[ "$add_company" == true ]]; then
  [[ "$existing_count" -eq 7 || ( "$existing_count" -eq 8 && "$company_exists" == true ) ]] \
    || fail "--add-company requires the seven existing service databases and credentials to be complete, with CompanyService wholly absent or complete. No database was changed."
  if [[ "$company_exists" == true ]]; then
    validate_existing_company_setup
    printf '%s\n' 'CompanyService database, SQL account, and credential file already exist; no data or grants were changed.'
    exit 0
  fi
  missing_count=1
fi

if [[ "$existing_count" -eq "${#service_names[@]}" ]]; then
  printf '%s\n' 'All eight LOCAL-TEST databases, SQL accounts, and credential files already exist; no data or grants were changed.'
  exit 0
fi
[[ "$missing_count" -eq "${#service_names[@]}" || ( "$add_company" == true && "$missing_count" -eq 1 ) ]] \
  || fail "Some LOCAL-TEST databases already exist while others do not. No partial repair was attempted."

install -d -o root -g root -m 0711 "$credential_root"
temporary_directory="$(mktemp -d "$configuration_root/.database-setup.XXXXXX")"
trap 'rm -rf -- "$temporary_directory"' EXIT

services_to_create=("${service_names[@]}")
if [[ "$add_company" == true ]]; then
  services_to_create=(company)
fi

for service_name in "${services_to_create[@]}"; do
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

for service_name in "${services_to_create[@]}"; do
  database_name="vicartech_local_test_$service_name"
  service_account="vct-local-test-$service_name"
  mariadb --user=root < "$temporary_directory/$service_name.sql"
  install -o root -g "$service_account" -m 0640 \
    "$temporary_directory/$service_name.env" "$credential_root/$service_name.env"
  printf 'Created isolated database and least-privilege account for %s.\n' "$service_name"
done

printf '%s\n' 'No migration or data import was performed.'
