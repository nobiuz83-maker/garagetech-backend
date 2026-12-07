#!/usr/bin/env bash
set -euo pipefail

readonly nginx_service="nginx.service"
readonly policy_script="/usr/sbin/policy-rc.d"
readonly package_names=(nginx age acl)
policy_script_created=false
nginx_was_installed=false

cleanup_policy_script() {
  if [[ "$policy_script_created" == true ]]; then
    rm -f -- "$policy_script"
  fi
}
trap cleanup_policy_script EXIT

fail() {
  printf 'LOCAL-TEST Nginx installation stopped: %s\n' "$1" >&2
  exit 1
}

[[ "$(id -u)" -eq 0 ]] || fail "Run this script with sudo."
[[ -r /etc/os-release ]] || fail "Cannot identify the operating system."
# shellcheck disable=SC1091
. /etc/os-release
[[ "${ID:-}" == ubuntu && "${VERSION_ID:-}" == 22.04 ]] || fail "Only Ubuntu 22.04 is supported by this installer."
if dpkg-query -W -f='${Status}' nginx 2>/dev/null | grep -q 'install ok installed'; then
  nginx_was_installed=true
fi

missing_packages=()
for package_name in "${package_names[@]}"; do
  if ! dpkg-query -W -f='${Status}' "$package_name" 2>/dev/null | grep -q 'install ok installed'; then
    missing_packages+=("$package_name")
  fi
done

if [[ "${#missing_packages[@]}" -eq 0 ]]; then
  printf '%s\n' 'Nginx and age are already installed; no package action was taken.'
  exit 0
fi

if [[ "${nginx_was_installed}" == false ]]; then
  bash "$(dirname "${BASH_SOURCE[0]}")/preflight-host.sh"
fi

install_nginx="false"
for package_name in "${missing_packages[@]}"; do
  [[ "$package_name" == nginx ]] && install_nginx="true"
done

if [[ "$install_nginx" == true ]]; then
  [[ ! -e "$policy_script" && ! -L "$policy_script" ]] || fail "$policy_script already exists; review and integrate with that administrator policy manually."
fi

simulation_output="$(LC_ALL=C apt-get -s install --no-install-recommends "${missing_packages[@]}")"
printf '%s\n' "$simulation_output" | python3 -c '
import re
import sys

simulation = sys.stdin.read()
summary = re.search(r"^(\d+) upgraded, (\d+) newly installed, (\d+) to remove and (\d+) not upgraded\.$", simulation, re.MULTILINE)
if summary is None:
    raise SystemExit("Could not safely parse the APT transaction summary; no package was installed.")
upgraded, newly_installed, removed, _not_upgraded = map(int, summary.groups())
if upgraded or removed or newly_installed == 0:
    raise SystemExit("APT proposes an upgrade, removal, or empty transaction; no package was installed.")
'

printf '%s\n' "$simulation_output"
printf '%s\n' "Installing only missing packages: ${missing_packages[*]}."

if [[ "$install_nginx" == true ]]; then
  printf '%s\n' "A temporary policy blocks automatic starts of $nginx_service."
  cat > "$policy_script" <<'POLICY'
#!/bin/sh
case "${1:-}" in
  nginx|nginx.service)
    exit 101
    ;;
  *)
    exit 0
    ;;
esac
POLICY
  chmod 0755 "$policy_script"
  policy_script_created=true
fi

apt-get install --yes --no-install-recommends "${missing_packages[@]}"

if [[ "$nginx_was_installed" == false ]]; then
  if systemctl is-active --quiet "$nginx_service"; then
    fail "Nginx became active despite the package-start guard; inspect it manually. Apache was not modified."
  fi
  systemctl disable "$nginx_service" >/dev/null
fi

printf 'Missing LOCAL-TEST packages are installed. The standard Nginx service was not started.\n'
printf 'Use only the LOCAL-TEST configuration and unit after reviewing them.\n'
