# PRODUCTION-LITE readiness and Oracle change plan

This review supplements the existing PRODUCTION-LITE draft. It does not alter
the Docker production profile, HOME, OFFICE, or the Oracle host. All commands in
the Oracle change plan are proposals only; run none until the operator approves
the complete change window.

## Architecture decision

Keep all seven Laravel applications and databases. Build the React application
in CI and publish only its static build. Keep Nginx, PHP-FPM, and MariaDB native
on the host. Do not install Node.js or Docker in production.

Use a separate PHP-FPM pool and Unix account for each Laravel service. A single
shared pool would run every service's PHP code as one Unix identity, so that
identity could read every service's `.env`, APP_KEY, signing keys, TLS private
keys, and writable storage. `clear_env` does not restore filesystem isolation.
That is not an acceptable trade for ViCarTech's service trust boundaries.

The requested initial value `pm.max_children=3` is represented in
`php-fpm/pool.conf.production-lite-review.template`. With seven isolated pools,
this is a ceiling of 21 FPM request workers, not three workers globally. The
reviewed `php8.3-fpm` systemd drop-in caps aggregate FPM memory at 500 MiB and
allows 32 tasks. The earlier draft's `TasksMax=12` is too low for 21 request
workers plus the master and must not be installed with the three-child setting.
Workers may be terminated or queued requests may fail at the memory cap. Do not
enable public traffic based on this ceiling alone. Run the measurement procedure
below at concurrency 1, 3, and 5; keep all services private until the results
show acceptable memory headroom, latency, and error rates.

The existing synchronous caller graph includes Auth checks and two-way
Inventory/Billing calls. It can temporarily occupy caller and callee workers at
the same time. Existing HTTP clients bound internal calls to 0.5 seconds to
connect and 2–3 seconds total; preserve those limits and never increase them to
hide saturation. Nginx's 60 second upstream read timeout is a final ceiling, not
an acceptable target latency. Measure queueing and 502/504 responses. A timeout
or saturation must fail closed and return a controlled error, never skip
authentication, authorization, signatures, or idempotency checks.

## Memory and background work

Keep the requested starting values: PHP-FPM ondemand, three children per
isolated pool, 10 second idle timeout and 300 requests per child; OPcache 128
MiB; MariaDB InnoDB buffer pool 128 MiB and 30 connections; existing 2 GiB
swap. The currently staged MariaDB example says 20 connections, so the operator
must use a reviewed copy with `max_connections=30` before applying it. Do not
replace MariaDB configuration wholesale; preserve the local-only bind address
and inspect the effective merged configuration first. The staged OPcache
example says 48 MiB while the live server currently reports 128 MiB; use the
reviewed 128 MiB file and verify the effective FPM value after reload. With
`opcache.validate_timestamps=0`, release activation must reload FPM so code is
not served from a stale opcode cache.

Do not start a worker for every service. The only queued notification domain is
Appointments. The existing profile has one bounded Appointments queue worker
(`MemoryMax=128M`) plus a once-per-minute scheduler service. This preserves
notification delivery without seven resident workers. If idle memory is still
too high, a later reviewed option is a `queue:work --stop-when-empty` systemd
timer; it adds up to one minute of queue delay and must be tested against the
notification product behavior before adoption.

## Current host findings relevant to the change

- Nginx, PHP-FPM 8.3, MariaDB 10.11, and OPcache are already installed and
  active. The only enabled Nginx site is the default site; no application
  release or TLS certificate is installed.
- MariaDB listens on `127.0.0.1:3306`; only system schemas were present at the
  inventory. The seven application schemas and the `vicartech` account were
  absent at that time.
- UFW is absent. The host uses iptables-nft rules: SSH is accepted and a later
  INPUT rule rejects other new inbound traffic. `rpcbind` listens on TCP and
  UDP 111. Do not flush or replace the Oracle-provided rules.
