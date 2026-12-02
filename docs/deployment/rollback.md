# Deployment rollback

## Before deployment

1. Verify the target alias and host identity (`vicartech-test` or `vicartech-amd-vnic`) and confirm the expected environment.
2. Verify the release manifest, source commit, artifact digest, CI, TEST acceptance, and explicit Production approval where applicable.
3. Create and verify an encrypted backup of databases and required configuration. Record its path and checksum. Preserve current releases and the current symlink target.
4. Review migrations. Prefer additive, forward-compatible changes. Never run destructive schema/data commands as rollback.

## Application rollback

For native deployments, retain versioned release directories and switch the `current` symlink atomically to the last verified release. Restore the matching frontend/backend artifact pair and private environment links, validate Nginx/PHP-FPM configuration, reload only after syntax checks, then run health and authenticated API checks. The PRODUCTION-LITE `switch-release.sh` is an operator tool; review the target and manifest before use.

For Docker Production, use the existing `infrastructure/production/rollback.sh` only with verified immutable image digests and its documented backup/health checks. Do not remove volumes or run `docker compose down -v`.

## Database rollback

Do not restore over a populated database blindly. Prefer a forward fix for additive migrations. A data restore requires a verified backup, an isolated target or explicit operator-approved recovery plan, and preservation of the pre-restore state. Never use `migrate:fresh`, `db:wipe`, `TRUNCATE`, or broad deletes on existing customer data.

After rollback, verify login, `/api/user`, `/api/v1/clients`, all required modules, tenant isolation, security checks, and logs. Record the deployed digest, rollback reason, backup checksum, and results in the release manifest.
