# CI/CD controls

## Required validation

Frontend CI must run reproducible dependency installation, TypeScript (`npm run build` includes `tsc -b`), Vitest, ESLint, and a production build for pull requests into each permanent branch and topic branch pushes.

Backend CI must run Composer validation and isolated Laravel suites for the root application and all seven services, plus Gitleaks. TEST promotions add MariaDB integration/migration and security suites. Release/main promotions add native PRODUCTION-LITE and artifact validation. Record skipped conditional jobs; a green job is not proof that a skipped test ran.

## Deployment boundaries

- CI validates code and publishes immutable artifacts; it does not deploy Production.
- TEST deployment must be initiated only from `test`, verify `vicartech-test`, back up first, deploy an already-tested immutable artifact, and run functional checks with rollback on failure.
- Production deployment must be initiated from `release`, require an explicit human approval/environment gate, verify `vicartech-oracle`, and use the same artifact digest that passed TEST.
- Backend image publication is a manually confirmed `workflow_dispatch` on `release` (`publish_images=yes`). Backend Production deployment is a separate manually confirmed `workflow_dispatch` on `release` (`deploy_production=yes`) and uses the `production` environment. Neither workflow runs on `main` or deploys automatically from a push.
- Frontend `build-images.yml` publishes an immutable ARM64 image after successful CI on `release`; this is an image publication, not a server deployment. The same SHA-tagged image is supplied to the backend Production workflow after TEST acceptance.

## Current workflow gaps

Backend CI already covers eight Composer manifests and eight Laravel suites; security and MariaDB suites are conditional on promotion targets. The native deployment artifact validation is conditional on `release`/`main`. There is no automated Oracle TEST deploy workflow yet.

Frontend CI now runs on PRs to the permanent branches and pushes to those branches plus underscore-named `feature_*` and `fix_*` topic branches. Frontend CI does not currently upload a standalone build artifact; GHCR publication runs after successful `release` CI. No workflow deploys the frontend to TEST.

Before adding deploy workflows, configure GitHub Environments and scoped TEST/Production secrets, pin all third-party actions to reviewed immutable SHAs, verify SSH host keys, create backups, use artifacts addressed by digest, and implement post-deploy health checks plus rollback. Never print secrets or rely on mutable tags for a release.

The backend workflow declares `environment: production`, but GitHub currently returns 404 for a configured `production` Environment. Until a reviewer-protected Environment and its scoped secrets are configured, the existing `deploy_production=yes` dispatch input and required human pull-request approval are the only configured human gates. Do not treat the YAML declaration alone as an environment approval rule.

Both repositories currently have one collaborator. All four backend permanent branches and frontend `main`/`develop` require one PR approval. The PR author cannot approve their own GitHub PR, so merge is intentionally blocked until an independent authorized reviewer is added. Do not remove the approval rule to work around this limitation.
