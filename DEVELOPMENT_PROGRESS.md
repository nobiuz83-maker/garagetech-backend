# GarageTech development progress

Updated: 2026-12-10 (America/Toronto)

## Current branches and pull requests

- Backend: `fix/company-service-architecture`, PR #29.
- Frontend: `fix/company-service-architecture`, PR #5.
- Backend commits: `2c1a643` (journal) and `7b1de65` (supplier bills and payments).
- Frontend commits: `a3aa624` (server journal UI) and `8f5eb8e` (server expense workflow).
- Current pushes are on the existing PR branches. Neither PR has been merged.

## Functionality already present on the PR branches

- InventoryService API-backed suppliers, products, purchase drafts, receipts, stock movement, returns, and cancellation workflows.
- InterventionsService API-backed interventions/status transitions, part consumption, and company-scoped service catalogue overrides.
- BillingService API-backed invoice and customer payment workflows.
- AccountingService company-scoped journal entries, default chart, closed periods, balanced entry validation, and idempotency (`2c1a643`).
- Accounting frontend journal integration for workflow API mode (`a3aa624`).

These items have targeted tests and earlier CI evidence on their respective PR revisions. This does not establish full browser acceptance of all business workflows.

## Partially developed in the current operation

- Accounting expenses and supplier bills: relational MariaDB tables, company-scoped API, optimistic draft edits, tax registration settings, posting to balanced journal entries, idempotent supplier payments, and a React screen using the API.
- Bill posting freezes the GST/QST registration state and tax-credit amounts. Payment transactions reject overpayment and are serialized with the company accounting lock.
- Local verification: AccountingService feature tests passed (5/5, 55 assertions); Pint passed. Frontend accounting repository tests passed (5/5); TypeScript/Vite build passed; ESLint exited successfully with 10 existing hook warnings. The build reports a large-chunk advisory.
- The backend feature tests use an isolated SQLite database. The newly added tables have not yet passed the PR's MariaDB CI run; wait for CI before considering this slice validated for MariaDB.

## Known limitations and unresolved work

- Accounting bill purchase-order and receipt references are deliberately rejected until InventoryService can verify that the referenced records belong to the active company. The UI explains this limitation. Add a company-scoped internal verification contract before enabling those links.
- Accounting supplier credit notes, supporting-attachment server storage, custom financial accounts, mileage, treasury, full tax/threshold reports, commercial synchronization, and complete server reports remain unfinished.
- Commercial estimates, approval/conversion workflows and other localStorage/IndexedDB accounting sources still need server persistence and a safe idempotent import path. Local data has not been deleted.
- End-to-end authenticated browser acceptance across all eight services has not been completed.
- Do not infer a deployed version from the PR branch SHA.

## Test and CI evidence

- Current local backend targeted suite: `php artisan test --compact tests/Feature/AccountingJournalApiTest.php` — 5 passed, 55 assertions.
- Current local backend formatting: `vendor/bin/pint --dirty --format agent` — passed.
- Current local frontend targeted suites: `npm test -- --run src/features/accounting/accounting.api.repository.test.ts src/features/accounting/accounting.bills.repository.test.ts` — 2 files and 5 tests passed.
- Current local frontend build: `npm run build` — passed; large bundle advisory remains.
- Current local frontend lint: `npm run lint` — passed with 10 hook dependency warnings.
- The preceding journal PR revisions passed backend MariaDB migration/integration and security checks, and frontend CI/browser smoke test. Obtain new check results for the expense commits before relying on them.
- CI for backend SHA `7b1de65` is running/queued (GitHub Actions runs `48683043004`, `48683050917`).
- CI for frontend SHA `8f5eb8e` is queued (GitHub Actions run `48683054289`).

## LOCAL-TEST state

- Read-only request to `https://vicartech-local.localhost:8444/` returned HTTP 200 with normal certificate verification on 2026-12-10.
- This only confirms the HTTPS Nginx page responds. Authenticated application behavior, backend release SHA, all eight service states, and data persistence were not checked in this stopping operation.
- No LOCAL-TEST migration, deployment, restart, database write, or backup operation was run. No OFFICE/HOME environment or standard system service was changed.

## Next task to resume

Implement and test a trusted, company-scoped InventoryService ownership check for purchase orders and receipts, then enable validated purchase/receipt associations in AccountingService bills. Start from the current backend/frontend worktree commits and this file; do not repeat repository/PR discovery or the accounting bill implementation. After that, continue the remaining accounting server workflows, run CI, and only then perform the separate backup/identity/migration/deployment preflight for LOCAL-TEST.
