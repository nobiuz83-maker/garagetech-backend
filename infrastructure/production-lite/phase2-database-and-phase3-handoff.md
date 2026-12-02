# PRODUCTION-LITE phase 2 database and phase 3 handoff

## Oracle state after phase 2

The Oracle host has seven empty MariaDB schemas and seven independent local accounts. No Laravel migrations or business data were imported.

| Service | Schema | MariaDB account | Private DB environment file |
| --- | --- | --- | --- |
| AuthService | `auth_db` | `vicartech_auth` | `/etc/vicartech/secrets/database/auth/database.env` |
| ClientsService | `vicartech_clients` | `vicartech_clients` | `/etc/vicartech/secrets/database/clients/database.env` |
| AppointmentsService | `vicartech_appointments` | `vicartech_appointments` | `/etc/vicartech/secrets/database/appointments/database.env` |
| InterventionsService | `vicartech_interventions` | `vicartech_interventions` | `/etc/vicartech/secrets/database/interventions/database.env` |
| InventoryService | `vicartech_inventory` | `vicartech_inventory` | `/etc/vicartech/secrets/database/inventory/database.env` |
| BillingService | `vicartech_billing` | `vicartech_billing` | `/etc/vicartech/secrets/database/billing/database.env` |
| AccountingService | `vicartech_accounting` | `vicartech_accounting` | `/etc/vicartech/secrets/database/accounting/database.env` |

Each MariaDB account has database-level privileges for its own schema only. Each database environment file is mode `0640`, owned by `root` and the matching service group. The service-specific directory is `root:<service-group>` mode `0710`; parent secret directories are mode `0711` so a service can traverse the path without listing it. Cross-service file reads and cross-schema connections were denied during validation.

MariaDB remains a single native instance bound to `127.0.0.1:3306`, with a 128 MiB InnoDB buffer pool and 30 maximum connections. The previous private-phase mTLS Nginx listeners remain bound to `127.0.0.1:8443`.

The root-only pre-change snapshot is under `/var/backups/vicartech-config/phase2-20261201T160554Z/`. Its MariaDB dump and system-configuration archive passed SHA-256 verification. No password values belong in this repository or in deployment logs.

## Phase 3 sequence

1. Select a validated `main` revision and record its commit SHA. Confirm the host has enough free disk and memory before copying code.
2. Build or install dependencies in a controlled release directory for each independent Laravel service. Do not install Node.js or Docker on Oracle. Keep immutable release directories and a separately maintained `current` symlink per service.
3. Create each service's private `.env` from that service's checked-in example and the production-only values. Keep a unique `APP_KEY`, service URL, TLS identity, HMAC relationship key, and persistent storage path per application. Merge only that service's `database.env` values into its `.env`; do not copy credentials between service environments.
4. Set the application tree and `.env` so the matching Unix service account can read its own files and write only its own storage/cache directories. Nginx should only need read access to static assets and access to the FPM socket.
5. Before migrations, take a fresh encrypted/off-host backup and verify its contents. The phase 2 SQL snapshot is a pre-creation recovery point, not a substitute for a current application-data backup.
6. Run `php artisan about` and `php artisan migrate:status` for one service at a time. Review pending migrations for destructive operations. Run that service's `php artisan migrate --force --no-interaction` only after its backup is verified; capture exit status and migration output without secrets. Do not use `migrate:fresh`, `db:wipe`, or destructive schema resets.
7. Verify the schema and application health locally through the loopback Nginx/mTLS path, then proceed to the next service. Preserve the previous release and switch the `current` symlink back if a deployment check fails.
8. Do not enable a public application site, public HTTPS routing, or GitHub Actions deployment until the domain, public TLS certificate, authentication, and protected deployment workflow have been explicitly reviewed.

## Open implementation checks before application deployment

- The `provision-shared-database.sh` and `provision-databases-reviewed.sh` names are retained as compatibility entry points; both now call the idempotent, per-service `provision-service-databases.py`. The obsolete shared-account SQL template has been removed. Default mode is read-only; `--apply` adds only missing schemas/accounts and own-schema grants without rotating existing passwords.
- The server currently has no Laravel releases or complete production `.env` files. FPM pools and sockets are ready, but application routes and migrations are not yet available to exercise.
- The frontend must be built outside Oracle and copied as static files only. No public application site or automatic deployment is enabled by phase 2.
- Run a controlled load test after application release; the seven pools each allow up to three children while the FPM systemd cgroup is capped at 500 MiB. Monitor aggregate FPM and MariaDB memory, swap, OOM records, and 502/504 responses before accepting real data.