- Public HTTP and HTTPS probes timed out. Oracle Cloud ingress and host firewall
  must both be reviewed before enabling the site.

## Proposed Oracle network changes

### Oracle Cloud networking

In the VNIC subnet's active Network Security Group (or Security List, if no NSG
is attached), add only these inbound rules after confirming the public IPv4 is
still attached:

| Direction | Protocol | Destination port | Source | Purpose |
| --- | --- | ---: | --- | --- |
| Ingress | TCP | 80 | `0.0.0.0/0` | ACME HTTP-01 and HTTP-to-HTTPS redirect |
| Ingress | TCP | 443 | `0.0.0.0/0` | Public HTTPS application after authentication validation |

Retain the existing SSH rule exactly as configured. Do not add ingress for
3306, 8443, 9000, 111, or any other service port. Do not add IPv6 rules unless
the VNIC, routing, DNS, host firewall, and Nginx IPv6 listeners are explicitly
reviewed together. OCI rules alone do not make the host's reject rule permit
web traffic. The current host IPv6 INPUT policy is ACCEPT, so the prepared public
Nginx template binds IPv4 only. Do not add public IPv6 DNS or ingress until an
IPv6 firewall policy is separately reviewed.

### Ubuntu host firewall

UFW is not installed. The proposed host change is two idempotent ACCEPT rules
for new TCP connections to ports 80 and 443, inserted immediately before the
existing final INPUT reject. Keep the current established-connection, loopback,
ICMP, SSH, OUTPUT, and Oracle `InstanceServices` rules unchanged. Do not flush
iptables/nftables and do not change SSH. `scripts/apply-web-firewall.sh` prints
the planned commands by default and requires the explicit phrase
`--apply --confirm-web-ingress` to change the live IPv4 INPUT chain. It does not
persist rules across reboot; persistence requires a separately reviewed
systemd unit and must be approved with the host firewall change. Keep 111
blocked at OCI; separately investigate whether rpcbind is needed before
disabling its host service.

Apply public ingress only after HTTPS is installed and the authenticated
application smoke test has passed locally. The first public Nginx config is
`nginx/acme-bootstrap.conf.template`; it serves only ACME challenge files and
returns 404 for every other HTTP path. Port 80 may be opened for certificate
issuance only after DNS points to this host. Do not install the full
`public-site.conf.template` yet. After TLS issuance, stage a copy of that site
on `127.0.0.1:9443`, test TLS, login/CSRF, authenticated API routes, and rejected
unauthenticated/internal requests locally, then switch it to IPv4 port 443 and
open OCI/host ingress for 443. This keeps the business application private
until both TLS and authentication have passed.

## Directory and release contract

Use this root-owned layout, with service code immutable within each release:

```text
/srv/vicartech/
  releases/<40-character-main-commit>/
    frontend/                         # precompiled React assets
    services/{auth,clients,appointments,interventions,inventory,billing,accounting}-service/
  current -> releases/<active-commit>
  shared/private-storage/{appointments,billing}/
/etc/vicartech/                       # root-owned configuration, outside Git
  /etc/vicartech/services/<service>.env
  /etc/vicartech/secrets/              # database and backup credentials
  /etc/vicartech/tls/<service>/        # unique service cert/key pairs
  /etc/vicartech/keys/                 # unique HMAC keys
```

The seven Unix accounts must not read one another's release secrets, storage,
TLS keys, or HMAC keys. Nginx needs read-only access to the frontend and access
to each FPM socket through the `www-data` socket group. Release activation must
not run migrations implicitly. Use `scripts/switch-release.sh` only after the
release contains all seven locked applications, built static assets, and
private environment/storage links, a `release-manifest.json` proving that both
source commits are from `main` and their CI results succeeded, and the operator
explicitly confirms the backend commit SHA. It atomically switches `current`,
reloads FPM, and restores the previous symlink if reload fails. Database
migrations remain a separate, backed-up, one-service-at-a-time operation.

