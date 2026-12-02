#!/usr/bin/env bash
set -euo pipefail

release_root="${VICARTECH_RELEASE_ROOT:-/srv/vicartech/releases}"
application_root="${VICARTECH_APPLICATION_ROOT:-/srv/vicartech}"
service_names=(auth clients appointments interventions inventory billing accounting)
release_sha=""
confirmation_sha=""
apply_requested=false

usage() {
  echo "Usage: $0 --release SHA [--apply --confirm-release SHA]" >&2
}

while (($# > 0)); do
  case "$1" in
    --release)
      [[ $# -ge 2 ]] || { usage; exit 2; }
      release_sha="$2"
      shift 2
      ;;
    --confirm-release)
      [[ $# -ge 2 ]] || { usage; exit 2; }
      confirmation_sha="$2"
      shift 2
      ;;
    --apply)
      apply_requested=true
      shift
      ;;
    *) usage; exit 2 ;;
  esac
done

if [[ ! "$release_sha" =~ ^[a-f0-9]{40}$ ]]; then
  echo "Release must be identified by a full lowercase Git commit SHA." >&2
  exit 2
fi
release_directory="$release_root/$release_sha"
[[ -d "$release_directory" && ! -L "$release_directory" ]] || {
  echo "Release directory is missing or is a symlink." >&2
  exit 1
}
[[ "$(cat "$release_directory/.vicartech-release" 2>/dev/null || true)" == "$release_sha" ]] || {
  echo "Release marker does not match the requested commit SHA." >&2
  exit 1
}
manifest_path="$release_directory/release-manifest.json"
[[ -f "$manifest_path" ]] || {
  echo "Release CI manifest is missing." >&2
  exit 1
}
python3 - "$manifest_path" "$release_sha" <<'PY'
import json
import pathlib
import re
import sys

manifest = json.loads(pathlib.Path(sys.argv[1]).read_text())
backend = manifest.get("backend", {})
frontend = manifest.get("frontend", {})
if backend.get("commit") != sys.argv[2] or backend.get("ref") != "refs/heads/main":
    raise SystemExit("Backend release must match a commit from main.")
if backend.get("ciConclusion") != "success":
    raise SystemExit("Backend CI must pass before packaging a release.")
if not re.fullmatch(r"[a-f0-9]{40}", str(frontend.get("commit", ""))) or frontend.get("ref") != "refs/heads/main":
    raise SystemExit("Frontend release must identify a full commit from main.")
if frontend.get("ciConclusion") != "success":
    raise SystemExit("Frontend CI, tests, lint, and build must pass before packaging a release.")
PY
[[ -f "$release_directory/frontend/index.html" ]] || {
  echo "Precompiled React index.html is missing." >&2
  exit 1
}
for service_name in "${service_names[@]}"; do
  service_directory="$release_directory/services/${service_name}-service"
  [[ -f "$service_directory/artisan" && -f "$service_directory/composer.lock" && -d "$service_directory/vendor" ]] || {
    echo "Incomplete release for $service_name; artisan, composer.lock and vendor are required." >&2
    exit 1
  }
done

current_link="$application_root/current"
previous_release=""
if [[ -L "$current_link" ]]; then
  previous_release="$(readlink -f "$current_link")"
elif [[ -e "$current_link" ]]; then
  echo "$current_link exists and is not a symlink; refusing to replace it." >&2
  exit 1
fi

echo "Validated release: $release_sha"
echo "Current release: ${previous_release:-none}"
echo "No migration is run by this script. Database migration requires a separate backup and approval."
if [[ "$apply_requested" == false ]]; then
  echo "Dry run only. No release was activated."
  exit 0
fi
if [[ "$confirmation_sha" != "$release_sha" ]]; then
  echo "Live activation requires --confirm-release with the same full commit SHA." >&2
  exit 2
fi
if [[ "$(id -u)" -ne 0 ]]; then
  echo "Run the explicitly approved release switch as root." >&2
  exit 1
fi

temporary_link="$application_root/.current.$$.next"
trap 'rm -f "$temporary_link"' EXIT
ln -s "$release_directory" "$temporary_link"
mv -Tf "$temporary_link" "$current_link"

if ! systemctl reload php8.3-fpm; then
  echo "PHP-FPM reload failed; restoring the previous release link." >&2
  if [[ -n "$previous_release" ]]; then
    ln -s "$previous_release" "$temporary_link"
    mv -Tf "$temporary_link" "$current_link"
    systemctl reload php8.3-fpm || true
  else
    rm -f "$current_link"
  fi
  exit 1
fi

echo "Release $release_sha is active. Run the approved local HTTPS and service health checks before enabling public ingress."
