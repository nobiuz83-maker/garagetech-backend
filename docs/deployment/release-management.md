# Release management

A release is a pair of immutable frontend/backend artifacts and a validation record. Build once, promote the same digests through TEST and Production, and never rebuild for a later environment.

## Release manifest

The manifest must include:

- release version and creation time;
- frontend and backend source commit IDs and repository refs;
- source-tree SHA-256, artifact SHA-256, and immutable image/artifact digests;
- frontend runtime-config schema version and a non-secret config revision;
- CI run IDs and conclusions, test totals, security scan result, migration validation, and TEST acceptance;
- database migration identifiers and backup/rollback reference;
- deployment environment, deployed commit, operator, and verification result.

Reject a release if a required field is missing, a digest differs, the source tree was dirty, or a required test was skipped. Tag the deployed release with an annotated semantic version only after Production verification.

## Frontend environment configuration

Current frontend behavior reads `VITE_API_BASE_URL`, `VITE_CLIENT_DATA_SOURCE`, `VITE_APPOINTMENT_DATA_SOURCE`, `VITE_WORKFLOW_API`, `VITE_WORKFLOW_COMPANY_ID`, and `VITE_GEOAPIFY_API_KEY` through `import.meta.env`; these values are compiled into JavaScript or influence its build. This prevents promoting an identical build across environments.

Target design: compile one artifact with same-origin relative API paths, then serve a small schema-validated `/runtime-config.json` (or `config.js`) before the application module. It may contain only public, non-secret settings: API base path, enabled API modules, and the public company identifier. Apply `Cache-Control: no-store` or a short controlled cache and record a config revision in the manifest. Backend authorization and company scoping remain authoritative; a company ID in browser configuration is not an access control.

Never put database credentials, APP_KEY, HMAC keys, mTLS material, session secrets, provider passwords, or private API credentials in a Vite variable or runtime config. `VITE_GEOAPIFY_API_KEY` is visible to browser users; restrict it by allowed origins and quota, or proxy the service server-side if it must be secret. Migrate compile-time settings incrementally with schema validation and tests before using one artifact for TEST and Production.
