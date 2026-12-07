#!/usr/bin/env bash
set -euo pipefail

readonly application_root="/srv/garagetech-local-test"
confirmation_id=""

fail() {
  printf 'LOCAL-TEST rollback stopped: %s\n' "$1" >&2
  exit 1
}

[[ "$(id -u)" -eq 0 ]] || fail "Run the explicit LOCAL-TEST application rollback with sudo."
[[ $# -eq 2 && "$1" == --confirm-previous-release ]] || {
  printf 'Usage: %s --confirm-previous-release SHA256\n' "$0" >&2
  exit 2
}
confirmation_id="$2"
[[ "$confirmation_id" =~ ^[a-f0-9]{64}$ ]] || fail "The confirmation must be a full lowercase SHA-256 artifact identifier."
previous_file="$application_root/deployments/previous-release"
[[ -s "$previous_file" ]] || fail "No previous LOCAL-TEST release is recorded."
previous_release_id="$(cat "$previous_file")"
[[ "$previous_release_id" == "$confirmation_id" ]] \
  || fail "The confirmation does not match the recorded previous LOCAL-TEST release."

exec bash "$(dirname "${BASH_SOURCE[0]}")/switch-local-release.sh" \
  --release-id "$previous_release_id" \
  --confirm-release-id "$previous_release_id" \
  --apply
