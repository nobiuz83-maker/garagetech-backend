#!/usr/bin/env bash
set -euo pipefail

confirmation_phrase="--confirm-web-ingress"
apply_requested=false
confirmation_provided=false
for argument in "$@"; do
  case "$argument" in
    --apply) apply_requested=true ;;
    "$confirmation_phrase") confirmation_provided=true ;;
    *) echo "Usage: $0 [--apply $confirmation_phrase]" >&2; exit 2 ;;
  esac
done

if [[ "$apply_requested" == true && "$confirmation_provided" != true ]]; then
  echo "Live firewall changes require --apply $confirmation_phrase." >&2
  exit 2
fi

cat <<'PLAN'
Planned host changes (IPv4 only): allow NEW TCP 80 and 443 immediately before
the existing final INPUT reject. SSH, IPv6, OUTPUT and Oracle metadata rules
are not changed. OCI Security List/NSG rules are separate and are not changed.
PLAN

if [[ "$apply_requested" == false ]]; then
  echo "Dry run only. No firewall rule was changed."
  exit 0
fi
if [[ "$(id -u)" -ne 0 ]]; then
  echo "Run the explicitly approved live change as root." >&2
  exit 1
fi
command -v iptables >/dev/null || { echo "iptables is unavailable." >&2; exit 1; }

insert_before_final_reject() {
  local destination_port="$1"
  local reject_line
  if iptables -C INPUT -p tcp -m conntrack --ctstate NEW --dport "$destination_port" -j ACCEPT 2>/dev/null; then
    echo "IPv4 TCP port $destination_port already has the requested ACCEPT rule."
    return
  fi
  reject_line="$(iptables -L INPUT --line-numbers -n | awk '$2 == "REJECT" { line = $1 } END { print line }')"
  if [[ -z "$reject_line" ]]; then
    echo "No INPUT reject rule was found; refusing to guess its placement." >&2
    return 1
  fi
  iptables -I INPUT "$reject_line" -p tcp -m conntrack --ctstate NEW --dport "$destination_port" -j ACCEPT
  echo "Added IPv4 TCP port $destination_port before the existing INPUT reject."
}

insert_before_final_reject 80
insert_before_final_reject 443
iptables -S INPUT
echo "Rules are live but not persistent across reboot. Persistence needs a separate approved change."
