# Development guide

This page is for the engineers who will change Meridian after hand-over. It covers local setup, tests, CI and the rules for pull requests. The full test how-to is [docs/testing-guide.md](../testing-guide.md); this page does not repeat it.

## Repository layout

| Path | What |
|---|---|
| `api/` | FastAPI application: routes in `api/routes`, logic in `api/services` |
| `workers/` | Celery tasks for the worker and beat, for example `workers/tasks/run_extraction.py` |
| `sap/` | SAP connectors, including the RFC reader `sap/rfc.py` |
| `checks/` | Rule catalogue and rule tooling |
| `db/` | Schema and Alembic migrations (`db/migrations`) |
| `frontend/` | Next.js interface; see [design-and-i18n.md](design-and-i18n.md) |
| `docker/` | Compose files and Dockerfiles for the customer deployment |
| `scripts/` | Operations scripts (`update.sh`, `backup.sh`, `restore.sh`) and tooling |
| `tests/` | Python tests |
| `docs/` | Documentation, release notes (`docs/releases`), project logs (`docs/project`) and this pack |

## Local setup

- Python 3.12 with `pip install -r requirements.lock`, run from the repository root with `PYTHONPATH=$PWD`.
- Node and `npm ci` in `frontend/`. `npm run dev` starts the interface; add `?fixture=1` to work without a backend.
- A full local stack: `docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d`, then `docker compose exec api alembic upgrade head`, then seed synthetic data with `python scripts/e2e-seed-data.py`. Details in [docs/testing-guide.md](../testing-guide.md#a-live-stack).
- Use only synthetic test data. Never copy customer extracts to a development machine.

## Tests

### Python

- `pytest tests/ -q` runs the suite. Postgres tests skip without a database; set `MERIDIAN_TEST_DB_URL` to a throwaway Postgres 16 to run them.
- CI splits the suite into 10 shards (`PYTEST_SHARD=<n>/10`, split per test id in `tests/conftest.py`). Each shard has a 60-minute limit. If a shard nears the limit, add one to the matrix in `unit-tests.yml` and to `PYTEST_SHARD`.
- `ruff check .` and `python scripts/mypy_ratchet.py` must pass. The mypy ratchet fails when the error count rises.
- Rule content gates: `python -m checks.rule_reconciler --strict` and `python scripts/generate_ddic_rules.py --check`.

### Frontend

In `frontend/`: `npm run typecheck`, `npm run lint`, `npm run lint:tokens`, `node scripts/i18n-extract.mjs`, `npm run check:contrast`, `npm test`, and `npm run build && npx playwright test`. See [design-and-i18n.md](design-and-i18n.md#checks-that-guard-the-interface).

## OpenAPI snapshot

The frontend keeps a snapshot of the api schema at `frontend/lib/api/v2/fixtures/openapi.json`. When a backend route or model changes, regenerate it from the repository root:

```bash
MERIDIAN_ENV=development PYTHONPATH=$PWD python -c "import json; from api.main import app; print(json.dumps(app.openapi()))" > frontend/lib/api/v2/fixtures/openapi.json
```

Commit the regenerated file in the same pull request as the route change.

## CI workflows

All workflows are in `.github/workflows/`. The measured coverage and gaps are in [docs/diligence/quality.md](../diligence/quality.md).

| Workflow | Runs on | What it gates |
|---|---|---|
| `unit-tests.yml` | Pull requests, except those that change only `frontend/`, `docs/` or Markdown files; push to main; on demand | ruff, the mypy ratchet, the lock-file test, test collection, pytest in 10 shards with Postgres and Redis. Coverage is measured and combined on main only |
| `aurora-e2e.yml` | Pull requests and pushes to main touching the frontend | Typecheck, lint, Vitest with coverage floor, token lint, i18n (en, de, ja), contrast; then Playwright on the production build in demo mode, with axe accessibility checks on every page |
| `fullstack-e2e.yml` | Pull requests on the listed paths, push to main | One path through the real product: Postgres, Redis, storage, api, worker and the production frontend, seeded with synthetic data, then browser steps of the acceptance test |
| `rls-tests.yml` | Pull requests on migrations and tenant-sensitive code, push to main | Row-level security: one tenant cannot read another's data |
| `rollback-schema.yml` | Pull requests on migrations, push to main | The previous release's code still runs on the new schema. `update.sh rollback` restores images, not the database, so this must hold |
| `deploy-smoke.yml` | Pull requests on the deploy surface | A clean install on Ubuntu from source: renders the customer compose file, boots the stack, checks `/health` |
| `perf-400k.yml` | Weekly, on demand, and pull requests touching the engine | Exact defect counts and a time budget at 400,000 rows |
| `security-scan.yml` | Pull requests on dependency files, weekly | pip-audit and npm audit; fails on high or critical |
| `dependency-audit.yml` | Pull requests on dependency files, push to main, weekly | pip-audit over `requirements.lock`, npm audit, and the committed CycloneDX SBOMs under `docs/diligence/sbom/` must match the code |
| `image-scan.yml` | Pull requests touching a Dockerfile, push to main, weekly | Trivy scan of the production images; fails on high or critical |
| `build-and-deploy.yml` | Push to main, on demand | Computes the next `vX.Y.Z`, tags it, builds and pushes the six images to GHCR with an SBOM each, creates the GitHub release with the SBOMs attached, and publishes the version to the Meridian licence server so installations offer it |
| `record-help-videos.yml` | On demand | Records the help videos in demo mode as an artifact. A maintainer reviews and commits them to `frontend/docs/help-videos/` |

The main branch has no required checks. CI results must be read before merging; nothing blocks a merge automatically.

## Pull request rules

- Branch from `main`. One pull request per coherent change. Several small changes may go on one branch.
- Commits and pull requests are authored as "NXT Meridian".
- Do not use `gh pr merge --auto`. With no required checks it merges at once, before CI has run. Wait for the checks, then merge by hand.
- Every merge to main that changes more than `docs/` or Markdown files creates a release. Write a release note in `docs/releases/vX.Y.Z.md` for each release and add it to [docs/releases/README.md](../releases/README.md).
- A change to a backend route regenerates the OpenAPI snapshot. A change to visible text updates all three catalogues.
- A migration must keep the previous release working (see `rollback-schema.yml`).
- Never commit secrets, `.env` files or customer data.
- Do not deploy while an extraction runs, except the api and frontend (see [runbooks.md](runbooks.md#13-deploy-api-and-frontend-only-and-restart-rules-during-an-extraction)).
