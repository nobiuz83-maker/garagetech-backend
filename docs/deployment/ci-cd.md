# CI/CD controls

## Required pull request validation

Backend `.github/workflows/ci.yml` validates eight Composer manifests, eight isolated Laravel suites and Gitleaks on changes. Security and MariaDB migration/integration suites run for destination branches `test`, `release` and `main`; PRODUCTION-LITE artifact validation runs for `release` and `main`. Tag-only version validation and destination-conditional suites may be skipped for other event/branch types. A skipped job is not evidence that its test ran; inspect the job condition and destination before accepting the run.

The TEST destination requires the Composer, Laravel, security and MariaDB jobs listed by GitHub branch protection. CI must finish successfully before promotion. Never disable a required check to unblock a merge.

## Oracle TEST deployment

`.github/workflows/deploy-test.yml` runs only for a push to `test` or an explicit `workflow_dispatch`. A dispatch must select a full SHA that belongs to `test` and has successful TEST CI. The non-cancelling concurrency group prevents overlapping changes. The `test` GitHub Environment supplies the restricted SSH key and independently verified known-hosts entry.

Before sending a release, the workflow calls the restricted receiver's read-only `preflight`. It verifies the TEST Gateway and all seven services and validates the preserved immutable React artifact. The root receiver creates the encrypted pre-deployment snapshot before migrations, rejects destructive SQL previews, stages the exact backend SHA, preserves the existing frontend release link, and validates the effective authentication cookie configuration.

The deployment is successful only after the Gateway and seven service health endpoints pass, `GET /` returns the real React document, its referenced JavaScript and CSS assets are served, and `/clients` returns the same SPA document for direct navigation and refresh. The receiver records the backend SHA and frontend artifact path/index checksum in `/srv/vicartech/deployments/current.json`. A smoke-test failure returns a failed workflow and restores the previous code links and cookie configuration. Database and persistent storage rollback is never automatic.

After successful checks, the receiver updates its root-owned command scripts from the exact validated release so a later deployment uses the same tested implementation. The SSH account remains forced-command-only and can invoke only the approved receiver operations.

The automated frontend check confirms HTTP behavior and asset availability. It does not prove that Firefox or Chromium executed the React bundle without runtime errors; run the available isolated Playwright scenario or perform the requested browser acceptance before declaring that behavior validated. Do not substitute a synthetic HTML page or a health endpoint for the real React build.

## Branch protections observed on 2026-12-02

GitHub API inspection confirmed that all four backend permanent branches (`develop`, `test`, `release`, `main`) require pull requests and strict CI, enforce the rules for administrators, disallow force pushes and deletions, and require zero independent approvals. Frontend `develop` and `main` have the same settings. Frontend `test` and `release` do not exist; keep promotion blocked until their deployed source/artifact baseline is reproducible.

Recheck GitHub settings when repository rules change. Required checks must match the CI job names for each destination, and bypass actors must remain empty. Never weaken branch protection to work around a failing or missing check.

## Current incident status

The backend fix that preserves the existing frontend artifact and adds the React HTTP smoke checks is merged into backend `test` at `d9d012997812e028c0420efec2b858eaac063be4`. The automatic run stopped safely at preflight because Oracle TEST's installed forced-command gateway does not yet accept the new `preflight` operation. No new release was activated by that run. The live frontend remains HTTP 404 until the current receiver is updated from the validated TEST commit and the workflow is rerun successfully. Production was not changed.

The frontend is a separately retained static artifact. Do not build a new TEST/Production frontend from the current GitHub frontend branch until the deployed baseline has a reproducible source commit and compatible configuration. Backend and frontend SHA values must be recorded independently.
