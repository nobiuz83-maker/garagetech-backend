#!/usr/bin/env bash
set -euo pipefail
umask 077

readonly application_root="/srv/garagetech-local-test"
readonly releases_root="$application_root/releases"
readonly configuration_root="/etc/vicartech-local-test"
readonly script_directory="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
readonly permission_validator="$script_directory/validate-release-permissions.sh"
readonly acl_preparer="$script_directory/prepare-build-acls.sh"
readonly pki_permission_validator="$script_directory/validate-local-pki-permissions.sh"
readonly auth_key_permission_validator="$script_directory/validate-local-auth-key-permissions.py"
readonly configuration_fingerprint_script="$script_directory/local_test_configuration_fingerprint.py"
readonly service_names=(auth clients appointments interventions inventory billing accounting company)
backend_root=""
frontend_build=""
readonly backend_repository="nobiuz83-maker/garagetech-backend"
readonly frontend_repository="nobiuz83-maker/garagetech-frontend"
readonly fix_branch="fix/company-service-architecture"

fail() {
  printf 'LOCAL-TEST release build stopped: %s\n' "$1" >&2
  exit 1
}

usage() {
  printf 'Usage: %s --backend-root PATH --frontend-build PATH\n' "$0" >&2
  exit 2
}

while (($# > 0)); do
  case "$1" in
    --backend-root)
      [[ $# -ge 2 ]] || usage
      backend_root="$2"
      shift 2
      ;;
    --frontend-build)
      [[ $# -ge 2 ]] || usage
      frontend_build="$2"
      shift 2
      ;;
    *) usage ;;
  esac
done

[[ "$(id -u)" -eq 0 ]] || fail "Run this release build with sudo after the frontend build succeeds."
[[ -n "$backend_root" && -d "$backend_root" ]] || usage
[[ -n "$frontend_build" && -d "$frontend_build" && -f "$frontend_build/index.html" ]] || fail "A completed React build with index.html is required."
backend_root="$(realpath "$backend_root")"
frontend_build="$(realpath "$frontend_build")"
frontend_source_root="$(git -C "$(dirname "$frontend_build")" rev-parse --show-toplevel 2>/dev/null || true)"
[[ -n "$frontend_source_root" && "$frontend_build" == "$frontend_source_root/dist" ]] \
  || fail "The frontend build must be dist from a Git worktree of the official frontend repository."
[[ "$(git -C "$backend_root" rev-parse --show-toplevel 2>/dev/null || true)" == "$backend_root" ]] \
  || fail "The backend root must be the root of a Git worktree."
backend_origin="$(git -C "$backend_root" remote get-url origin 2>/dev/null || true)"
frontend_origin="$(git -C "$frontend_source_root" remote get-url origin 2>/dev/null || true)"
[[ "$backend_origin" == "git@github.com:$backend_repository.git" \
  || "$backend_origin" == "https://github.com/$backend_repository.git" ]] \
  || fail "The backend worktree does not use the official ViCarTech repository."
[[ "$frontend_origin" == "git@github.com:$frontend_repository.git" \
  || "$frontend_origin" == "https://github.com/$frontend_repository.git" ]] \
  || fail "The frontend worktree does not use the official ViCarTech repository."
for source_root in "$backend_root" "$frontend_source_root"; do
  [[ "$(git -C "$source_root" branch --show-current)" == "$fix_branch" ]] \
    || fail "Both release sources must use $fix_branch."
  [[ -z "$(git -C "$source_root" status --porcelain=v1 --untracked-files=all)" ]] \
    || fail "Release sources must be clean Git worktrees."
  source_commit="$(git -C "$source_root" rev-parse HEAD)"
  remote_commit="$(git -C "$source_root" rev-parse "origin/$fix_branch" 2>/dev/null || true)"
  [[ "$source_commit" == "$remote_commit" ]] \
    || fail "Each release source must match its pushed origin/$fix_branch commit."
done
backend_commit="$(git -C "$backend_root" rev-parse HEAD)"
frontend_commit="$(git -C "$frontend_source_root" rev-parse HEAD)"
[[ -f "$frontend_build/.vicartech-source.json" && ! -L "$frontend_build/.vicartech-source.json" ]] \
  || fail "The frontend build provenance marker is missing or is a symbolic link."
python3 - "$frontend_build/.vicartech-source.json" "$frontend_repository" "$fix_branch" "$frontend_commit" <<'PY'
import json
import pathlib
import sys

source = json.loads(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8"))
expected = {"repository": sys.argv[2], "branch": sys.argv[3], "commit": sys.argv[4]}
if any(source.get(key) != value for key, value in expected.items()):
    raise SystemExit("The frontend build provenance does not match its clean FIX worktree.")
PY
[[ -f "$frontend_source_root/config/local-test/.env.local-test" \
  && ! -L "$frontend_source_root/config/local-test/.env.local-test" ]] \
  || fail "The dedicated frontend .env.local-test configuration is missing or is a symbolic link."
github_actor="${SUDO_USER:-}"
[[ -n "$github_actor" ]] || fail "Run with sudo from the authenticated GitHub CLI user's session (SUDO_USER is required)."
command -v gh >/dev/null || fail "GitHub CLI is required to verify pull request and CI provenance."
verify_pull_request_ci() {
  local repository="$1"
  local pull_request="$2"
  local expected_commit="$3"
  local actual_commit
  local run_id
  local jobs
  local required_check
  local check_status
  local -a required_checks

  actual_commit="$(runuser -u "$github_actor" -- gh pr view "$pull_request" --repo "$repository" --json baseRefName,headRefName,commits --jq '[.baseRefName, .headRefName, .commits[-1].oid] | @tsv')" \
    || fail "Unable to read PR #$pull_request in $repository as $github_actor."
  [[ "$actual_commit" == $'develop\t'"$fix_branch"$'\t'"$expected_commit" ]] \
    || fail "PR #$pull_request in $repository does not target develop at the exact release source commit."
  run_id="$(runuser -u "$github_actor" -- gh run list --repo "$repository" --workflow ci.yml \
    --limit 100 --json databaseId,headSha,event \
    --jq '[.[] | select(.headSha == "'"$expected_commit"'" and .event == "pull_request")] | .[0].databaseId // empty')" \
    || fail "Unable to find the PR CI run for #$pull_request in $repository."
  [[ -n "$run_id" ]] || fail "No pull_request CI run exists for commit $expected_commit in $repository."
  jobs="$(runuser -u "$github_actor" -- gh api "repos/$repository/actions/runs/$run_id/jobs?per_page=100" \
    --jq '.jobs[] | [.name, .conclusion] | @tsv')" \
    || fail "Unable to read CI jobs for run $run_id in $repository."
  if [[ "$repository" == "$backend_repository" ]]; then
    required_checks=('Resolve promotion target' 'Gitleaks secret scan')
    for component in root auth-service clients-service appointments-service interventions-service inventory-service billing-service accounting-service company-service; do
      required_checks+=("Composer validation ($component)" "Laravel tests ($component)" "Security tests ($component)")
    done
    for component in auth-service clients-service appointments-service interventions-service inventory-service billing-service accounting-service company-service; do
      required_checks+=("MariaDB migration and integration tests ($component)")
    done
  else
    required_checks=('TypeScript, tests, lint, and production build')
  fi
  for required_check in "${required_checks[@]}"; do
    check_status="$(awk -F '\t' -v check_name="$required_check" '$1 == check_name && $2 == "success" { found = 1 } END { print found ? "SUCCESS" : "MISSING" }' <<<"$jobs")"
    [[ "$check_status" == "SUCCESS" ]] \
      || fail "Required check '$required_check' is not successful for PR #$pull_request in $repository."
  done
}
verify_pull_request_ci "$backend_repository" 29 "$backend_commit"
verify_pull_request_ci "$frontend_repository" 5 "$frontend_commit"
[[ -d "$application_root/shared/storage" && -d "$configuration_root/services" ]] \
  || fail "Create LOCAL-TEST users, persistent storage, databases, and service environments first."
command -v composer >/dev/null || fail "Composer is required to install locked Laravel dependencies."
composer_path="$(command -v composer)"
command -v setfacl >/dev/null || fail "Install the acl package before preparing readable static releases."
command -v runuser >/dev/null || fail "The runuser command is required to build Laravel caches as each service account."
command -v getfacl >/dev/null || fail "The getfacl command is required to validate release permissions."
command -v namei >/dev/null || fail "The namei command is required to validate release path traversal."
[[ -f "$permission_validator" ]] || fail "The LOCAL-TEST release permission validator is missing."
[[ -f "$acl_preparer" ]] || fail "The LOCAL-TEST temporary-build ACL preparer is missing."
[[ -f "$pki_permission_validator" ]] || fail "The LOCAL-TEST PKI permission validator is missing."
[[ -f "$auth_key_permission_validator" ]] || fail "The LOCAL-TEST interservice HMAC key validator is missing."
[[ -f "$configuration_fingerprint_script" ]] || fail "The LOCAL-TEST configuration fingerprint tool is missing."

for service_name in "${service_names[@]}"; do
  getent passwd "vct-local-test-$service_name" >/dev/null \
    || fail "The LOCAL-TEST service account is missing: vct-local-test-$service_name."
  getent group "vct-local-test-$service_name" >/dev/null \
    || fail "The LOCAL-TEST service group is missing: vct-local-test-$service_name."
  service_source="$backend_root/services/$service_name-service"
  [[ -f "$service_source/artisan" && -f "$service_source/composer.lock" ]] \
    || fail "The $service_name source or composer.lock is missing."
  [[ -s "$configuration_root/services/$service_name.env" ]] \
    || fail "The private LOCAL-TEST environment is missing for $service_name."
  [[ -d "$application_root/shared/storage/$service_name" ]] \
    || fail "Persistent storage is missing for $service_name."
done

bash "$pki_permission_validator"
python3 "$auth_key_permission_validator"

while IFS= read -r -d '' existing_release; do
  existing_release_id="$(basename "$existing_release")"
  if [[ -L "$existing_release/.vicartech-release" || ! -f "$existing_release/.vicartech-release" \
    || "$(cat "$existing_release/.vicartech-release" 2>/dev/null || true)" != "$existing_release_id" ]]; then
    printf 'Preserving incomplete or unverified LOCAL-TEST SHA release: %s\n' "$existing_release" >&2
  fi
done < <(find "$releases_root" -mindepth 1 -maxdepth 1 -type d -regextype posix-extended \
  -regex '.*/[a-f0-9]{64}' -print0 2>/dev/null)

temporary_root="$(mktemp -d "$releases_root/.build.XXXXXX")"
trap 'rm -rf -- "$temporary_root"' EXIT
release_stage="$temporary_root/release"
install -d -o root -g root -m 0710 "$release_stage" "$release_stage/services"
install -d -o root -g root -m 0700 "$release_stage/frontend"
install -d -o root -g root -m 0710 "$temporary_root/composer"
bash "$acl_preparer" \
  "$application_root" "$releases_root" "$temporary_root" "$release_stage" \
  "${service_names[@]/#/vct-local-test-}"

cp -a "$frontend_build/." "$release_stage/frontend/"

shopt -s nullglob
stale_build_directories=("$releases_root"/.build.*)
if ((${#stale_build_directories[@]} > 1)); then
  printf '%s\n' 'Other interrupted LOCAL-TEST build directories were found and will be preserved:' >&2
  for stale_build_directory in "${stale_build_directories[@]}"; do
    [[ "$stale_build_directory" == "$temporary_root" ]] || printf '  %s\n' "$stale_build_directory" >&2
  done
fi

for service_name in "${service_names[@]}"; do
  service_source="$backend_root/services/$service_name-service"
  service_stage="$release_stage/services/$service_name-service"
  service_account="vct-local-test-$service_name"
  composer_home="$temporary_root/composer/$service_name"

  install -d -o "$service_account" -g "$service_account" -m 0750 "$service_stage" "$composer_home"
  tar \
    --exclude='./.env' \
    --exclude='./vendor' \
    --exclude='./storage' \
    --exclude='./bootstrap/cache/*' \
    -C "$service_source" -cf - . \
    | tar -C "$service_stage" -xf -
  [[ -f "$service_stage/artisan" && -f "$service_stage/composer.lock" ]] \
    || fail "The copied release is incomplete for $service_name."
  ln -s "$configuration_root/services/$service_name.env" "$service_stage/.env"
  ln -s "$application_root/shared/storage/$service_name" "$service_stage/storage"
  install -d -o "$service_account" -g "$service_account" -m 0750 \
    "$service_stage/bootstrap/cache"
  chown -R "$service_account:$service_account" "$service_stage"
done

printf '%s\n' "$backend_commit" > "$release_stage/backend-source-head.txt"
printf '%s\n' "$frontend_commit" > "$release_stage/frontend-source-head.txt"

bash "$permission_validator" preflight "$release_stage"

for service_name in "${service_names[@]}"; do
  service_account="vct-local-test-$service_name"
  service_stage="$release_stage/services/$service_name-service"
  composer_home="$temporary_root/composer/$service_name"
  (cd "$service_stage" && runuser -u "$service_account" -- env \
    HOME="$composer_home" \
    COMPOSER_HOME="$composer_home" \
    COMPOSER_CACHE_DIR="$composer_home/cache" \
    "$composer_path" install --no-dev --no-interaction --no-progress --prefer-dist --optimize-autoloader --no-scripts)
  (cd "$service_stage" && runuser -u "$service_account" -- env \
    HOME="$composer_home" \
    COMPOSER_HOME="$composer_home" \
    COMPOSER_CACHE_DIR="$composer_home/cache" \
    "$composer_path" check-platform-reqs --no-dev)
  (cd "$service_stage" && runuser -u "$service_account" -- \
    php artisan package:discover --ansi)
done

for service_name in "${service_names[@]}"; do
  service_account="vct-local-test-$service_name"
  service_stage="$release_stage/services/$service_name-service"
  cache_directory="$service_stage/bootstrap/cache"

  chown -R root:root "$service_stage"
  find "$service_stage" -path "$cache_directory" -prune -o -type d -exec chmod 0755 {} +
  find "$service_stage" -path "$cache_directory" -prune -o -type f -perm /111 -exec chmod 0755 {} +
  find "$service_stage" -path "$cache_directory" -prune -o -type f ! -perm /111 -exec chmod 0644 {} +
  chown -R "$service_account:$service_account" "$cache_directory"
  find "$cache_directory" -type d -exec chmod 0750 {} +
  find "$cache_directory" -type f -exec chmod 0600 {} +
done

chown -R root:root "$release_stage/frontend"
chmod -R a=rX,u+w "$release_stage/frontend"
setfacl -m u:www-data:r-x "$release_stage/frontend"
setfacl -R -m u:www-data:r-X "$release_stage/frontend"

bash "$permission_validator" stage "$release_stage"

python3 "$configuration_fingerprint_script" \
  "$release_stage/local-test-config-fingerprint.txt" \
  "$configuration_root/services" \
  "${service_names[@]}"

hash_exclusions=()
for service_name in "${service_names[@]}"; do
  hash_exclusions+=(--exclude="./services/$service_name-service/bootstrap/cache/*")
done
release_id="$(tar "${hash_exclusions[@]}" --sort=name --mtime='UTC 1970-01-01' \
  --owner=0 --group=0 --numeric-owner -C "$release_stage" -cf - . | sha256sum | cut -d ' ' -f 1)"
[[ "$release_id" =~ ^[a-f0-9]{64}$ ]] || fail "Unable to compute the content release identifier."
release_directory="$releases_root/$release_id"

if [[ -e "$release_directory" || -L "$release_directory" ]]; then
  if [[ ! -L "$release_directory/.vicartech-release" \
    && -f "$release_directory/.vicartech-release" \
    && "$(cat "$release_directory/.vicartech-release")" == "$release_id" ]]; then
    [[ ! -L "$release_directory/release-manifest.json" && -f "$release_directory/release-manifest.json" ]] \
      || fail "The existing release manifest is missing or is a symlink; the release was preserved."
    python3 - "$release_directory/release-manifest.json" "$release_id" <<'PY'
import json
import pathlib
import sys

manifest = json.loads(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8"))
if (manifest.get("environment") != "local-test"
    or manifest.get("artifactId") != sys.argv[2]
    or manifest.get("companyContext") != "dynamic"):
    raise SystemExit("The existing release manifest does not match its LOCAL-TEST artifact marker.")
PY
    bash "$permission_validator" published "$release_directory"
    printf 'LOCAL-TEST release %s already exists and passed complete permission validation; no files were changed.\n' \
      "$release_id"
    exit 0
  fi
  fail "Release path $release_directory already exists without a complete validated marker; it was preserved and will not be reused."
fi

printf '%s\n' "$release_id" > "$release_stage/.vicartech-release-building"
python3 - "$release_stage/release-manifest.json" "$release_id" <<'PY'
import json
import pathlib
import sys
from datetime import datetime, timezone

manifest = {
    "environment": "local-test",
    "artifactId": sys.argv[2],
    "companyContext": "dynamic",
    "backendRepository": "nobiuz83-maker/garagetech-backend",
    "backendBranch": "fix/company-service-architecture",
    "backendCommit": pathlib.Path(sys.argv[1]).parent.joinpath("backend-source-head.txt").read_text(encoding="utf-8").strip(),
    "backendPullRequest": 29,
    "frontendRepository": "nobiuz83-maker/garagetech-frontend",
    "frontendBranch": "fix/company-service-architecture",
    "frontendCommit": pathlib.Path(sys.argv[1]).parent.joinpath("frontend-source-head.txt").read_text(encoding="utf-8").strip(),
    "frontendPullRequest": 5,
    "ciVerified": True,
    "createdAt": datetime.now(timezone.utc).isoformat(),
    "databaseMigrationsApplied": False,
}
pathlib.Path(sys.argv[1]).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
PY

mv "$release_stage" "$release_directory"
for service_name in "${service_names[@]}"; do
  service_path="$release_directory/services/$service_name-service"
  (cd "$service_path" && runuser -u "vct-local-test-$service_name" -- php artisan config:cache)
done
for service_name in "${service_names[@]}"; do
  service_account="vct-local-test-$service_name"
  cache_directory="$release_directory/services/$service_name-service/bootstrap/cache"
  chown -R "root:$service_account" "$cache_directory"
  find "$cache_directory" -type d -exec chmod 0750 {} +
  find "$cache_directory" -type f -exec chmod 0640 {} +
done
bash "$permission_validator" published "$release_directory"
mv "$release_directory/.vicartech-release-building" "$release_directory/.vicartech-release"
printf 'Prepared LOCAL-TEST release %s\n' "$release_id"
printf 'Release path: %s\n' "$release_directory"
printf '%s\n' 'No service link was switched and no database migration was run.'
