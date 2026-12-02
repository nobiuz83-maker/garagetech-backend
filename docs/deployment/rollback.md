# Deployment rollback

## Mandatory pre-deployment checks

1. Verify the environment alias and identity (`vicartech-oracle-test` or `vicartech-oracle`), exact hostname and the operator's private machine identity record.
2. Record the active backend SHA, frontend artifact path/digest, current HTTP result and release symlink targets.
3. Confirm successful CI for the exact commit and inspect skipped jobs against their event/branch conditions.
4. Create and verify the encrypted backup of all seven databases and required private configuration. Record only its path and checksum; keep keys and data outside Git and logs.
5. Review migration previews and ensure the release has a tested application rollback. Stop before mutation if any required check fails.

## Critical post-deployment checks

For TEST, verify HTTPS certificate validation, Nginx/Gateway, all seven microservices, database connectivity, effective cookie names, the deployed backend SHA, and the real React `index.html`, every referenced JS/CSS asset and a direct SPA route such as `/clients`. Run the available isolated Playwright flow when its test account and tooling are present. A green API health endpoint alone does not validate the application.

A critical smoke failure means the deployment failed. The release receiver restores the previous backend aliases, frontend link and cookie configuration, reloads the relevant runtime, then checks the prior release. Keep the failure logs and the encrypted backup. Verify rollback success from HTTP results and the deployment manifest; do not infer it from a successful rollback command alone.

For native deployments, preserve each immutable release directory and switch the `current` symlink only after staging succeeds. Validate Nginx/PHP-FPM configuration before reload. For Docker, restart only the affected services and preserve every named volume. Never use `docker compose down -v`.

## Database rollback

Application rollback does not restore a database. Prefer additive, backward-compatible migrations and a forward fix. Never automatically restore a database or reverse a migration that could remove recent transactions. A data restore requires a separately reviewed recovery plan, a verified encrypted backup, an isolated target where possible, and preservation of the pre-restore state. Never run `migrate:fresh`, `db:wipe`, `TRUNCATE`, or broad deletes against existing data.

If an application rollback cannot be shown safe or its verification fails, stop further deployment and request human intervention. After successful recovery, record both application artifact identities, the rollback reason, backup checksum, smoke results and any unvalidated browser behavior.