## Database, secrets, migrations, backup, and restore

The live phase 2 model uses seven service-specific database accounts and
private credential files. The legacy shared-user SQL template has been removed.
The compatibility entry points now call
`scripts/provision-service-databases.py`, which validates each existing account
and secret, creates only missing schemas or accounts, and adds only that
service's schema-level grant. It never resets a password, drops a schema, or
removes grants. Its default mode is read-only; `--apply` is required for
additive changes. Confirm the host inventory and backup before using it.

For each release, take and verify an encrypted backup first. Run each service's
Laravel migration independently with its own Unix account and environment;
never use `migrate:fresh`, `db:wipe`, `truncate`, or an all-services startup
migration. `scripts/migrate-service-reviewed.sh` requires the service name, the
full release SHA, an encrypted `.age` backup path, `--backup-verified`, and an
explicit `--apply --confirm-service SERVICE` pair. For rollback, switch code to the prior known-good release. A rollback
does not undo schema changes or new writes; use only backward-compatible
migrations and rehearse database restore into isolated empty schemas. Never
restore over populated production databases.

Keep secrets in root-controlled files outside the release and repository. Use
unique APP_KEYs, machine certificates, HMAC keys, and provider credentials per
service/caller relationship. Each service has a distinct MariaDB account and
password with access only to its own schema. Do not put any secret in GitHub
Actions logs, workflow YAML, release artifacts, or command-line arguments.

## Controlled measurement procedure

1. Use a private preproduction window on this host, with Nginx bound to loopback
   or the private VNIC and no public API routes. Do not load-test against real
   customer data; use an isolated seeded dataset and a dedicated authenticated
   test account.
2. Record baseline `free -b`, `/proc/meminfo`, `swapon --show`, `systemd-cgtop`,
   MariaDB RSS/PSS, FPM master RSS/PSS, and disk use while idle for 10 minutes.
3. Run `scripts/measure-load.py` with read-only authenticated URLs. Include a
   direct health URL for each service and protected GET URLs that exercise
   service-to-service Auth validation; include specific Inventory/Billing and
   Appointments/Clients routes only when the test dataset supports them.
4. Run concurrency levels 1, 3, and 5, for at least 5 minutes per level, then
   idle for 10 minutes. Capture p50/p95/max latency, status codes, PHP-FPM active
   workers/queue, MariaDB process memory and connections, MemAvailable, swap
   used, and any kernel OOM records or Nginx 502/504 entries.
5. Repeat after a controlled reboot only in an approved maintenance window.
   Verify MariaDB schemas and known test-record checksums, all service health
   routes, encrypted backup readability, and queue/scheduler operation.
6. Pass criteria: no OOM events; no unexpected 5xx/502/504; p95 below the
   agreed user-facing budget; at least 100 MiB MemAvailable at peak; no sustained
   increase in swap; all service calls complete within their existing timeout;
   and data checksums persist after restart. Record results before enabling
   public OCI ingress.

The load harness does not create, modify, or delete application data. It is
read-only by convention: the operator must supply GET URLs only.

The current GitHub Actions deployment example remains outside
`.github/workflows` and is intentionally inert. The release manifest format is
prepared, but a real uploader still needs a protected environment and an
approved deployment identity. Do not copy the existing interactive SSH key to
GitHub or change server SSH keys as part of this preparation. The existing
validated-main CI workflows remain the source of pass/fail evidence; a future
workflow must verify both source commits and checks before creating the release
manifest.

## Approval gate before any Oracle operation

No Oracle operation was performed while preparing this profile. Before any
server change, present the exact commands, files, restart impact, backup state,
and rollback method for approval. High-impact actions requiring explicit
approval include: creating MariaDB schemas/user/secrets; installing Unix users
and release files; applying migrations; changing host or OCI firewall rules;
installing TLS or public Nginx configuration; enabling background services;
and switching the live release. SSH configuration and keys remain untouched.
