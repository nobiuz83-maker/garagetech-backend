#!/usr/bin/env bash
set -euo pipefail

readonly application_root="/srv/garagetech-local-test"
readonly configuration_root="/etc/vicartech-local-test"
readonly repository_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
readonly source_root="$repository_root/infrastructure/local-test"
readonly pool_template="$source_root/php-fpm/pool.conf.template"
readonly legacy_account_prefix="vicartech-local-test-"
readonly account_prefix="vct-local-test-"
readonly service_names=(auth clients appointments interventions inventory billing accounting company)

fail() {
  printf 'LOCAL-TEST PHP-FPM setup stopped: %s\n' "$1" >&2
  exit 1
}

render_pool_configuration() {
  local service_name="$1"
  local account_name="$2"
  local destination_file="$3"

  sed \
    -e "s|LOCAL_TEST_ACCOUNT|$account_name|g" \
    -e "s|SERVICE_NAME|$service_name|g" \
    "$pool_template" > "$destination_file"
}

read_group_record() {
  local group_name="$1"
  local group_record

  group_record="$(getent group "$group_name")" || return 1
  IFS=: read -r _group_name _group_password group_id group_members <<< "$group_record"
  printf '%s\t%s\n' "$group_id" "$group_members"
}

preflight_system_identity() {
  local service_name="$1"
  local account_name="$account_prefix$service_name"
  local legacy_account_name="$legacy_account_prefix$service_name"
  local account_name_length="${#account_name}"
  local new_user_exists=false
  local old_user_exists=false
  local new_group_exists=false
  local old_group_exists=false
  local selected_user_name=""
  local selected_group_name=""
  local user_record
  local primary_group_id
  local home_directory
  local login_shell
  local group_record
  local group_id
  local group_members
  local primary_group_users
  local supplementary_groups

  [[ "$account_name_length" -le 32 ]] \
    || fail "The LOCAL-TEST system identity exceeds Linux's 32-character name limit: $account_name ($account_name_length)."
  [[ "$account_name" =~ ^[a-z_][a-z0-9_-]*$ ]] \
    || fail "The LOCAL-TEST system identity contains unsupported characters: $account_name."

  getent passwd "$account_name" >/dev/null && new_user_exists=true
  getent passwd "$legacy_account_name" >/dev/null && old_user_exists=true
  getent group "$account_name" >/dev/null && new_group_exists=true
  getent group "$legacy_account_name" >/dev/null && old_group_exists=true

  [[ "$new_user_exists" == false || "$old_user_exists" == false ]] \
    || fail "Both legacy and new LOCAL-TEST users exist for $service_name; no account was changed."
  [[ "$new_group_exists" == false || "$old_group_exists" == false ]] \
    || fail "Both legacy and new LOCAL-TEST groups exist for $service_name; no group was changed."

  if [[ "$new_user_exists" == true ]]; then
    selected_user_name="$account_name"
  elif [[ "$old_user_exists" == true ]]; then
    selected_user_name="$legacy_account_name"
  fi
  if [[ "$new_group_exists" == true ]]; then
    selected_group_name="$account_name"
  elif [[ "$old_group_exists" == true ]]; then
    selected_group_name="$legacy_account_name"
  fi

  if [[ -n "$selected_user_name" ]]; then
    user_record="$(getent passwd "$selected_user_name")"
    IFS=: read -r _user_name _password _user_id primary_group_id _user_info home_directory login_shell \
      <<< "$user_record"
    [[ -n "$selected_group_name" ]] \
      || fail "LOCAL-TEST user $selected_user_name exists without its matching group; no account was changed."
    group_record="$(read_group_record "$selected_group_name")" \
      || fail "LOCAL-TEST group $selected_group_name could not be read."
    IFS=$'\t' read -r group_id group_members <<< "$group_record"
    [[ "$primary_group_id" == "$group_id" && "$home_directory" == /nonexistent \
      && "$login_shell" == /usr/sbin/nologin ]] \
      || fail "Existing LOCAL-TEST identity $selected_user_name does not match its isolated service-account profile."

    primary_group_users="$(getent passwd | awk -F: -v expected_group_id="$group_id" \
      '$4 == expected_group_id { if (users != "") users = users ","; users = users $1 } END { print users }')"
    [[ "$primary_group_users" == "$selected_user_name" ]] \
      || fail "Group $selected_group_name has unexpected primary-account users: $primary_group_users."
    [[ -z "$group_members" ]] \
      || fail "Group $selected_group_name has unexpected supplementary members: $group_members."
    supplementary_groups="$(id -nG "$selected_user_name")"
    [[ "$supplementary_groups" == "$selected_group_name" ]] \
      || fail "LOCAL-TEST user $selected_user_name has unexpected supplementary groups: $supplementary_groups."
  elif [[ -n "$selected_group_name" ]]; then
    group_record="$(read_group_record "$selected_group_name")" \
      || fail "LOCAL-TEST group $selected_group_name could not be read."
    IFS=$'\t' read -r group_id group_members <<< "$group_record"
    primary_group_users="$(getent passwd | awk -F: -v expected_group_id="$group_id" \
      '$4 == expected_group_id { if (users != "") users = users ","; users = users $1 } END { print users }')"
    [[ -z "$primary_group_users" && -z "$group_members" ]] \
      || fail "Orphan LOCAL-TEST group $selected_group_name has members; no identity was changed."
  fi
}

