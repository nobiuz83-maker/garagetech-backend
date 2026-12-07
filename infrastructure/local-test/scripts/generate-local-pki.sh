#!/usr/bin/env bash
set -euo pipefail
umask 077

readonly configuration_root="/etc/vicartech-local-test"
readonly pki_root="$configuration_root/pki"
readonly temporary_root="$configuration_root/.pki-build.$$"
readonly service_names=(auth clients appointments interventions inventory billing accounting company)
readonly identity_names=(gateway auth-service clients-service appointments-service interventions-service inventory-service billing-service accounting-service company-service)
readonly existing_identity_names=(gateway auth-service clients-service appointments-service interventions-service inventory-service billing-service accounting-service)
add_company=false

if [[ "${1:-}" == "--add-company" ]]; then
  add_company=true
elif [[ "$#" -gt 0 ]]; then
  printf 'Usage: %s [--add-company]\n' "$0" >&2
  exit 2
fi

fail() {
  printf 'LOCAL-TEST PKI setup stopped: %s\n' "$1" >&2
  exit 1
}

[[ "$(id -u)" -eq 0 ]] || fail "Run this script with sudo."
command -v openssl >/dev/null || fail "OpenSSL is required."
[[ -d "$configuration_root" ]] || fail "Run install-php-pools.sh first to prepare the isolated configuration root."

if [[ "$add_company" == true ]]; then
  [[ -d "$pki_root" && ! -L "$pki_root" ]] || fail "--add-company requires the existing LOCAL-TEST PKI directory."
  [[ -s "$pki_root/ca.crt" && -s "$pki_root/ca.key" && ! -L "$pki_root/ca.crt" && ! -L "$pki_root/ca.key" ]] \
    || fail "The existing LOCAL-TEST CA is incomplete or unsafe; no key was changed."
  openssl x509 -in "$pki_root/ca.crt" -noout >/dev/null 2>&1 \
    || fail "The existing LOCAL-TEST CA certificate is invalid."
  openssl pkey -in "$pki_root/ca.key" -noout >/dev/null 2>&1 \
    || fail "The existing LOCAL-TEST CA private key is invalid."
  ca_certificate_fingerprint="$(openssl x509 -in "$pki_root/ca.crt" -pubkey -noout | openssl pkey -pubin -outform DER | sha256sum | cut -d' ' -f1)"
  ca_private_key_fingerprint="$(openssl pkey -in "$pki_root/ca.key" -pubout -outform DER | sha256sum | cut -d' ' -f1)"
  [[ "$ca_certificate_fingerprint" == "$ca_private_key_fingerprint" ]] \
    || fail "The existing LOCAL-TEST CA certificate and private key do not match."
  [[ "$(stat -c '%U:%G:%a' "$pki_root/ca.key")" == root:root:600 \
    && "$(stat -c '%U:%G:%a' "$pki_root/ca.crt")" == root:root:644 ]] \
    || fail "The existing LOCAL-TEST CA ownership/mode needs manual review."
  if [[ -e "$pki_root/ca.srl" || -L "$pki_root/ca.srl" ]]; then
    [[ -f "$pki_root/ca.srl" && ! -L "$pki_root/ca.srl" \
      && "$(stat -c '%U:%G:%a' "$pki_root/ca.srl")" == root:root:600 \
      && "$(cat "$pki_root/ca.srl")" =~ ^[A-Fa-f0-9]+$ ]] \
      || fail "The existing LOCAL-TEST CA serial file is unsafe; no certificate was issued."
  fi

  for identity_name in "${existing_identity_names[@]}"; do
    identity_directory="$pki_root/$identity_name"
    [[ -d "$identity_directory" && ! -L "$identity_directory" ]] \
      || fail "The existing LOCAL-TEST PKI is incomplete for $identity_name; no key was changed."
    for certificate_file in server.crt server.key client.crt client.key; do
      [[ -s "$identity_directory/$certificate_file" && ! -L "$identity_directory/$certificate_file" ]] \
        || fail "The existing LOCAL-TEST PKI is incomplete for $identity_name; no key was changed."
    done
    for certificate_file in server.crt client.crt; do
      openssl verify -CAfile "$pki_root/ca.crt" "$identity_directory/$certificate_file" >/dev/null \
        || fail "The existing LOCAL-TEST certificate for $identity_name does not chain to the preserved CA."
    done
  done

  company_directory="$pki_root/company-service"
  [[ ! -L "$company_directory" ]] || fail "Refusing to provision through a CompanyService PKI directory symlink."
  company_file_count=0
  for certificate_file in server.crt server.key client.crt client.key; do
    if [[ -e "$company_directory/$certificate_file" || -L "$company_directory/$certificate_file" ]]; then
      company_file_count=$((company_file_count + 1))
    fi
  done
  if [[ "$company_file_count" -eq 4 ]]; then
    for certificate_file in server.crt client.crt; do
      openssl verify -CAfile "$pki_root/ca.crt" "$company_directory/$certificate_file" >/dev/null \
        || fail "Existing CompanyService certificate does not chain to the preserved LOCAL-TEST CA."
    done
    [[ "$(stat -c '%U:%G:%a' "$company_directory/client.key")" == vct-local-test-company:vct-local-test-company:640 ]] \
      || fail "Existing CompanyService client-key ownership/mode needs manual review."
    [[ "$(stat -c '%U:%G:%a' "$company_directory/server.key")" == root:root:600 ]] \
      || fail "Existing CompanyService server-key ownership/mode needs manual review."
    [[ "$(stat -c '%U:%G:%a' "$company_directory/server.crt")" == root:root:644 \
      && "$(stat -c '%U:%G:%a' "$company_directory/client.crt")" == root:root:644 \
      && "$(stat -c '%U:%G:%a' "$company_directory")" == root:vct-local-test-company:750 ]] \
      || fail "Existing CompanyService PKI ownership/mode needs manual review."
    for certificate_kind in server client; do
      certificate_fingerprint="$(openssl x509 -in "$company_directory/$certificate_kind.crt" -pubkey -noout | openssl pkey -pubin -outform DER | sha256sum | cut -d' ' -f1)"
      private_key_fingerprint="$(openssl pkey -in "$company_directory/$certificate_kind.key" -pubout -outform DER | sha256sum | cut -d' ' -f1)"
      [[ "$certificate_fingerprint" == "$private_key_fingerprint" ]] \
        || fail "Existing CompanyService $certificate_kind certificate and private key do not match."
    done
    printf '%s\n' 'CompanyService PKI already exists and chains to the preserved LOCAL-TEST CA; no key was changed.'
    exit 0
  fi
  [[ "$company_file_count" -eq 0 ]] || fail "CompanyService PKI is partially present; preserve it and inspect it manually."
  [[ ! -e "$company_directory" ]] || fail "The CompanyService PKI directory already exists without its complete identity; preserve it and inspect it manually."
  getent passwd vct-local-test-company >/dev/null || fail "Create the CompanyService account before generating its certificate."

  company_pki_stage=""
  company_stage="$(mktemp -d /run/vicartech-local-test-company-pki.XXXXXX)"
  trap 'rm -rf -- "$company_stage"; if [[ -n "$company_pki_stage" ]]; then rm -rf -- "$company_pki_stage"; fi' EXIT
  install -d -o root -g root -m 0700 "$company_stage/company-service"
  openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out "$company_stage/company-service/server.key"
  openssl req -new -sha256 -key "$company_stage/company-service/server.key" \
    -subj '/CN=company-service' -out "$company_stage/company-service/server.csr"
  cat > "$company_stage/server.ext" <<'EXTENSIONS'
basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
subjectAltName=DNS:company-service,DNS:company-service.internal
EXTENSIONS
  openssl x509 -req -sha256 -days 825 -in "$company_stage/company-service/server.csr" \
    -CA "$pki_root/ca.crt" -CAkey "$pki_root/ca.key" -CAcreateserial \
    -extfile "$company_stage/server.ext" -out "$company_stage/company-service/server.crt"
  openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out "$company_stage/company-service/client.key"
  openssl req -new -sha256 -key "$company_stage/company-service/client.key" \
    -subj '/CN=company-service' -out "$company_stage/company-service/client.csr"
  cat > "$company_stage/client.ext" <<'EXTENSIONS'
basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature,keyEncipherment
extendedKeyUsage=clientAuth
EXTENSIONS
  openssl x509 -req -sha256 -days 825 -in "$company_stage/company-service/client.csr" \
    -CA "$pki_root/ca.crt" -CAkey "$pki_root/ca.key" -CAcreateserial \
    -extfile "$company_stage/client.ext" -out "$company_stage/company-service/client.crt"

  candidate_pki_stage="$pki_root/.company-service-pki.$$"
  [[ ! -e "$candidate_pki_stage" && ! -L "$candidate_pki_stage" ]] \
    || fail "A CompanyService PKI staging path already exists; preserve it and inspect it manually."
  company_pki_stage="$candidate_pki_stage"
  install -d -o root -g vct-local-test-company -m 0750 "$company_pki_stage"
  install -o root -g root -m 0600 "$company_stage/company-service/server.key" "$company_pki_stage/server.key"
  install -o root -g root -m 0644 "$company_stage/company-service/server.crt" "$company_pki_stage/server.crt"
  install -o vct-local-test-company -g vct-local-test-company -m 0640 \
    "$company_stage/company-service/client.key" "$company_pki_stage/client.key"
  install -o root -g root -m 0644 "$company_stage/company-service/client.crt" "$company_pki_stage/client.crt"
  for certificate_kind in server client; do
    openssl verify -CAfile "$pki_root/ca.crt" "$company_pki_stage/$certificate_kind.crt" >/dev/null \
      || fail "The generated CompanyService $certificate_kind certificate failed CA verification."
    certificate_fingerprint="$(openssl x509 -in "$company_pki_stage/$certificate_kind.crt" -pubkey -noout | openssl pkey -pubin -outform DER | sha256sum | cut -d' ' -f1)"
    private_key_fingerprint="$(openssl pkey -in "$company_pki_stage/$certificate_kind.key" -pubout -outform DER | sha256sum | cut -d' ' -f1)"
    [[ "$certificate_fingerprint" == "$private_key_fingerprint" ]] \
      || fail "Generated CompanyService $certificate_kind certificate and private key do not match."
  done
  mv -- "$company_pki_stage" "$company_directory"
  printf '%s\n' 'Added CompanyService mTLS credentials under the existing LOCAL-TEST CA. Existing certificates and keys were preserved.'
  exit 0
fi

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
