# Release notes

This folder holds one release-notes file for each Meridian release. The file is named after the release tag, for example `v0.0.633.md`.

## Releases

| Release | Previous | Notes |
|---|---|---|
| v0.0.862 | v0.0.861 | [v0.0.862.md](v0.0.862.md) |
| v0.0.861 | v0.0.860 | [v0.0.858.md](v0.0.858.md) |
| v0.0.860 | v0.0.859 | [v0.0.858.md](v0.0.858.md) |
| v0.0.859 | v0.0.858 | [v0.0.858.md](v0.0.858.md) |
| v0.0.858 | v0.0.857 | [v0.0.858.md](v0.0.858.md) |
| v0.0.857 | v0.0.856 | [v0.0.857.md](v0.0.857.md) |
| v0.0.856 | v0.0.855 | [v0.0.856.md](v0.0.856.md) |
| v0.0.855 | v0.0.854 | [v0.0.855.md](v0.0.855.md) |
| v0.0.854 | v0.0.853 | [v0.0.854.md](v0.0.854.md) |
| v0.0.853 | v0.0.852 | [v0.0.853.md](v0.0.853.md) |
| v0.0.852 | v0.0.851 | [v0.0.852.md](v0.0.852.md) |
| v0.0.851 | v0.0.850 | [v0.0.851.md](v0.0.851.md) |
| v0.0.850 | v0.0.849 | [v0.0.850.md](v0.0.850.md) |
| v0.0.849 | v0.0.848 | [v0.0.849.md](v0.0.849.md) |
| v0.0.848 | v0.0.847 | [v0.0.848.md](v0.0.848.md) |
| v0.0.847 | v0.0.846 | [v0.0.847.md](v0.0.847.md) |
| v0.0.846 | v0.0.845 | [v0.0.846.md](v0.0.846.md) |
| v0.0.845 | v0.0.844 | [v0.0.845.md](v0.0.845.md) |
| v0.0.844 | v0.0.843 | [v0.0.844.md](v0.0.844.md) |
| v0.0.843 | v0.0.842 | [v0.0.843.md](v0.0.843.md) |
| v0.0.842 | v0.0.841 | [v0.0.842.md](v0.0.842.md) |
| v0.0.841 | v0.0.840 | [v0.0.841.md](v0.0.841.md) |
| v0.0.840 | v0.0.839 | [v0.0.840.md](v0.0.840.md) |
| v0.0.839 | v0.0.838 | [v0.0.839.md](v0.0.839.md) |
| v0.0.838 | v0.0.837 | [v0.0.838.md](v0.0.838.md) |
| v0.0.837 | v0.0.836 | [v0.0.837.md](v0.0.837.md) |
| v0.0.836 | v0.0.835 | [v0.0.836.md](v0.0.836.md) |
| v0.0.652 | v0.0.640 | [v0.0.652.md](v0.0.652.md) |
| v0.0.640 | v0.0.639 | [v0.0.640.md](v0.0.640.md) |
| v0.0.639 | v0.0.638 | [v0.0.639.md](v0.0.639.md) |
| v0.0.638 | v0.0.637 | [v0.0.638.md](v0.0.638.md) |
| v0.0.637 | v0.0.636 | [v0.0.637.md](v0.0.637.md) |
| v0.0.636 | v0.0.635 | [v0.0.636.md](v0.0.636.md) |
| v0.0.635 | v0.0.634 | [v0.0.635.md](v0.0.635.md) |
| v0.0.634 | v0.0.633 | [v0.0.634.md](v0.0.634.md) |
| v0.0.633 | v0.0.632 | [v0.0.633.md](v0.0.633.md) |

Releases before v0.0.633 have no notes file in this folder. Their changes are in the git history.

## How a release number is made

The workflow `.github/workflows/build-and-deploy.yml` makes each release.

- It runs on a push to main. A push that changes only files under `docs/` or Markdown files does not start it.
- It can also be run by hand. The `version_bump` input is patch by default, or minor or major.
- It reads the latest tag of the form `vX.Y.Z`, bumps it and pushes the new tag.
- It builds the six images `ghcr.io/vantax-org/meridian-{api,frontend,worker,garage,nginx,updater}` with that tag, and sets the latest version in Meridian HQ.
- A newer push to main cancels a running build.

## How to write release notes

1. List the commits with `git log <previous tag>..HEAD`, and the changed files with `git diff --stat <previous tag>..HEAD`.
2. Use these sections in this order: Summary, Features, Fixes, Docs and training, Database migrations, Configuration changes, Deployment, Verification, Rollback, Known issues.
3. Name each change with its commit or pull request.
4. For database migrations, give the alembic head after the release and list each new revision file in `db/migrations/versions/`.
5. For configuration, give environment variable names only. Never write values, keys, tokens or passwords.
6. Do not name the customer, servers, addresses or people. Use roles.
7. Write plain prose in short sentences. Do not use marketing language.
8. Where a fact is not in the repository, write "To confirm" and the role that owns it.
9. Add the release to the table above.

Deployment steps are in [docs/meridian-update-guide.md](../meridian-update-guide.md). The cutover plan for the customer deployment is in [docs/project/cutover-and-go-live-plan.md](../project/cutover-and-go-live-plan.md).
