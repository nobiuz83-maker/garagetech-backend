#!/usr/bin/env bash
set -euo pipefail

readonly application_root="/srv/garagetech-local-test"
readonly releases_root="$application_root/releases"
readonly configuration_root="/etc/vicartech-local-test"
readonly environment_root="$configuration_root/services"
readonly database_root="$configuration_root/database"
readonly key_root="$configuration_root/keys"
readonly pki_root="$configuration_root/pki"
readonly gateway_client_key="$pki_root/gateway/client.key"
readonly php_fpm_unit="$(dirname "${BASH_SOURCE[0]}")/../systemd/vicartech-local-test-php-fpm.service"
readonly nginx_unit="$(dirname "${BASH_SOURCE[0]}")/../systemd/vicartech-local-test-nginx.service"
readonly service_names=(auth clients appointments interventions inventory billing accounting company)

fail() {
  printf 'LOCAL-TEST release permission validation stopped: %s\n' "$1" >&2
  exit 1
}

diagnose_path() {
  local path="$1"
  local resolved_path

  printf '\nPermission path diagnosis: %s\n' "$path" >&2
  namei -l "$path" >&2 || true
  resolved_path="$(readlink -f -- "$path" 2>/dev/null || true)"
  if [[ -n "$resolved_path" ]]; then
    getfacl -p -- "$resolved_path" >&2 || true
  fi
}

require_access() {
  local account_name="$1"
  local access_mode="$2"
  local path="$3"

  if ! (cd / && runuser -u "$account_name" -- test "$access_mode" "$path"); then
    diagnose_path "$path"
    fail "$account_name cannot satisfy test $access_mode for $path."
  fi
}

require_readable_tree() {
  local account_name="$1"
  local tree_root="$2"
  local excluded_directory="${3:-}"
  local inaccessible_path
  local -a find_expression

  if [[ -n "$excluded_directory" ]]; then
    find_expression=("$tree_root" -path "$excluded_directory" -prune -o -type f ! -readable -print -quit)
  else
    find_expression=("$tree_root" -type f ! -readable -print -quit)
  fi
  if ! inaccessible_path="$(cd / && runuser -u "$account_name" -- find "${find_expression[@]}")"; then
    diagnose_path "$tree_root"
    fail "$account_name could not traverse $tree_root."
  fi
  if [[ -n "$inaccessible_path" ]]; then
    diagnose_path "$inaccessible_path"
    fail "$account_name cannot read a file in $tree_root: $inaccessible_path."
  fi
}

require_traversable_tree() {
  local account_name="$1"
  local tree_root="$2"
  local inaccessible_path

  if ! inaccessible_path="$(cd / && runuser -u "$account_name" -- find "$tree_root" -type d ! -executable -print -quit)"; then
    diagnose_path "$tree_root"
    fail "$account_name could not traverse $tree_root."
  fi
  if [[ -n "$inaccessible_path" ]]; then
    diagnose_path "$inaccessible_path"
    fail "$account_name cannot traverse a directory in $tree_root: $inaccessible_path."
  fi
}

require_readonly_tree() {
  local account_name="$1"
  local tree_root="$2"
  local excluded_directory="${3:-}"
  local writable_path
  local -a find_expression

  if [[ -n "$excluded_directory" ]]; then
    find_expression=("$tree_root" -path "$excluded_directory" -prune -o \
      \( -type d -o -type f \) -writable -print -quit)
  else
    find_expression=("$tree_root" \( -type d -o -type f \) -writable -print -quit)
  fi
  if ! writable_path="$(cd / && runuser -u "$account_name" -- find "${find_expression[@]}")"; then
    diagnose_path "$tree_root"
    fail "$account_name could not verify write protection for $tree_root."
  fi
  if [[ -n "$writable_path" ]]; then
    diagnose_path "$writable_path"
    fail "$account_name can write protected release content: $writable_path."
  fi
}

