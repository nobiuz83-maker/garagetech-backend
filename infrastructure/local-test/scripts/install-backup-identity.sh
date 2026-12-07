#!/usr/bin/env bash
set -euo pipefail
umask 077

readonly configuration_root="/etc/vicartech-local-test"
readonly identity_file="$configuration_root/backup.agekey"
readonly recipient_file="$configuration_root/backup-recipient.txt"

fail() {
  printf 'LOCAL-TEST backup-key setup stopped: %s\n' "$1" >&2
  exit 1
}

[[ "$(id -u)" -eq 0 ]] || fail "Run this script with sudo."
command -v age-keygen >/dev/null || fail "Install the age package using install-nginx-safe.sh first."
[[ -d "$configuration_root" ]] || fail "Create the LOCAL-TEST configuration root first."

if [[ -e "$identity_file" || -e "$recipient_file" ]]; then
  [[ -s "$identity_file" && -s "$recipient_file" ]] || fail "A partial backup identity exists; preserve it and inspect it manually."
  derived_recipient="$(age-keygen -y "$identity_file")"
  stored_recipient="$(cat "$recipient_file")"
  [[ "$derived_recipient" == "$stored_recipient" ]] || fail "The stored backup recipient does not match its identity."
  printf '%s\n' 'The LOCAL-TEST backup identity already exists and matches its recipient; no key was changed.'
  exit 0
fi

temporary_directory="$(mktemp -d "$configuration_root/.backup-key.XXXXXX")"
trap 'rm -rf -- "$temporary_directory"' EXIT
age-keygen -o "$temporary_directory/identity" >/dev/null 2>&1
age-keygen -y "$temporary_directory/identity" > "$temporary_directory/recipient"
install -o root -g root -m 0600 "$temporary_directory/identity" "$identity_file"
install -o root -g root -m 0644 "$temporary_directory/recipient" "$recipient_file"
printf 'Created a LOCAL-TEST-only age identity at %s. The private key value was not printed.\n' "$identity_file"