preflight_pool_configuration() {
  local service_name="$1"
  local new_configuration="$temporary_root/new/$service_name.conf"
  local legacy_configuration="$temporary_root/legacy/$service_name.conf"
  local target_configuration="$configuration_root/php-fpm.d/$service_name.conf"
  local preserved_legacy_configuration="$target_configuration.pre-vct-account-migration"

  render_pool_configuration "$service_name" "$account_prefix$service_name" "$new_configuration"
  render_pool_configuration "$service_name" "$legacy_account_prefix$service_name" "$legacy_configuration"

  [[ ! -L "$target_configuration" ]] \
    || fail "Refusing to follow an existing symlink at $target_configuration."
  if [[ -e "$target_configuration" ]] \
    && ! cmp -s "$target_configuration" "$new_configuration" \
    && ! cmp -s "$target_configuration" "$legacy_configuration"; then
    fail "Existing LOCAL-TEST pool configuration is not a recognized old/new template: $target_configuration. It was preserved."
  fi

  [[ ! -L "$preserved_legacy_configuration" ]] \
    || fail "Refusing to follow an existing legacy configuration backup symlink: $preserved_legacy_configuration."
  if [[ -e "$preserved_legacy_configuration" ]] \
    && ! cmp -s "$preserved_legacy_configuration" "$legacy_configuration"; then
    fail "An existing LOCAL-TEST migration backup differs from the expected old pool template: $preserved_legacy_configuration."
  fi
}

install_pool_configuration() {
  local service_name="$1"
  local new_configuration="$temporary_root/new/$service_name.conf"
  local legacy_configuration="$temporary_root/legacy/$service_name.conf"
  local target_configuration="$configuration_root/php-fpm.d/$service_name.conf"
  local preserved_legacy_configuration="$target_configuration.pre-vct-account-migration"

  if [[ -e "$target_configuration" ]] && cmp -s "$target_configuration" "$new_configuration"; then
    return
  fi

  if [[ -e "$target_configuration" ]] && cmp -s "$target_configuration" "$legacy_configuration"; then
    if [[ ! -e "$preserved_legacy_configuration" ]]; then
      cp -a -- "$target_configuration" "$preserved_legacy_configuration"
    fi
    printf 'Preserved the previous LOCAL-TEST pool file at %s\n' "$preserved_legacy_configuration"
  fi

  install -o root -g root -m 0640 "$new_configuration" "$target_configuration"
}

[[ "$(id -u)" -eq 0 ]] || fail "Run this LOCAL-TEST setup with sudo."
[[ -x /usr/sbin/php-fpm8.3 ]] || fail "PHP-FPM 8.3 is not installed."
[[ -x /usr/sbin/setfacl ]] || command -v setfacl >/dev/null || fail "The acl package is required for LOCAL-TEST release permissions."
if systemctl is-active --quiet vicartech-local-test-php-fpm.service; then
  fail "The dedicated LOCAL-TEST PHP-FPM unit is active; stop for a separately reviewed maintenance window before changing pools."
fi

temporary_root="$(mktemp -d /run/vicartech-local-test-pools.XXXXXX)"
trap 'rm -rf -- "$temporary_root"' EXIT
install -d -o root -g root -m 0700 "$temporary_root/new" "$temporary_root/legacy"