require_root_owned_readonly_tree() {
  local tree_root="$1"
  local unsafe_path

  unsafe_path="$(find "$tree_root" \( -type d -o -type f \) \
    \( ! -user root -o -perm /022 \) -print -quit)"
  [[ -z "$unsafe_path" ]] \
    || fail "Protected read-only content is not root-owned or is writable by a non-root account: $unsafe_path."
}

require_private_code_permissions() {
  local service_account="$1"
  local service_path="$2"
  local cache_path="$3"
  local release_phase="$4"
  local unsafe_path

  unsafe_path="$(find "$service_path" -path "$cache_path" -prune -o \
    \( -type d -o -type f \) \( ! -user root -o -perm /022 \) -print -quit)"
  [[ -z "$unsafe_path" ]] \
    || fail "Application code is not root-owned and write-protected from non-root users: $unsafe_path."

  if [[ "$release_phase" == stage ]]; then
    unsafe_path="$(find "$cache_path" \( -type d -o -type f \) \
      \( ! -user "$service_account" -o ! -group "$service_account" -o -perm /007 \) -print -quit)"
    [[ -z "$unsafe_path" ]] \
      || fail "A staged bootstrap/cache entry is not private to its service account: $unsafe_path."
  else
    unsafe_path="$(find "$cache_path" \( -type d -o -type f \) \
      \( ! -user root -o ! -group "$service_account" -o -perm /027 \) -print -quit)"
    [[ -z "$unsafe_path" ]] \
      || fail "A published bootstrap/cache entry is not root-owned, service-readable, and write-protected: $unsafe_path."
  fi
}

require_account_files_private() {
  local account_name="$1"
  local service_name="$2"
  local other_service
  local other_file
  local other_database_file
  local other_cache
  local other_storage
  local other_log_directory
  local other_key_file
  local gateway_key="$pki_root/gateway/client.key"
  local own_server_key="$pki_root/$service_name-service/server.key"

  if (cd / && runuser -u "$account_name" -- test -r "$gateway_key"); then
    diagnose_path "$gateway_key"
    fail "$account_name can read the Gateway private key."
  fi
  if (cd / && runuser -u "$account_name" -- test -r "$own_server_key"); then
    diagnose_path "$own_server_key"
    fail "$account_name can read its Nginx-only server private key."
  fi

  for other_service in "${service_names[@]}"; do
    [[ "$other_service" == "$service_name" ]] && continue
    other_file="$environment_root/$other_service.env"
    other_database_file="$database_root/$other_service.env"
    other_cache="$release_path/services/$other_service-service/bootstrap/cache"
    other_storage="$application_root/shared/storage/$other_service"
    other_log_directory="$application_root/shared/logs/$other_service"
    if (cd / && runuser -u "$account_name" -- test -r "$other_file"); then
      diagnose_path "$other_file"
      fail "$account_name can read another service's environment file: $other_file."
    fi
    if (cd / && runuser -u "$account_name" -- test -r "$other_database_file"); then
      diagnose_path "$other_database_file"
      fail "$account_name can read another service's database credentials: $other_database_file."
    fi
    if [[ -d "$other_cache" ]] && (cd / && runuser -u "$account_name" -- test -r "$other_cache"); then
      diagnose_path "$other_cache"
      fail "$account_name can read another service's Laravel cache: $other_cache."
    fi
    for private_path in "$other_storage" "$other_log_directory"; do
      if (cd / && runuser -u "$account_name" -- test -x "$private_path"); then
        diagnose_path "$private_path"
        fail "$account_name can traverse another service's private data path: $private_path."
      fi
    done

    while IFS= read -r -d '' other_key_file; do
      if (cd / && runuser -u "$account_name" -- test -r "$other_key_file"); then
        diagnose_path "$other_key_file"
        fail "$account_name can read another service's private key: $other_key_file."
      fi
    done < <(find "$key_root/$other_service" "$pki_root/$other_service-service" \
      -type f \( -name '*.key' \) -print0 2>/dev/null)
  done
}

