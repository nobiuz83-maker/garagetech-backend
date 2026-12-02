#!/usr/bin/env bash
set -euo pipefail
umask 077

release_root="/srv/vicartech/releases"
application_root="/srv/vicartech"
deployment_root="$application_root/deployments"
incoming_root="/var/lib/garagetech-test-deploy/incoming"
service_names=(auth clients appointments interventions inventory billing accounting)
operation="${1:-}"
temporary_directory=""
staging_directory=""
configuration_snapshot=""
previous_release=""
release_link_switched=false
deployment_succeeded=false

fail() {
  echo "$1" >&2
  exit 1
}

grant_nginx_route_traversal() {
  local release_directory="$1"
  local service_name
  local service_directory

  command -v setfacl >/dev/null || fail "setfacl is required to let Nginx route requests into isolated service releases."
  for service_name in "${service_names[@]}"; do
    service_directory="$release_directory/services/${service_name}-service"
    [[ -d "$service_directory" ]] || fail "The release directory for $service_name is missing."
    find "$service_directory" -type d -exec setfacl -m u:www-data:--x {} +
  done
}

switch_current_release() {
  local release_directory="$1"
  local service_name
  local service_link
  local temporary_link

  grant_nginx_route_traversal "$release_directory"
  for service_name in "${service_names[@]}"; do
    service_link="$application_root/apps/$service_name"
    temporary_link="$application_root/apps/.$service_name.$$.next"
    ln -s "$release_directory/services/${service_name}-service" "$temporary_link"
    mv -Tf "$temporary_link" "$service_link"
  done
  temporary_link="$application_root/.current.$$.next"
  ln -s "$release_directory" "$temporary_link"
  mv -Tf "$temporary_link" "$application_root/current"
}

check_gateway_health() {
  local gateway_url="https://vicartech-test.localhost:9443"
  local tls_options=(--cacert /etc/vicartech/tls/ca.crt --resolve vicartech-test.localhost:9443:127.0.0.1)

  curl --fail --silent --show-error "${tls_options[@]}" "$gateway_url/gateway-health" >/dev/null
  for service_name in "${service_names[@]}"; do
    curl --fail --silent --show-error "${tls_options[@]}" \
      "$gateway_url/gateway-health/services/$service_name" >/dev/null
  done
}

check_csrf_health() {
  local gateway_url="https://vicartech-test.localhost:9443"
  local tls_options=(--cacert /etc/vicartech/tls/ca.crt --resolve vicartech-test.localhost:9443:127.0.0.1)
  local csrf_status

  csrf_status="$(curl --silent --show-error "${tls_options[@]}" "$gateway_url/sanctum/csrf-cookie" \
    -o /dev/null -w '%{http_code}')" || return 1
  [[ "$csrf_status" == 204 ]] || {
    echo "The CSRF endpoint returned HTTP $csrf_status instead of HTTP 204." >&2
    return 1
  }
  echo "CSRF_HEALTH=ok"
}

