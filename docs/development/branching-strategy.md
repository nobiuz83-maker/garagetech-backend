# Branching strategy

## Permanent branches

| Branch | Meaning | Allowed entry |
| --- | --- | --- |
| `develop` | Integrated development baseline | Approved feature/fix pull requests |
| `test` | Exact version deployed and accepted on Oracle TEST | Pull request from `develop` |
| `release` | Frozen candidate already validated on TEST | Pull request from `test` |
| `main` | Exact source revision validated and deployed to Production | Pull request from `release` after explicit authorization |

`main` must describe the deployed Production state, not merely the newest GitHub commit. `test` must describe the deployed Oracle TEST state. Keep release PRs and manifests tied to immutable commit IDs and artifact digests.

## Topic branches

Use `feature_<short_description>` or `fix_<short_description>`, always created from the current `develop`. Keep branches focused. Do not create feature work on `main`, `test`, or `release`.

## Promotion rules

1. `feature_*` or `fix_*` → `develop`: CI green and one human approval.
2. `develop` → `test`: CI green, versioned artifact prepared, TEST backup and rollback plan reviewed.
3. Deploy that exact artifact to Oracle TEST; verify health, auth, business flows, isolation, and security.
4. Obtain the user's TEST acceptance before opening `test` → `release`.
5. Freeze and sign the release manifest; verify backup and rollback; require a human approval.
6. Deploy the already validated artifact from `release` to Production only after explicit authorization.
7. Verify Production, then promote the deployed source state into `main` and create an annotated version tag.
8. Remove the temporary branch after its pull request is merged and required checks pass.

Any failure stops promotion. Fix it on a new `fix_*` branch from `develop`; do not patch a permanent branch directly.

## Bootstrap state (2026-12-02)

Backend permanent refs exist. Frontend GitHub `main` and frontend Production are not the same source state, and Oracle TEST's manifest has no frontend commit. Only frontend `develop` has been initialized, from CI-validated `main`; frontend `test` and `release` remain intentionally uncreated until their deployed baselines can be reproduced. See `docs/deployment/environments.md`.
