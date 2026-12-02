#!/usr/bin/env bash
set -euo pipefail

# Compatibility entry point. Provisioning uses one MariaDB account per service.
script_directory="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "$script_directory/provision-service-databases.py" "$@"
