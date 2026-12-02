#!/usr/bin/env bash
set -euo pipefail

incoming_directory="/var/lib/garagetech-test-deploy/incoming"
read -r operation release_sha archive_sha extra <<< "${SSH_ORIGINAL_COMMAND:-}"

case "$operation" in
  identity)
    [[ -z "${release_sha:-}" && -z "${archive_sha:-}" && -z "${extra:-}" ]] || {
      echo "Invalid identity request." >&2
      exit 2
    }
    sudo -n /usr/local/sbin/garagetech-test-release identity
    ;;
  deploy)
    [[ "$release_sha" =~ ^[a-f0-9]{40}$ && "$archive_sha" =~ ^[a-f0-9]{64}$ && -z "${extra:-}" ]] || {
      echo "Invalid deployment request." >&2
      exit 2
    }
    install -d -m 0700 "$incoming_directory"
    archive_file="$incoming_directory/$release_sha.tar.gz"
    umask 077
    cat > "$archive_file"
    if sudo -n /usr/local/sbin/garagetech-test-release deploy "$release_sha" "$archive_sha" "$archive_file"; then
      rm -f "$archive_file"
    else
      result=$?
      rm -f "$archive_file"
      exit "$result"
    fi
    ;;
  rollback)
    [[ "$release_sha" =~ ^[a-f0-9]{40}$ && -z "${archive_sha:-}" && -z "${extra:-}" ]] || {
      echo "Invalid rollback request." >&2
      exit 2
    }
    sudo -n /usr/local/sbin/garagetech-test-release rollback "$release_sha"
    ;;
  health)
    [[ -z "${release_sha:-}" && -z "${archive_sha:-}" && -z "${extra:-}" ]] || {
      echo "Invalid health request." >&2
      exit 2
    }
    sudo -n /usr/local/sbin/garagetech-test-release health
    ;;
  preflight)
    [[ -z "${release_sha:-}" && -z "${archive_sha:-}" && -z "${extra:-}" ]] || {
      echo "Invalid deployment preflight request." >&2
      exit 2
    }
    sudo -n /usr/local/sbin/garagetech-test-release preflight
    ;;
  backup)
    [[ -z "${release_sha:-}" && -z "${archive_sha:-}" && -z "${extra:-}" ]] || {
      echo "Invalid backup request." >&2
      exit 2
    }
    sudo -n /usr/local/sbin/garagetech-test-release backup
    ;;
  *)
    echo "Unsupported deployment request." >&2
    exit 2
    ;;
esac