validate_service_environment_paths() {
  local account_name="$1"
  local service_name="$2"
  local environment_path="$3"
  local environment_entry
  local secret_variable
  local referenced_path
  local -a environment_entries

  mapfile -t environment_entries < <(awk -F= \
    '$1 ~ /(_FILE|_PATH)$/ && $2 ~ /^\/etc\/vicartech-local-test\/(keys|pki)\// { print $1 "\t" $2 }' \
    "$environment_path")
  for environment_entry in "${environment_entries[@]}"; do
    IFS=$'\t' read -r secret_variable referenced_path <<< "$environment_entry"
    require_access "$account_name" -r "$referenced_path"
    if [[ "$secret_variable" =~ (_CA_FILE|_CERT_FILE|_CERTIFICATE_FILE)$ ]] \
      && openssl x509 -in "$referenced_path" -noout >/dev/null 2>&1; then
      printf 'Public certificate reference for %s: %s=%s\n' \
        "$service_name" "$secret_variable" "$referenced_path"
      continue
    fi
    if (cd / && runuser -u www-data -- test -r "$referenced_path"); then
      diagnose_path "$referenced_path"
      fail "Nginx www-data can read private key material referenced by $service_name $secret_variable: $referenced_path."
    fi
  done
}

[[ "$(id -u)" -eq 0 ]] || fail "Run this permission validation with sudo."
[[ $# -eq 2 && ( "$1" == preflight || "$1" == stage || "$1" == published || "$1" == active ) ]] \
  || fail "Usage: $0 preflight|stage|published|active RELEASE_PATH"
release_phase="$1"
command -v runuser >/dev/null || fail "The runuser command is required."
command -v namei >/dev/null || fail "The namei command is required."
command -v getfacl >/dev/null || fail "The getfacl command is required."
command -v openssl >/dev/null || fail "OpenSSL is required to validate public certificate references."
getent passwd www-data >/dev/null || fail "The Nginx www-data account is missing."
[[ -s "$gateway_client_key" ]] || fail "The LOCAL-TEST Gateway mTLS client key is missing."
[[ "$(stat -c '%U:%G:%a' "$gateway_client_key")" == root:root:600 ]] \
  || fail "The Gateway mTLS client key must be root:root 0600 so the Nginx worker account cannot read it. Preserve its contents and correct its owner/mode before continuing."

release_path="$2"
[[ -d "$release_path" && ! -L "$release_path" ]] || fail "Release path is missing or is a symlink: $release_path."
release_path="$(readlink -f -- "$release_path")"
[[ "$release_path" == "$releases_root/"* ]] || fail "Release path is outside LOCAL-TEST: $release_path."
frontend_path="$release_path/frontend"
build_root="$(dirname "$release_path")"
if [[ "$release_phase" == preflight ]]; then
  [[ "$(basename "$release_path")" == release && "$(basename "$build_root")" == .build.* ]] \
    || fail "The preflight path is not an isolated LOCAL-TEST temporary release."
  [[ -d "$release_path/services" && -d "$frontend_path" ]] \
    || fail "The temporary release service/frontend directories are missing."
else
  [[ -s "$frontend_path/index.html" ]] || fail "The React index.html is missing or empty."
fi
if [[ "$release_phase" == active ]]; then
  [[ -L "$application_root/current" \
    && "$(readlink -f -- "$application_root/current")" == "$release_path" ]] \
    || fail "The current LOCAL-TEST link does not point to the release being checked."
  require_access www-data -r "$application_root/current/frontend/index.html"
  require_access www-data -x "$application_root/current/frontend"
fi

[[ -f "$php_fpm_unit" && -f "$nginx_unit" ]] || fail "The LOCAL-TEST systemd unit templates are missing."
grep -Fq 'ProtectSystem=strict' "$php_fpm_unit" \
  && grep -Fq 'ReadWritePaths=/run/php /var/log/vicartech-local-test /srv/garagetech-local-test/shared' "$php_fpm_unit" \
  || fail "PHP-FPM systemd write access must remain limited to runtime, logs, and shared storage."
grep -Fq 'ProtectSystem=strict' "$nginx_unit" \
  && grep -Fq 'ReadOnlyPaths=/srv/garagetech-local-test' "$nginx_unit" \
  && grep -Fq 'ReadWritePaths=/run /var/log/vicartech-local-test' "$nginx_unit" \
  || fail "Nginx systemd access must keep application files read-only."

if [[ "$release_phase" == preflight ]]; then
  composer_binary="$(command -v composer)"
  php_binary="$(command -v php)"
  [[ -x "$composer_binary" && -x "$php_binary" ]] || fail "Composer or PHP CLI is unavailable."
  composer_root="$build_root/composer"
  services_root="$release_path/services"
  for shared_path in /srv "$application_root" "$releases_root" "$build_root" "$release_path" \
    "$services_root" "$frontend_path"; do
    require_access www-data -x "$shared_path"
  done
  for acl_path in "$build_root" "$release_path" "$services_root"; do
    acl_entries="$(getfacl -cp -- "$acl_path")"
    grep -Eq '^user:www-data:--x$' <<< "$acl_entries" \
      || fail "The www-data traversal ACL is missing on $acl_path."
    grep -Eq '^mask::[rwx-]*x[rwx-]*$' <<< "$(grep '^mask::' <<< "$acl_entries")" \
      || fail "The ACL mask removes www-data traversal on $acl_path."
  done
  if (cd / && runuser -u www-data -- test -x "$composer_root"); then
    fail "Nginx www-data can traverse the temporary Composer dependency/cache directory."
  fi

  for service_name in "${service_names[@]}"; do
    account_name="vct-local-test-$service_name"
    service_path="$release_path/services/$service_name-service"
    cache_path="$service_path/bootstrap/cache"
    composer_home="$build_root/composer/$service_name"
    environment_path="$environment_root/$service_name.env"
    storage_path="$application_root/shared/storage/$service_name"

    [[ -d "$service_path" && ! -L "$service_path" && -d "$cache_path" && -d "$composer_home" ]] \
      || fail "The temporary paths for $service_name are incomplete."
    for directory_path in /srv "$application_root" "$releases_root" "$build_root" "$release_path" \
      "$services_root" "$service_path" "$composer_root" "$composer_home"; do
      require_access "$account_name" -x "$directory_path"
    done
    if (cd / && runuser -u www-data -- test -x "$composer_home"); then
      fail "Nginx www-data can traverse the $service_name Composer home/cache directory."
    fi
    for writable_path in "$service_path" "$cache_path" "$composer_home" "$storage_path" \
      "$storage_path/app" "$storage_path/framework/cache/data" "$storage_path/framework/sessions" \
      "$storage_path/framework/views" "$storage_path/logs" "$application_root/shared/logs/$service_name"; do
      require_access "$account_name" -w "$writable_path"
    done
    for file_path in "$service_path/artisan" "$service_path/composer.lock" "$service_path/.env" "$environment_path"; do
      require_access "$account_name" -r "$file_path"
    done
    require_access "$account_name" -x "$composer_binary"
    require_access "$account_name" -x "$php_binary"
    for private_path in "$environment_path" "$database_root/$service_name.env"; do
      if (cd / && runuser -u www-data -- test -r "$private_path"); then
        fail "Nginx www-data can read a private $service_name environment or database credential file."
      fi
    done
    for private_path in "$key_root/$service_name" "$pki_root/$service_name-service"; do
      while IFS= read -r -d '' private_key_path; do
        if (cd / && runuser -u www-data -- test -r "$private_key_path"); then
          fail "Nginx www-data can read a $service_name private key: $private_key_path."
        fi
      done < <(find "$private_path" -type f -name '*.key' -print0 2>/dev/null)
    done
    if (cd / && runuser -u www-data -- test -r "$pki_root/gateway/client.key"); then
      fail "Nginx www-data can read the Gateway mTLS private key."
    fi
    if (cd / && runuser -u www-data -- test -r "$cache_path"); then
      fail "Nginx www-data can read the private $service_name Laravel cache."
    fi

    validate_service_environment_paths "$account_name" "$service_name" "$environment_path"
    require_account_files_private "$account_name" "$service_name"

    printf 'Composer permission preflight passed for %s (%s).\n' "$service_name" "$account_name"
    namei -l /srv "$application_root" "$releases_root" "$build_root" \
      "$release_path" "$services_root" "$service_path" "$composer_root" "$composer_home"
  done

  printf '\nTemporary build ACL summary:\n'
  getfacl -cp -- "$application_root" "$releases_root" "$build_root" "$release_path" \
    "$release_path/services" "$frontend_path" "$build_root/composer"
  printf '%s\n' 'Temporary traversal and account privacy preflight passed before Composer.'
  exit 0
fi

frontend_acl="$(getfacl -cp -- "$frontend_path")"
grep -Eq '^user:www-data:r-x$' <<< "$frontend_acl" \
  && grep -Eq '^mask::r-x$' <<< "$frontend_acl" \
  || fail "The frontend ACL or its mask does not grant www-data read/traverse access."

for shared_path in /srv "$application_root" "$releases_root" "$release_path" "$frontend_path"; do
  require_access www-data -x "$shared_path"
done
require_access www-data -r "$frontend_path/index.html"
require_traversable_tree www-data "$frontend_path"
require_readable_tree www-data "$frontend_path"
require_readonly_tree www-data "$frontend_path"
require_root_owned_readonly_tree "$frontend_path"

for service_name in "${service_names[@]}"; do
  account_name="vct-local-test-$service_name"
  service_path="$release_path/services/$service_name-service"
  application_link="$application_root/apps/$service_name"
  cache_path="$service_path/bootstrap/cache"
  environment_path="$environment_root/$service_name.env"
  storage_path="$application_root/shared/storage/$service_name"

  [[ -d "$service_path" && ! -L "$service_path" ]] || fail "The Laravel application is missing for $service_name."
  for directory_path in /srv "$application_root" "$releases_root" "$release_path" \
    "$release_path/services" "$service_path"; do
    require_access "$account_name" -x "$directory_path"
  done
  if [[ "$release_phase" == active ]]; then
    [[ -L "$application_link" && "$(readlink "$application_link")" == "../current/services/$service_name-service" \
      && "$(readlink -f -- "$application_link")" == "$service_path" ]] \
      || fail "The active application link for $service_name does not resolve to this release."
    require_access "$account_name" -x "$application_link"
    require_access "$account_name" -r "$application_link/artisan"
    require_access "$account_name" -r "$application_link/vendor/autoload.php"
    require_access "$account_name" -r "$application_link/bootstrap/app.php"
    require_access "$account_name" -r "$application_link/public/index.php"
  fi
  [[ -L "$service_path/.env" && "$(readlink "$service_path/.env")" == "$environment_path" ]] \
    || fail "The $service_name .env link does not target its private LOCAL-TEST environment."
  [[ -L "$service_path/storage" && "$(readlink "$service_path/storage")" == "$storage_path" ]] \
    || fail "The $service_name storage link does not target its isolated persistent storage."
  [[ "$(stat -c '%U:%G:%a' "$environment_path")" == "root:$account_name:640" ]] \
    || fail "$service_name environment ownership or mode is not root:$account_name 0640."
  [[ "$(stat -c '%U:%G' "$storage_path")" == "$account_name:$account_name" ]] \
    || fail "$service_name storage ownership does not match its service account."
  require_private_code_permissions "$account_name" "$service_path" "$cache_path" "$release_phase"

  for directory_path in "$service_path" "$service_path/vendor" "$service_path/bootstrap" \
    "$service_path/public" "$cache_path" "$storage_path" "$storage_path/app" \
    "$storage_path/framework" "$storage_path/framework/cache" \
    "$storage_path/framework/cache/data" \
    "$storage_path/framework/sessions" "$storage_path/framework/views" "$storage_path/logs"; do
    require_access "$account_name" -x "$directory_path"
  done
  for file_path in "$service_path/artisan" "$service_path/vendor/autoload.php" \
    "$service_path/bootstrap/app.php" "$service_path/public/index.php" "$environment_path"; do
    require_access "$account_name" -r "$file_path"
  done
  require_access "$account_name" -r "$cache_path"
  if [[ "$release_phase" == stage ]]; then
    require_access "$account_name" -w "$cache_path"
  else
    require_access "$account_name" -r "$cache_path/config.php"
  fi
  for writable_path in "$storage_path" "$storage_path/app" \
    "$storage_path/framework/cache" "$storage_path/framework/cache/data" \
    "$storage_path/framework/sessions" "$storage_path/framework/views" \
    "$storage_path/logs" "$application_root/shared/logs/$service_name"; do
    require_access "$account_name" -w "$writable_path"
  done
  require_traversable_tree "$account_name" "$service_path"
  if [[ "$release_phase" == stage ]]; then
    require_readable_tree "$account_name" "$service_path" "$cache_path"
    require_readonly_tree "$account_name" "$service_path" "$cache_path"
  else
    require_readable_tree "$account_name" "$service_path"
    require_readonly_tree "$account_name" "$service_path"
  fi

  validate_service_environment_paths "$account_name" "$service_name" "$environment_path"
  require_account_files_private "$account_name" "$service_name"

  require_access www-data -x "$service_path"
  require_access www-data -x "$service_path/public"
  require_access www-data -r "$service_path/public/index.php"
  require_traversable_tree www-data "$service_path/public"
  require_readable_tree www-data "$service_path/public"

  printf '\nPermission trace for %s (%s):\n' "$service_name" "$account_name"
  namei -l "$service_path/vendor/autoload.php" "$service_path/bootstrap/app.php" \
    "$service_path/public/index.php" "$service_path/.env" "$service_path/storage" "$cache_path"
  if [[ "$release_phase" == active ]]; then
    namei -l "$application_link/vendor/autoload.php" "$application_link/bootstrap/app.php" \
      "$application_link/public/index.php"
  fi
  getfacl -cp -- "$service_path" "$service_path/vendor" "$service_path/vendor/autoload.php" \
    "$cache_path" "$environment_path" "$storage_path"
done

for service_name in "${service_names[@]}"; do
  environment_path="$environment_root/$service_name.env"
    release_cache_path="$release_path/services/$service_name-service/bootstrap/cache"
    for private_path in "$environment_path" "$database_root/$service_name.env" "$release_cache_path"; do
    if (cd / && runuser -u www-data -- test -r "$private_path"); then
      diagnose_path "$private_path"
      fail "Nginx www-data can read a private service environment file."
    fi
  done
  while IFS= read -r -d '' private_key_path; do
    if (cd / && runuser -u www-data -- test -r "$private_key_path"); then
      diagnose_path "$private_key_path"
      fail "Nginx www-data can read a microservice private key: $private_key_path."
    fi
  done < <(find "$key_root/$service_name" "$pki_root/$service_name-service" \
    -type f -name '*.key' -print0 2>/dev/null)
done
if (cd / && runuser -u www-data -- test -r "$pki_root/gateway/client.key"); then
  diagnose_path "$pki_root/gateway/client.key"
  fail "Nginx www-data can read the Gateway mTLS private key."
fi

printf '\nPermission trace for Nginx frontend access:\n'
namei -l "$frontend_path/index.html"
getfacl -cp -- "$application_root" "$releases_root" "$release_path" "$frontend_path" \
  "$frontend_path/index.html"
printf '\nAll eight LOCAL-TEST Laravel trees, private environments, shared storage, and Nginx frontend passed permission checks.\n'
