# ViCarTech Git workflow

This workflow applies to `garagetech-frontend` and `garagetech-backend`.

## Before work

1. Run `git status --short --branch`, `git branch --show-current`, and `git remote -v` in each affected repository.
2. Preserve every existing tracked, staged, and untracked change. Do not use `git reset --hard`, `git clean`, or force-push.
3. Fetch `origin` and verify that `develop` is the branch base. If it is missing or does not represent an approved development baseline, stop and record the bootstrap exception before creating another branch.
4. Start from a clean worktree or use an isolated worktree. Never mix unrelated changes into a commit.

## Branches and pull requests

- New feature: `feature_<short_description>` from `develop`.
- Bug fix: `fix_<short_description>` from `develop`.
- Push the topic branch and open a pull request to `develop`.
- Wait for all required CI checks and one human approval. Resolve review threads before merging.
- Each repository currently has only one collaborator (the owner). GitHub does not allow a pull-request author to approve their own PR, so merges are blocked until a second authorized reviewer is added. Do not bypass or weaken this rule.
- Promote only through pull requests: `develop` to `test`, `test` to `release`, then `release` to `main` after production authorization and deployment validation.
- Keep the topic branch until the pull request is merged and the destination checks pass; then delete it.

## Commits and safety

Use descriptive, scoped commit messages. Review staged names and diffs, scan all staged files and commits for secrets, and run targeted tests before committing. Never commit `.env` files, credentials, TLS keys, database dumps, customer exports, generated private configuration, or environment-specific secrets.

Deploy only an immutable commit or release artifact already pushed to GitHub. Do not deploy a dirty worktree. Do not deploy to Production without the user's explicit authorization. Never rewrite a permanent branch history.

## Current bootstrap exception

The backend's former local `master` root was unrelated to GitHub history. Its files were reconciled in an isolated worktree based on `origin/develop`; the original local repository and a full archive remain intact. Frontend `develop` was initialized from CI-validated GitHub `main` because it did not exist. That does not certify `main` as the deployed Production source: see `docs/deployment/environments.md`. Do not promote frontend branches until that deployment discrepancy is resolved.
