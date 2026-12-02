# ViCarTech environments

| Environment | Purpose | Access and runtime | Data policy |
| --- | --- | --- | --- |
| HOME | Local development | Local tooling; branches `develop`, `feature_*`, `fix_*` | Synthetic data only |
| OFFICE | Local development | Local tooling; branches `develop`, `feature_*`, `fix_*` | Isolated local data |
| Oracle TEST | Acceptance and integration | SSH alias `vicartech-oracle-test`; native Nginx, PHP-FPM, MariaDB | Synthetic company and records only |
| Oracle Production | Live service | SSH alias `vicartech-oracle`; native Nginx, PHP-FPM, MariaDB | Real customer data; explicit approval required |

Never copy Production secrets or customer data into another environment. Use distinct company IDs, databases, accounts, APP_KEYs, HMAC keys, and mTLS identities. Do not install Docker or Node.js on Oracle hosts as part of ordinary deployment. Do not change network rules as part of an application release.

## Observed deployment state on 2026-12-02

Read-only SSH inspection confirmed:

- TEST host `vicartech-test`, Ubuntu 24.04.5, Nginx 1.24.0, PHP 8.3.6, MariaDB active, native PHP-FPM. Backend release manifest says commit `f5a9942a11f30cc44e3e386701d5dc0f3c32fcc4`. Its frontend manifest field is `null`; Nginx currently serves `/srv/vicartech/releases/frontend-c9b9ac873151682687ee71380c0b14e35a6b58e8b0bcfa96103d666729d95c8f`, which has no source commit recorded.
- Production host `vicartech-amd-vnic`, Ubuntu 24.04.5, Nginx 1.24.0, PHP 8.3.6, MariaDB active, Docker inactive; native Nginx/PHP-FPM. Backend commit is also `f5a9942a11f30cc44e3e386701d5dc0f3c32fcc4`. Its frontend manifest points to commit `96ce173b61d2246dbdeeab238aed1a702614b492` plus working-tree changes, with source/build/install hashes recorded in the server manifest. That frontend is not the current GitHub `main` (`f3e9425`) and is not reproducible from the commit alone.
- The backend GitHub branch chain exists (`develop`, `test`, `release`, `main`), but their tips differ from the shared deployed backend commit. Do not infer deployment from a branch tip.
- Frontend only had `main`; `develop` was initialized from CI-validated `main`. Frontend `test` and `release` are withheld until deployed frontend source/artifacts are mapped to reproducible GitHub commits.

These findings are status records, not authorization to deploy or change a server. Until the frontend source is recovered and reproducibly built, pause promotion to TEST and Production. Preserve all current releases and manifests.
