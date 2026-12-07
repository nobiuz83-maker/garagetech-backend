#!/usr/bin/env bash
set -euo pipefail
umask 077

readonly configuration_root="/etc/vicartech-local-test"
readonly pki_root="$configuration_root/pki"
readonly temporary_root="$configuration_root/.pki-build.$$"
readonly service_names=(auth clients appointments interventions inventory billing accounting company)
readonly identity_names=(gateway auth-service clients-service appointments-service interventions-service inventory-service billing-service accounting-service company-service)

fail() {
  printf 'LOCAL-TEST PKI setup stopped: %s\n' "$1" >&2
  exit 1
}

[[ "$(id -u)" -eq 0 ]] || fail "Run this script with sudo."
command -v openssl >/dev/null || fail "OpenSSL is required."
[[ -d "$configuration_root" ]] || fail "Run install-php-pools.sh first to prepare the isolated configuration root."

if [[ -d "$pki_root" ]]; then
  [[ -s "$pki_root/ca.crt" && -s "$pki_root/ca.key" ]] || fail "A partial LOCAL-TEST PKI exists; preserve it and inspect it manually."
  for identity_name in "${identity_names[@]}"; do
    [[ -s "$pki_root/$identity_name/server.crt" && -s "$pki_root/$identity_name/server.key" \
      && -s "$pki_root/$identity_name/client.crt" && -s "$pki_root/$identity_name/client.key" ]] \
      || fail "The existing LOCAL-TEST PKI is incomplete for $identity_name; no key was replaced."
  done
  [[ "$(stat -c '%U:%G:%a' "$pki_root/gateway/client.key")" == root:root:600 ]] \
    || fail "The existing Gateway client key must be root:root 0600. Preserve the key and apply: chown root:root '$pki_root/gateway/client.key' && chmod 0600 '$pki_root/gateway/client.key'."
  printf '%s\n' 'The LOCAL-TEST PKI already exists and is complete; no key was changed.'
  exit 0
fi

for service_name in "${service_names[@]}"; do
  getent passwd "vct-local-test-$service_name" >/dev/null \
    || fail "Create LOCAL-TEST service accounts before generating certificates."
done

install -d -o root -g root -m 0711 "$configuration_root"
install -d -o root -g root -m 0700 "$temporary_root"
trap 'rm -rf -- "$temporary_root"' EXIT

openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:3072 -out "$temporary_root/ca.key"
openssl req -x509 -new -sha256 -days 3650 \
  -key "$temporary_root/ca.key" \
  -subj '/CN=ViCarTech LOCAL-TEST CA' \
  -addext 'basicConstraints=critical,CA:TRUE,pathlen:0' \
  -addext 'keyUsage=critical,keyCertSign,cRLSign' \
  -out "$temporary_root/ca.crt"

issue_certificate() {
  local identity_name="$1"
  local server_common_name="$2"
  local client_common_name="$3"
  local usage="$4"
  local subject_alt_name="$5"
  local identity_directory="$temporary_root/$identity_name"
  local extension_file="$temporary_root/$identity_name.ext"

  install -d -o root -g root -m 0700 "$identity_directory"
  openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out "$identity_directory/server.key"
  openssl req -new -sha256 -key "$identity_directory/server.key" \
    -subj "/CN=$server_common_name" -out "$identity_directory/server.csr"
  cat > "$extension_file" <<EXTENSIONS
basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature,keyEncipherment
extendedKeyUsage=$usage
subjectAltName=$subject_alt_name
EXTENSIONS
  openssl x509 -req -sha256 -days 825 \
    -in "$identity_directory/server.csr" \
    -CA "$temporary_root/ca.crt" -CAkey "$temporary_root/ca.key" -CAcreateserial \
    -extfile "$extension_file" -out "$identity_directory/server.crt"

  openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out "$identity_directory/client.key"
  openssl req -new -sha256 -key "$identity_directory/client.key" \
    -subj "/CN=$client_common_name" -out "$identity_directory/client.csr"
  cat > "$extension_file" <<EXTENSIONS
basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature,keyEncipherment
extendedKeyUsage=clientAuth
EXTENSIONS
  openssl x509 -req -sha256 -days 825 \
    -in "$identity_directory/client.csr" \
    -CA "$temporary_root/ca.crt" -CAkey "$temporary_root/ca.key" -CAcreateserial \
    -extfile "$extension_file" -out "$identity_directory/client.crt"

  rm -f "$identity_directory/server.csr" "$identity_directory/client.csr" "$extension_file"
}

issue_certificate gateway vicartech-local.localhost gateway serverAuth 'DNS:vicartech-local.localhost'
for service_name in "${service_names[@]}"; do
  issue_certificate "$service_name-service" "$service_name-service" "$service_name-service" serverAuth \
    "DNS:$service_name-service,DNS:$service_name-service.internal"
done

install -d -o root -g root -m 0755 "$temporary_root/pki"
install -o root -g root -m 0600 "$temporary_root/ca.key" "$temporary_root/pki/ca.key"
install -o root -g root -m 0644 "$temporary_root/ca.crt" "$temporary_root/pki/ca.crt"

for identity_name in "${identity_names[@]}"; do
  service_directory="$temporary_root/pki/$identity_name"
  service_group="www-data"
  if [[ "$identity_name" != gateway ]]; then
    short_service_name="${identity_name%-service}"
    service_group="vct-local-test-$short_service_name"
  fi
  install -d -o root -g "$service_group" -m 0750 "$temporary_root/pki/$identity_name"
  install -o root -g root -m 0600 "$temporary_root/$identity_name/server.key" "$service_directory/server.key"
  install -o root -g root -m 0644 "$temporary_root/$identity_name/server.crt" "$service_directory/server.crt"
  if [[ "$identity_name" == gateway ]]; then
    install -o root -g root -m 0600 "$temporary_root/$identity_name/client.key" "$service_directory/client.key"
  else
    install -o "vct-local-test-$short_service_name" -g "vct-local-test-$short_service_name" -m 0640 \
      "$temporary_root/$identity_name/client.key" "$service_directory/client.key"
  fi
  install -o root -g root -m 0644 "$temporary_root/$identity_name/client.crt" "$service_directory/client.crt"
done

mv "$temporary_root/pki" "$pki_root"
printf 'Created a private LOCAL-TEST CA and distinct mTLS identities under %s.\n' "$pki_root"
printf '%s\n' 'The CA private key is root-only. No certificate or key is copied from Oracle TEST or Production.'