for service_name in "${service_names[@]}"; do
  preflight_system_identity "$service_name"
  preflight_pool_configuration "$service_name"
done

for configuration_path in \
  "$source_root/php-fpm/php-fpm.conf" \
  "$source_root/systemd/vicartech-local-test-php-fpm.service"; do
  if [[ -e "$configuration_path" ]]; then
    target_path="/etc/systemd/system/$(basename "$configuration_path")"
    if [[ "$configuration_path" == *php-fpm.conf ]]; then
      target_path="$configuration_root/php-fpm.conf"
    fi
    [[ ! -L "$target_path" ]] || fail "Refusing to follow an existing LOCAL-TEST configuration symlink: $target_path."
    [[ ! -e "$target_path" ]] || cmp -s "$configuration_path" "$target_path" \
      || fail "Existing LOCAL-TEST configuration differs from its template and was preserved: $target_path."
  fi
done

install -d -o root -g root -m 0755 "$application_root/releases" "$application_root/apps" "$application_root/deployments"
install -d -o root -g root -m 0755 "$application_root/shared"
install -d -o root -g root -m 0711 "$configuration_root" "$configuration_root/services"
install -d -o root -g root -m 0750 "$configuration_root/php-fpm.d" /var/log/vicartech-local-test

for service_name in "${service_names[@]}"; do
  account_name="$account_prefix$service_name"
  legacy_account_name="$legacy_account_prefix$service_name"

  if getent group "$legacy_account_name" >/dev/null; then
    groupmod --new-name "$account_name" "$legacy_account_name"
    printf 'Renamed the existing LOCAL-TEST group %s to %s without changing its GID.\n' \
      "$legacy_account_name" "$account_name"
  elif ! getent group "$account_name" >/dev/null; then
    groupadd --system "$account_name"
  fi

  if getent passwd "$legacy_account_name" >/dev/null; then
    usermod --login "$account_name" "$legacy_account_name"
    printf 'Renamed the existing LOCAL-TEST user %s to %s without changing its UID.\n' \
      "$legacy_account_name" "$account_name"
  elif ! getent passwd "$account_name" >/dev/null; then
    useradd --system --gid "$account_name" --home-dir /nonexistent --shell /usr/sbin/nologin "$account_name"
  fi

  IFS=: read -r _user_name _password _user_id primary_group_id _user_info home_directory login_shell \
    <<< "$(getent passwd "$account_name")"
  expected_group_id="$(getent group "$account_name" | cut -d: -f3)"
  [[ "$primary_group_id" == "$expected_group_id" && "$home_directory" == /nonexistent \
    && "$login_shell" == /usr/sbin/nologin ]] \
    || fail "LOCAL-TEST identity $account_name changed after the read-only preflight; stop for review."

  install -d -o "$account_name" -g "$account_name" -m 0750 \
    "$application_root/shared/storage/$service_name" \
    "$application_root/shared/storage/$service_name/app" \
    "$application_root/shared/storage/$service_name/framework" \
    "$application_root/shared/storage/$service_name/framework/cache" \
    "$application_root/shared/storage/$service_name/framework/cache/data" \
    "$application_root/shared/storage/$service_name/framework/sessions" \
    "$application_root/shared/storage/$service_name/framework/views" \
    "$application_root/shared/storage/$service_name/logs" \
    "$application_root/shared/logs/$service_name"

  install_pool_configuration "$service_name"
done

install -o root -g root -m 0640 "$source_root/php-fpm/php-fpm.conf" "$configuration_root/php-fpm.conf"
install -o root -g root -m 0644 \
  "$source_root/systemd/vicartech-local-test-php-fpm.service" \
  /etc/systemd/system/vicartech-local-test-php-fpm.service

systemctl daemon-reload

printf '%s\n' 'Eight vct-local-test users, groups, persistent storage directories, and isolated FPM pools are configured.'
printf '%s\n' 'Any old auth/clients accounts were renamed in place; their UID/GID and owned data were preserved.'
printf '%s\n' 'Legacy pool configurations, when found, were copied to .pre-vct-account-migration backups before updating.'
printf '%s\n' 'No existing account or data file was deleted. The standard PHP-FPM unit and www pool were not changed.'
printf '%s\n' 'Pool configuration is prepared but not validated: each chdir target must exist in the activated first release.'
printf '%s\n' 'Run validate-php-pools.sh only after the first release and all eight app links are active.'
