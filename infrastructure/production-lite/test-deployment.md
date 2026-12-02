# ViCarTech TEST deployment runbook

This runbook documents the private TEST host `vicartech-test`. It is separate from PRODUCTION, HOME, and OFFICE. Do not put machine IDs, private keys, database passwords, APP_KEY values, or HMAC material in this file or in Git.

## Installed profile

- Ubuntu 24.04.5 LTS, Nginx, PHP 8.3-FPM, Composer from Ubuntu's signed APT packages, and MariaDB 10.11.
- Two-GiB persistent swap; PHP-FPM `ondemand`, seven independent Unix users/pools/sockets, three children per pool, 10-second idle timeout, 300 requests per child, and a 500-MiB systemd memory ceiling.
- OPcache 128 MiB; MariaDB loopback-only with a 128-MiB InnoDB buffer pool and 30 maximum connections.
- Seven separate databases and seven SQL accounts, each limited to its own database.
- Internal TLS/mTLS on `127.0.0.1:8443`; the HTTPS Gateway listens only on `127.0.0.1:9443`. There is no public HTTP/HTTPS listener.
- No Docker or Node.js on the host. The frontend is precompiled off-host.
- Appointments uses its MariaDB queue. One systemd timer runs the scheduler each minute, and a second timer starts a short notification worker that exits when the queue is empty; no permanent queue worker is kept running.
- Current backend release: `f5a9942a11f30cc44e3e386701d5dc0f3c32fcc4`. The initial frontend artifact SHA-256 is `db37e21dd483b7c964b12a57c61a05bc01772781154c28809fc28a3a2e86b571`; TEST adds its warning banner to the deployed `index.html` only.

## Before every remote write

1. Use only `ssh vicartech-oracle-test`.
2. Confirm `hostname` is exactly `vicartech-test` and compare `/etc/machine-id` to the operator's separately stored TEST identity record. Never put that machine ID in this repository.
3. Stop if either check fails, SSH is unhealthy, or APT/dpkg reports an unfinished operation.
4. Take a root-only backup of any existing configuration before changing it. Before each migration, make and verify a database dump.
5. Do not change SSH, UFW/nftables, Oracle Cloud security lists, or public listeners. Do not run a release upgrade or automatic reboot.

A minimal guard for an interactive administrative session is:

```bash
[ "$(hostname)" = vicartech-test ] || exit 1
cat /etc/machine-id  # Compare manually with the operator's separately stored TEST identity.
sudo dpkg --audit
```

The identity record belongs outside the repository and should be readable only by the operator.

## Release procedure

1. Select a backend commit that has passed the required validation and matches the intended TEST baseline. Build a source-only release archive from that exact commit, including all seven `composer.lock` files and no `.env`, keys, or business data. Record its SHA-256 locally.
2. Precompile React off-host using relative API URLs and the API/server data-source flags for the modules that have backend routes. Add the TEST banner only to the TEST build. Record the artifact SHA-256.
3. Reconfirm the remote identity, transfer each artifact to `/tmp`, and compare its remote SHA-256 before extraction.
4. Extract into a new immutable directory under `/srv/vicartech/releases/<full-commit>/`. Keep persistent Laravel storage at `/srv/vicartech/shared/storage/<service>/` and private environments under `/etc/vicartech/services/`. Release source files are readable but not writable by the service users; secrets stay outside the release.
5. Keep one Unix account, one PHP-FPM pool/socket, one `APP_KEY`, one environment file, and one database account per service. Store unique database credentials in `/etc/vicartech/secrets/database/<service>/database.env` and the matching application environment. Use `root`-owned parent directories and service-only file access. Generate a fresh TEST CA, certificates, and HMAC keys; never copy PRODUCTION material.
6. Run, one service at a time, from that service's release directory:

   ```bash
   composer install --no-dev --prefer-dist --no-interaction --optimize-autoloader
   composer check-platform-reqs --no-dev
   ```

7. Before each migration, write a root-only dump to `/root/vicartech-config-backups/pre-migrations/`, verify it is non-empty, then run only:

   ```bash
   php artisan migrate --force --no-interaction
   ```

   Never use `migrate:fresh`, `db:wipe`, `truncate`, or destructive resets.
8. Prepare Nginx internal TLS virtual hosts and Gateway configuration in a staging file. Require mTLS on every internal listener, validate with `php-fpm8.3 -t` and `nginx -t`, and reload only after both checks pass. Keep the Gateway bound to loopback.
9. Switch the service and frontend symlinks only after the release is ready. Retain the previous release and its database backups. For rollback, point all seven service symlinks and `/srv/vicartech/current` to the prior release, validate configuration, then reload PHP-FPM/Nginx. Restore database dumps only as a separately reviewed operation; a code rollback alone must not trigger destructive schema changes.
10. Validate the seven `/api/health` endpoints through the Gateway, TLS verification and rejection without a client certificate, MariaDB grants, service-owned secret readability, memory/swap, CPU, disk, Nginx 502/504 logs, kernel OOM logs, and SSH. Record measurements without recording secret values.

## Browser access

On the operator's Ubuntu workstation, start the private tunnel:

```bash
ssh -N -o ExitOnForwardFailure=yes \
  -L 127.0.0.1:9444:127.0.0.1:9443 \
  vicartech-oracle-test
```

Import `/tmp/vicartech-test-ca/ca.crt` as a trusted certificate authority in the browser, then open `https://vicartech-test.localhost:9444`. The `.localhost` hostname keeps TEST cookies separate from any application using `localhost`; `SESSION_COOKIE` is `vicartech-test-session`, while Laravel's `XSRF-TOKEN` name is shared and therefore depends on the distinct hostname. Keep the tunnel running while using the application.

Every service that validates browser sessions must set `AUTH_SESSION_COOKIE_NAME` to the Auth service's `SESSION_COOKIE` value. In this TEST profile, both values must be `vicartech-test-session`; a business service's own `SESSION_COOKIE` remains separate.

No business account is provisioned. Login and authenticated workflows therefore remain unavailable until a separate, explicitly approved test-account setup. No production records were imported.