validate_frontend_release() {
  local frontend_directory="$1"
  local index_file="$frontend_directory/index.html"
  local asset_path
  local javascript_asset_count=0

  [[ -f "$index_file" ]] || fail "The preserved React frontend index.html is missing."
  grep -Fq '<div id="root"></div>' "$index_file" || fail "The frontend index does not contain the React root element."
  while IFS= read -r asset_path; do
    [[ -n "$asset_path" ]] || continue
    [[ "$asset_path" == /assets/* && -f "$frontend_directory$asset_path" ]] || fail "A frontend asset referenced by index.html is missing."
    if [[ "$asset_path" == *.js ]]; then
      javascript_asset_count=$((javascript_asset_count + 1))
    fi
  done < <(grep -oE '(src|href)="/assets/[^" ]+\.(js|css)"' "$index_file" | sed -E 's/^[^=]+="([^"]+)"$/\1/')
  (( javascript_asset_count > 0 )) || fail "The frontend index does not reference a JavaScript application bundle."
}

resolve_preserved_frontend_release() {
  local current_release="$(readlink -f "$application_root/current")"
  local frontend_link=""
  local prior_release_path=""
  local frontend_source=""

  if [[ -d "$current_release/frontend" ]]; then
    frontend_link="$current_release/frontend"
  elif [[ -f "$deployment_root/previous-release" ]]; then
    prior_release_path="$(cat "$deployment_root/previous-release")"
    [[ "$prior_release_path" == "$release_root/"* && -d "$prior_release_path/frontend" ]] || fail "The previously deployed React frontend cannot be found safely."
    frontend_link="$prior_release_path/frontend"
  else
    fail "The previously deployed React frontend cannot be found safely."
  fi

  frontend_source="$(readlink -f "$frontend_link")"
  [[ "$frontend_source" == "$release_root/frontend-"* && -d "$frontend_source" ]] || fail "The preserved React frontend is outside its immutable release directory."
  validate_frontend_release "$frontend_source"
  printf '%s\n' "$frontend_source"
}

check_frontend_health() {
  local gateway_url="https://vicartech-test.localhost:9443"
  local tls_options=(--cacert /etc/vicartech/tls/ca.crt --resolve vicartech-test.localhost:9443:127.0.0.1)
  local response_directory
  local asset_path
  local javascript_asset_count=0

  response_directory="$(mktemp -d /tmp/garagetech-test-frontend-check.XXXXXX)"
  curl --fail --silent --show-error "${tls_options[@]}" "$gateway_url/" -o "$response_directory/index.html"
  grep -Fq '<div id="root"></div>' "$response_directory/index.html" || fail "The Gateway did not serve the React index.html."
  while IFS= read -r asset_path; do
    [[ -n "$asset_path" ]] || continue
    curl --fail --silent --show-error "${tls_options[@]}" "$gateway_url$asset_path" -o /dev/null
    if [[ "$asset_path" == *.js ]]; then
      javascript_asset_count=$((javascript_asset_count + 1))
    fi
  done < <(grep -oE '(src|href)="/assets/[^" ]+\.(js|css)"' "$response_directory/index.html" | sed -E 's/^[^=]+="([^"]+)"$/\1/')
  (( javascript_asset_count > 0 )) || fail "The served React index does not reference a JavaScript bundle."
  curl --fail --silent --show-error "${tls_options[@]}" "$gateway_url/clients" -o "$response_directory/clients.html"
  cmp -s "$response_directory/index.html" "$response_directory/clients.html" || fail "The /clients SPA route did not return the React application document."
  rm -rf "$response_directory"
}

write_release_manifest() {
  local release_sha="$1"
  local previous_sha="$2"
  local backup_archive="$3"
  local frontend_source="$4"
  local temporary_manifest="$deployment_root/.current.$$.json"

  install -d -o root -g root -m 0750 "$deployment_root"
  python3 - "$temporary_manifest" "$release_sha" "$previous_sha" "$backup_archive" "$frontend_source" <<'PY'
import hashlib
import json
import pathlib
import sys
from datetime import datetime, timezone

manifest = {
    "backendCommit": sys.argv[2],
    "previousBackendCommit": sys.argv[3] or None,
    "backupArchive": sys.argv[4],
    "frontendArtifact": {
        "path": sys.argv[5],
        "indexSha256": hashlib.sha256((pathlib.Path(sys.argv[5]) / "index.html").read_bytes()).hexdigest(),
    },
    "deployedAt": datetime.now(timezone.utc).isoformat(),
    "environment": "test",
}
manifest_path = pathlib.Path(sys.argv[1])
manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")
manifest_path.chmod(0o640)
PY
  chown root:root "$temporary_manifest"
  mv -Tf "$temporary_manifest" "$deployment_root/current.json"
}

set_auth_session_cookie_name() {
  local environment_file="$1"

  python3 - "$environment_file" <<'PY'
import os
import pathlib
import stat
import sys
import tempfile

environment_path = pathlib.Path(sys.argv[1])
original_stat = environment_path.stat()
lines = environment_path.read_text().splitlines()
matching_lines = [index for index, line in enumerate(lines) if line.startswith("AUTH_SESSION_COOKIE_NAME=")]
if len(matching_lines) > 1:
    raise SystemExit(f"Duplicate AUTH_SESSION_COOKIE_NAME entries in {environment_path.name}.")
if matching_lines:
    lines[matching_lines[0]] = "AUTH_SESSION_COOKIE_NAME=vicartech-test-session"
else:
    lines.append("AUTH_SESSION_COOKIE_NAME=vicartech-test-session")

file_descriptor, temporary_path = tempfile.mkstemp(dir=environment_path.parent)
try:
    with os.fdopen(file_descriptor, "w") as environment_file:
        environment_file.write("\n".join(lines) + "\n")
    os.chown(temporary_path, original_stat.st_uid, original_stat.st_gid)
    os.chmod(temporary_path, stat.S_IMODE(original_stat.st_mode))
    os.replace(temporary_path, environment_path)
except BaseException:
    pathlib.Path(temporary_path).unlink(missing_ok=True)
    raise
PY
}

assert_runtime_cookie_name() {
  local service_directory="$1"
  local service_user="$2"
  local config_key="$3"
  local expected_cookie_name="$4"
  local runtime_cookie_name

  runtime_cookie_name="$(runuser -u "$service_user" -- /usr/bin/php -r '
$autoload_path = $argv[1]."/vendor/autoload.php";
require $autoload_path;
$application = require $argv[1]."/bootstrap/app.php";
$application->make(\Illuminate\Contracts\Console\Kernel::class)->bootstrap();
echo config($argv[2]);
' "$service_directory" "$config_key")"
  [[ "$runtime_cookie_name" == "$expected_cookie_name" ]] || fail "Effective Laravel cookie config does not match for $service_user ($config_key)."
}

validate_release_archive() {
  local archive_file="$1"

  python3 - "$archive_file" <<'PY'
import pathlib
import sys
import tarfile

with tarfile.open(sys.argv[1], "r:gz") as release_archive:
    for member in release_archive.getmembers():
        member_path = pathlib.PurePosixPath(member.name)
        if member_path.is_absolute() or ".." in member_path.parts:
            raise SystemExit("Release archive contains an unsafe path.")
        if member.issym():
            link_target = pathlib.PurePosixPath(member.linkname)
            if link_target.is_absolute():
                raise SystemExit("Release archive contains an absolute symbolic link.")
            resolved_target = pathlib.PurePosixPath(member_path.parent, link_target)
            normalized_parts = []
            for part in resolved_target.parts:
                if part == "..":
                    if not normalized_parts:
                        raise SystemExit("Release archive contains a symbolic link outside its root.")
                    normalized_parts.pop()
                elif part not in ("", "."):
                    normalized_parts.append(part)
        elif not (member.isfile() or member.isdir()):
            raise SystemExit("Release archive contains an unsupported file type.")
PY
}

restore_configuration_and_code_on_failure() {
  local original_exit_status="$?"
  local service_name
  local rollback_failed=false

  if [[ "$deployment_succeeded" == true ]]; then
    return
  fi
  if [[ "$release_link_switched" == true && -n "$previous_release" ]]; then
    if ! switch_current_release "$previous_release"; then
      echo "Automatic rollback could not restore the previous release links." >&2
      rollback_failed=true
    fi
  elif [[ "$release_link_switched" == true ]]; then
    echo "Automatic rollback has no previous release target." >&2
    rollback_failed=true
  fi
  if [[ -n "$configuration_snapshot" && -d "$configuration_snapshot" ]]; then
    for service_name in clients appointments interventions inventory billing accounting; do
      if [[ -f "$configuration_snapshot/$service_name.env" ]]; then
        if ! cp -a "$configuration_snapshot/$service_name.env" "/etc/vicartech/services/$service_name.env"; then
          echo "Automatic rollback could not restore $service_name configuration." >&2
          rollback_failed=true
        fi
      fi
    done
  fi
  if [[ "$release_link_switched" == true ]]; then
    if systemctl reload php8.3-fpm && check_gateway_health && check_frontend_health && check_csrf_health; then
      echo "ROLLBACK_VALIDATION=passed"
      echo "The previous backend and React frontend are responding after rollback." >&2
    else
      echo "ROLLBACK_VALIDATION=failed" >&2
      echo "The previous release failed HTTP validation after rollback; human intervention is required." >&2
      rollback_failed=true
    fi
  fi
  if [[ -n "$temporary_directory" && -d "$temporary_directory" ]]; then
    rm -rf "$temporary_directory"
  fi
  if [[ -n "$staging_directory" && -d "$staging_directory" ]]; then
    rm -rf "$staging_directory"
  fi
  if [[ -n "$configuration_snapshot" && -d "$configuration_snapshot" ]]; then
    rm -rf "$configuration_snapshot"
  fi
  if [[ "$rollback_failed" == true ]]; then
    echo "AUTOMATIC_ROLLBACK_FAILED=1" >&2
  fi
  return "$original_exit_status"
}

deploy_release() {
  local release_sha="$1"
  local archive_sha="$2"
  local archive_file="$3"
  local release_directory="$release_root/$release_sha"
  local backup_output=""
  local backup_archive=""
  local service_name=""
  local service_directory=""
  local service_user=""
  local composer_home=""
  local pretend_output=""
  local previous_sha=""
  local frontend_source=""

  [[ "$release_sha" =~ ^[a-f0-9]{40}$ && "$archive_sha" =~ ^[a-f0-9]{64}$ ]] || fail "Commit SHA or archive checksum is invalid."
  [[ "$archive_file" == "$incoming_root/$release_sha.tar.gz" && -s "$archive_file" ]] || fail "Uploaded release archive is missing or outside its restricted incoming directory."
  [[ ! -e "$release_directory" ]] || fail "Release directories are immutable and this SHA already exists."
  printf '%s  %s\n' "$archive_sha" "$archive_file" | sha256sum --check --status || fail "Uploaded archive checksum does not match."
  validate_release_archive "$archive_file"

  temporary_directory="$(mktemp -d /root/garagetech-test-deploy.XXXXXX)"
  staging_directory="$release_root/.staging-$release_sha-$$"
  mkdir -m 0755 "$staging_directory"
  tar -xzf "$archive_file" -C "$staging_directory" --no-same-owner
  [[ "$(cat "$staging_directory/.vicartech-release" 2>/dev/null || true)" == "$release_sha" ]] || fail "Embedded release SHA does not match the requested commit."
  for service_name in "${service_names[@]}"; do
    [[ -f "$staging_directory/services/$service_name-service/artisan" && \
       -f "$staging_directory/services/$service_name-service/composer.lock" && \
       -f "$staging_directory/services/$service_name-service/vendor/autoload.php" ]] || fail "Release source or vendor files are incomplete for $service_name."
  done
  [[ -f "$staging_directory/infrastructure/production-lite/scripts/backup.sh" ]] || fail "The reviewed backup script is missing."
  configuration_snapshot="$temporary_directory/configuration"
  install -d -m 0700 "$configuration_snapshot"
  for service_name in clients appointments interventions inventory billing accounting; do
    cp -a "/etc/vicartech/services/$service_name.env" "$configuration_snapshot/$service_name.env"
  done
  if [[ -L "$application_root/current" ]]; then
    previous_release="$(readlink -f "$application_root/current")"
    previous_sha="$(basename "$previous_release")"
    for service_name in "${service_names[@]}"; do
      expected_service_directory="$previous_release/services/${service_name}-service"
      [[ -L "$application_root/apps/$service_name" && \
         "$(readlink -f "$application_root/apps/$service_name")" == "$expected_service_directory" ]] || {
        fail "Application symlink for $service_name does not match the current release."
      }
    done
  elif [[ -e "$application_root/current" ]]; then
    fail "Current release path is not a symlink; refusing to replace it."
  else
    fail "There is no previous release to restore automatically if health validation fails."
  fi

  frontend_source="$(resolve_preserved_frontend_release)"
  ln -s "$frontend_source" "$staging_directory/frontend"

  backup_output="$(PRIVATE_STORAGE_ROOT=/srv/vicartech/shared/storage \
    PRIVATE_CONFIGURATION_ROOT=/etc/vicartech \
    ADDITIONAL_PRIVATE_CONFIGURATION_PATHS="/etc/sudoers.d/garagetech-test-deploy /var/lib/garagetech-test-deploy/.ssh/authorized_keys /usr/local/sbin/garagetech-test-release /usr/local/libexec/garagetech-test-ssh-gateway" \
    bash "$staging_directory/infrastructure/production-lite/scripts/backup.sh")"
  printf '%s\n' "$backup_output"
  backup_archive="$(printf '%s\n' "$backup_output" | sed -n 's/^Encrypted local snapshot created: //p' | tail -1)"
  [[ -n "$backup_archive" && -s "$backup_archive" ]] || fail "An encrypted TEST backup was not created before deployment."
  if [[ -n "$previous_release" ]]; then
    if [[ -f "$previous_release/.vicartech-release" ]]; then
      [[ "$(cat "$previous_release/.vicartech-release")" == "$previous_sha" ]] || fail "Previous release marker does not match its directory SHA."
    else
      [[ "$previous_sha" =~ ^[a-f0-9]{40}$ ]] || fail "Previous release directory is not named by a full Git SHA."
      printf '%s\n' "$previous_sha" > "$previous_release/.vicartech-release"
    fi
  fi

  for service_name in "${service_names[@]}"; do
    service_directory="$staging_directory/services/$service_name-service"
    service_user="vicartech-$service_name"
    getent passwd "$service_user" >/dev/null || fail "Service account is missing for $service_name."
    rm -rf "$service_directory/storage"
    ln -s "/etc/vicartech/services/$service_name.env" "$service_directory/.env"
    ln -s "/srv/vicartech/shared/storage/$service_name/storage" "$service_directory/storage"
    composer_home="$temporary_directory/composer-$service_name"
    install -d -o "$service_user" -g "$service_user" -m 0700 "$composer_home"
    chown -R "$service_user:$service_user" "$service_directory"
    runuser -u "$service_user" -- env COMPOSER_HOME="$composer_home" composer \
      --working-dir="$service_directory" check-platform-reqs --no-dev
    chown -R "root:$service_user" "$service_directory"
    find "$service_directory" -type d -exec chmod 0750 {} +
    find "$service_directory" -type f -exec chmod 0640 {} +
    install -d -o "$service_user" -g "$service_user" -m 0770 "$service_directory/bootstrap/cache"
  done

  for service_name in clients appointments interventions inventory billing accounting; do
    set_auth_session_cookie_name "/etc/vicartech/services/$service_name.env"
  done

  for service_name in "${service_names[@]}"; do
    service_directory="$staging_directory/services/$service_name-service"
    service_user="vicartech-$service_name"
    pretend_output="$(runuser -u "$service_user" -- /usr/bin/php "$service_directory/artisan" migrate \
      --pretend --force --no-interaction 2>&1)" || fail "Migration preview failed for $service_name."
    if printf '%s\n' "$pretend_output" | grep -Eiq '(^|[[:space:]])(DROP|TRUNCATE|RENAME|DELETE|UPDATE|INSERT|REPLACE)[[:space:]]|ALTER[[:space:]]+TABLE.*(DROP|RENAME|MODIFY|CHANGE)'; then
      fail "A destructive SQL statement was found in pending migrations for $service_name."
    fi
    runuser -u "$service_user" -- /usr/bin/php "$service_directory/artisan" migrate --force --no-interaction
    runuser -u "$service_user" -- /usr/bin/php "$service_directory/artisan" config:cache
    if [[ "$service_name" == auth ]]; then
      assert_runtime_cookie_name "$service_directory" "$service_user" session.cookie vicartech-test-session
    else
      assert_runtime_cookie_name "$service_directory" "$service_user" company_security.session_cookie vicartech-test-session
      if [[ "$service_name" == clients || "$service_name" == appointments ]]; then
        assert_runtime_cookie_name "$service_directory" "$service_user" remote_auth.session_cookie vicartech-test-session
      fi
    fi
  done

  mv "$staging_directory" "$release_directory"
  staging_directory=""
  install -d -o root -g root -m 0750 "$deployment_root"
  if [[ -n "$previous_release" ]]; then
    printf '%s\n' "$previous_release" > "$deployment_root/previous-release.tmp"
    mv -Tf "$deployment_root/previous-release.tmp" "$deployment_root/previous-release"
  fi
  release_link_switched=true
  switch_current_release "$release_directory"
  systemctl reload php8.3-fpm
  check_gateway_health || fail "Gateway or one of the seven microservice health checks failed."
  check_frontend_health || fail "React index, JavaScript/CSS assets, or SPA route health validation failed."
  check_csrf_health || fail "The CSRF cookie endpoint did not return HTTP 204."
  bash -n "$release_directory/infrastructure/production-lite/scripts/garagetech-test-release.sh"
  bash -n "$release_directory/infrastructure/production-lite/scripts/garagetech-test-ssh-gateway.sh"
  install -o root -g root -m 0750 \
    "$release_directory/infrastructure/production-lite/scripts/garagetech-test-release.sh" \
    /usr/local/sbin/.garagetech-test-release.next
  mv -Tf /usr/local/sbin/.garagetech-test-release.next /usr/local/sbin/garagetech-test-release
  install -o root -g garagetech-deploy -m 0750 \
    "$release_directory/infrastructure/production-lite/scripts/garagetech-test-ssh-gateway.sh" \
    /usr/local/libexec/.garagetech-test-ssh-gateway.next
  mv -Tf /usr/local/libexec/.garagetech-test-ssh-gateway.next /usr/local/libexec/garagetech-test-ssh-gateway
  write_release_manifest "$release_sha" "$previous_sha" "$backup_archive" "$frontend_source"
  deployment_succeeded=true
  rm -rf "$temporary_directory"
  temporary_directory=""
  rm -rf "$configuration_snapshot"
  configuration_snapshot=""
  restore_configuration_and_code_on_failure
  echo "Gateway and all seven microservice health endpoints returned HTTP 200."
  echo "React index, JavaScript/CSS assets, and /clients SPA route returned HTTP 200."
  echo "FRONTEND_HEALTH=ok"
  echo "DEPLOYED_BACKEND_SHA=$release_sha"
  echo "PREVIOUS_BACKEND_SHA=${previous_sha:-none}"
  echo "ENCRYPTED_BACKUP=$backup_archive"
}

rollback_release() {
  local release_sha="$1"
  local release_directory="$release_root/$release_sha"
  local old_release=""
  local previous_backup_archive=""
  local frontend_source=""

  [[ "$release_sha" =~ ^[a-f0-9]{40}$ ]] || fail "Rollback requires a full lowercase commit SHA."
  [[ -d "$release_directory" && ! -L "$release_directory" ]] || fail "Rollback release is missing."
  [[ "$(cat "$release_directory/.vicartech-release" 2>/dev/null || true)" == "$release_sha" ]] || fail "Rollback release marker is invalid."
  frontend_source="$(readlink -f "$release_directory/frontend")"
  [[ "$frontend_source" == "$release_root/frontend-"* && -d "$frontend_source" ]] || fail "Rollback release has no valid preserved React frontend."
  validate_frontend_release "$frontend_source"
  if [[ -L "$application_root/current" ]]; then
    old_release="$(readlink -f "$application_root/current")"
  fi
  if [[ -s "$deployment_root/current.json" ]]; then
    previous_backup_archive="$(python3 - /srv/vicartech/deployments/current.json <<'PY'
import json
import pathlib
import sys

manifest = json.loads(pathlib.Path(sys.argv[1]).read_text())
print(manifest.get("backupArchive", ""))
PY
)"
  fi
  switch_current_release "$release_directory"
  if ! systemctl reload php8.3-fpm || ! check_gateway_health || ! check_frontend_health || ! check_csrf_health; then
    if [[ -z "$old_release" ]] || ! switch_current_release "$old_release"; then
      fail "The selected rollback release failed health validation and the previous release could not be restored. Human intervention is required; database state was not changed."
    fi
    if ! systemctl reload php8.3-fpm || ! check_gateway_health || ! check_frontend_health || ! check_csrf_health; then
      fail "The selected rollback release failed and the previous release also failed health validation. Human intervention is required; database state was not changed."
    fi
    echo "The selected rollback release failed health validation; the previous release was restored and verified." >&2
    echo "ROLLBACK_VALIDATION=passed"
    fail "The requested release was not activated. The previously active release is healthy; database state was not changed."
  fi
  write_release_manifest "$release_sha" "$(basename "${old_release:-}")" "$previous_backup_archive" "$frontend_source"
  echo "Gateway and all seven microservice health endpoints returned HTTP 200."
  echo "React index, JavaScript/CSS assets, and /clients SPA route returned HTTP 200."
  echo "FRONTEND_HEALTH=ok"
  echo "ROLLED_BACK_BACKEND_SHA=$release_sha"
}

require_test_host() {
  [[ "$(hostname)" == "vicartech-test" ]] || fail "Refusing deployment outside the verified Oracle TEST host."
  [[ "$(id -u)" -eq 0 ]] || fail "The release receiver must run as root."
  [[ -z "$(dpkg --audit)" ]] || fail "APT/dpkg is not healthy; deployment stopped."
}

report_test_host_identity() {
  local machine_id_sha256
  local private_ipv4
  local instance_ocid

  machine_id_sha256="$(sha256sum /etc/machine-id | awk '{print $1}')"
  private_ipv4="$(hostname -I | awk '{print $1}')"
  instance_ocid="$(curl --fail --silent --show-error --max-time 3 \
    -H 'Authorization: Bearer Oracle' http://169.254.169.254/opc/v2/instance/ \
    | python3 -c 'import json,sys; print(json.load(sys.stdin).get("id", ""))')"
  [[ -n "$machine_id_sha256" && -n "$private_ipv4" && -n "$instance_ocid" ]] || {
    fail "The Oracle TEST host identity could not be verified."
  }

  printf 'TEST_HOSTNAME=%s\n' "$(hostname)"
  printf 'TEST_MACHINE_ID_SHA256=%s\n' "$machine_id_sha256"
  printf 'TEST_PRIVATE_IPV4=%s\n' "$private_ipv4"
  printf 'TEST_INSTANCE_OCID=%s\n' "$instance_ocid"
}

trap restore_configuration_and_code_on_failure EXIT
require_test_host
case "$operation" in
  identity)
    [[ $# -eq 1 ]] || fail "Usage: release.sh identity"
    report_test_host_identity
    ;;
  deploy)
    [[ $# -eq 4 ]] || fail "Usage: release.sh deploy SHA ARCHIVE_SHA ARCHIVE_FILE"
    deploy_release "$2" "$3" "$4"
    ;;
  rollback)
    [[ $# -eq 2 ]] || fail "Usage: release.sh rollback SHA"
    rollback_release "$2"
    ;;
  health)
    [[ $# -eq 1 ]] || fail "Usage: release.sh health"
    check_gateway_health
    check_frontend_health
    check_csrf_health
    echo "Gateway and all seven microservice health endpoints returned HTTP 200."
    echo "React index, JavaScript/CSS assets, and /clients SPA route returned HTTP 200."
    echo "FRONTEND_HEALTH=ok"
    ;;
  preflight)
    [[ $# -eq 1 ]] || fail "Usage: release.sh preflight"
    command -v setfacl >/dev/null || fail "setfacl is required before deploying TEST releases."
    check_gateway_health
    resolve_preserved_frontend_release >/dev/null
    echo "Gateway and all seven microservice health endpoints returned HTTP 200."
    echo "A preserved React index and its referenced JavaScript/CSS assets are available."
    echo "FRONTEND_ARTIFACT=ok"
    ;;
  backup)
    [[ $# -eq 1 ]] || fail "Usage: release.sh backup"
    backup_archive="$(python3 - /srv/vicartech/deployments/current.json <<'PY'
import json
import pathlib
import sys

manifest = json.loads(pathlib.Path(sys.argv[1]).read_text())
archive_path = pathlib.Path(manifest["backupArchive"])
if archive_path.parent != pathlib.Path("/var/backups/vicartech") or archive_path.suffix != ".age":
    raise SystemExit("Recorded backup path is outside the protected TEST backup directory.")
print(archive_path)
PY
)"
    [[ -s "$backup_archive" ]] || fail "Recorded encrypted backup is missing."
    cat "$backup_archive"
    ;;
  *)
    fail "Unsupported release operation."
    ;;
esac
