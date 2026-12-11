#!/usr/bin/env bash
set -euo pipefail

fail() {
  printf 'LOCAL-TEST build ACL preparation stopped: %s\n' "$1" >&2
  exit 1
}

[[ $# -ge 5 ]] || fail "Usage: $0 APPLICATION_ROOT RELEASES_ROOT BUILD_ROOT RELEASE_STAGE SERVICE_ACCOUNT..."
application_root="$1"
releases_root="$2"
build_root="$3"
release_stage="$4"
shift 4

[[ -d "$application_root" && ! -L "$application_root" ]] || fail "Application root is missing or is a symlink."
[[ -d "$releases_root" && ! -L "$releases_root" ]] || fail "Releases root is missing or is a symlink."
[[ -d "$build_root" && ! -L "$build_root" ]] || fail "Build root is missing or is a symlink."
[[ -d "$release_stage" && ! -L "$release_stage" ]] || fail "Release stage is missing or is a symlink."
[[ -d "$release_stage/services" && ! -L "$release_stage/services" ]] \
  || fail "Release services directory is missing or is a symlink."
[[ -d "$release_stage/frontend" && ! -L "$release_stage/frontend" ]] \
  || fail "Release frontend directory is missing or is a symlink."
[[ -d "$build_root/composer" && ! -L "$build_root/composer" ]] \
  || fail "Temporary Composer directory is missing or is a symlink."
[[ "$(dirname "$(readlink -f -- "$build_root")")" == "$(readlink -f -- "$releases_root")" ]] \
  || fail "The temporary build root must be a direct child of the LOCAL-TEST releases root."
[[ "$(dirname "$(readlink -f -- "$release_stage")")" == "$(readlink -f -- "$build_root")" ]] \
  || fail "The release stage must be a direct child of its temporary build root."
command -v setfacl >/dev/null || fail "The acl package is required."
command -v getent >/dev/null || fail "The getent command is required."
command -v runuser >/dev/null || fail "The runuser command is required."
getent passwd www-data >/dev/null || fail "The Nginx www-data account is missing."

grant_traversal_if_missing() {
  local account_name="$1"
  local directory_path="$2"
  local ancestor_path

  ancestor_path="$directory_path"
  while [[ "$ancestor_path" != / ]]; do
    if ! (cd / && runuser -u "$account_name" -- test -x "$ancestor_path"); then
      setfacl -m "u:$account_name:x" "$ancestor_path"
    fi
    ancestor_path="$(dirname "$ancestor_path")"
  done
}

grant_traversal_if_missing www-data "$application_root"
grant_traversal_if_missing www-data "$releases_root"
grant_traversal_if_missing www-data "$build_root"
grant_traversal_if_missing www-data "$release_stage"
grant_traversal_if_missing www-data "$release_stage/services"
grant_traversal_if_missing www-data "$release_stage/frontend"
for service_account in "$@"; do
  [[ "$service_account" =~ ^vct-local-test-[a-z]+$ ]] \
    || fail "Unexpected LOCAL-TEST service account name: $service_account."
  getent passwd "$service_account" >/dev/null \
    || fail "LOCAL-TEST service account is missing: $service_account."
  grant_traversal_if_missing "$service_account" "$application_root"
  grant_traversal_if_missing "$service_account" "$releases_root"
  grant_traversal_if_missing "$service_account" "$build_root"
  grant_traversal_if_missing "$service_account" "$release_stage"
  grant_traversal_if_missing "$service_account" "$release_stage/services"
  grant_traversal_if_missing "$service_account" "$build_root/composer"
done
