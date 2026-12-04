# System test plan

Author: NXT Meridian. Written 4 December 2026 against commit `bc1baf7d1`. Status: draft for review by the test lead.

This plan covers the whole Meridian platform: the check engine and its rules, the API, the database and its row-level security, the workers, the frontend, the deployment scripts and the data the platform reports. Its goal is zero defects at release. The plan states, for each test layer, what is in scope, what exists today, what is missing, how to run it and what counts as a pass. The baseline run of the Python suite taken on 4 December 2026 is in the appendix, with every skip classified.

[test-strategy-and-report.md](test-strategy-and-report.md) remains the short summary of the test layers. This plan is the detailed version and the release gate.

## 1. Exit criterion

A release passes this plan only when all of the following hold on the release commit:

- 0 failing tests in every layer below.
- 0 unexplained skips. Every skip names its reason in the skip message, and the reason is one of the classes in section 13. A skip whose reason is "needs a service" must run in some CI job that provides the service.
- 0 flaky tests. Each CI job passes three consecutive runs on the same commit with no retry.
- 0 open defects of any severity (section 12). A defect closes only with a test that failed before the fix and passes after it.

## 2. Layers at a glance

| # | Layer | Main tool | CI job | Pass criterion |
|---|---|---|---|---|
| 1 | Unit and rule correctness | pytest | `unit-tests.yml` (10 shards) | 0 failed, 0 unexplained skips |
| 2 | Contract | pytest, vitest | `unit-tests.yml`, `aurora-e2e.yml` | snapshot equal, every fixture valid |
| 3 | Security | pytest, pip-audit, npm audit, Trivy | `rls-tests.yml`, `unit-tests.yml`, `security-scan.yml`, `dependency-audit.yml`, `image-scan.yml` | 0 failed, 0 high or critical findings without a dated waiver |
| 4 | Integration | Playwright on the full stack | `fullstack-e2e.yml` | every seeded object journey passes |
| 5 | User interface | Playwright, vitest, axe, scripts | `aurora-e2e.yml` | every route has a passing spec, axe 0 violations |
| 6 | Performance | pytest `-m perf` | `perf-400k.yml` | within the time and memory budgets |
| 7 | Operations | bash, pytest, compose | `deploy-smoke.yml`, `rollback-schema.yml`, unit tests | update, rollback and restore proven on each release |
| 8 | Data accuracy | pytest | `unit-tests.yml` | formula, caps, pass rates and export formats pinned |

## 3. Layer 1: unit and rule correctness

**Scope.** Every Python module under `api/`, `checks/`, `workers/`, `sap/`, `agents/`, `db/` and `scripts/`, and every enabled YAML rule.

**What exists today.** 818 `test_*.py` files under `tests/`. The default run excludes the `perf` marker. `tests/checks/test_rule_proofs.py` builds an automatic positive and negative proof for every enabled rule: one row that must pass and one that must fail. `checks.rule_reconciler --strict` and `scripts/generate_ddic_rules.py --check` run before pytest in CI. 141 files end in `_pg` and need the test Postgres; they skip without `MERIDIAN_TEST_DB_URL` and run in CI, where `unit-tests.yml` provides Postgres 16 and Redis 7.2.

**Per-module rule coverage.** The automatic proof covers every rule. The table below counts the rules that a hand-written test also names by check id. Those tests assert real SAP edge cases the automatic proof cannot know. 17,316 rules are enabled over 47 modules, 1,481 are disabled, and 2,562 enabled rules are named in a hand-written test.

| Module | Enabled | Hand-tested | Not hand-tested | Share |
|---|---|---|---|---|
| material_master | 1277 | 542 | 735 | 42% |
| sd_sales_orders | 1236 | 36 | 1200 | 3% |
| employee_central | 1185 | 513 | 672 | 43% |
| mm_purchasing | 1038 | 70 | 968 | 7% |
| quality_management | 978 | 18 | 960 | 2% |
| sd_customer_master | 967 | 164 | 803 | 17% |
| plant_maintenance | 877 | 25 | 852 | 3% |
| production_planning | 870 | 54 | 816 | 6% |
| hcm | 834 | 37 | 797 | 4% |
| deliveries_billing | 813 | 0 | 813 | 0% |
| accounts_payable | 771 | 91 | 680 | 12% |
| project_system | 625 | 40 | 585 | 6% |
| fi_gl | 621 | 67 | 554 | 11% |
| ewms_transfer_orders | 533 | 22 | 511 | 4% |
| asset_accounting | 519 | 37 | 482 | 7% |
| accounts_receivable | 513 | 57 | 456 | 11% |
| business_partner | 376 | 160 | 216 | 43% |
| controlling | 334 | 31 | 303 | 9% |
| banking_tax | 270 | 12 | 258 | 4% |
| payroll_integration | 266 | 103 | 163 | 39% |
| s4_readiness | 229 | 26 | 203 | 11% |
| compensation | 229 | 97 | 132 | 42% |
| internal_orders | 193 | 0 | 193 | 0% |
| ewms_stock | 191 | 36 | 155 | 19% |
| transport_management | 172 | 13 | 159 | 8% |
| interface_health | 142 | 16 | 126 | 11% |
| benefits | 107 | 42 | 65 | 39% |
| recruiting_onboarding | 95 | 17 | 78 | 18% |
| performance_goals | 87 | 19 | 68 | 22% |
| succession_planning | 87 | 26 | 61 | 30% |
| learning_management | 85 | 23 | 62 | 27% |
| time_attendance | 85 | 22 | 63 | 26% |
| batch_management | 81 | 17 | 64 | 21% |
| wm_interface | 79 | 11 | 68 | 14% |
| fleet_management | 78 | 18 | 60 | 23% |
| grc_compliance | 75 | 19 | 56 | 25% |
| mdg_master_data | 70 | 13 | 57 | 19% |
| concur_expense | 48 | 23 | 25 | 48% |
| ariba_contracts | 42 | 8 | 34 | 19% |
| ariba_procurement | 42 | 3 | 39 | 7% |
| concur_users | 42 | 7 | 35 | 17% |
| ariba_supplier | 41 | 6 | 35 | 15% |
| s4hc_master_data | 41 | 9 | 32 | 22% |
| cross_system_integration | 40 | 11 | 29 | 28% |
| concur_travel | 16 | 0 | 16 | 0% |
| ariba_spend | 15 | 0 | 15 | 0% |
| ztables_common | 1 | 1 | 0 | 100% |

**Gaps.** The licensed modules come first. SuccessFactors employee central and material master are above 40%. Customer master is at 17%, and hcm (the ECC HR object) is at 4%. Four modules have no hand-written rule test at all: deliveries_billing, internal_orders, concur_travel and ariba_spend.

**How to run.** `MERIDIAN_ENV=development python -m pytest -q -rs` from the repository root. With `MERIDIAN_TEST_DB_URL` and `REDIS_URL` set to a throwaway Postgres and Redis, the `_pg` files run too. CI splits the run with `PYTEST_SHARD=i/n`.

**Pass criterion.** 0 failed, 0 errors. Skips only of the classes in section 13. The hand-tested share for each licensed module rises each release and never falls.

## 4. Layer 2: contract

**Scope.** The API surface as the frontend sees it.

**What exists today.** `tests/test_openapi_snapshot.py` compares the generated OpenAPI document with the committed snapshot, so any route or schema change must update the snapshot in the same pull request. `frontend/lib/api/v2/fixtures/contract.test.ts` validates all 88 fixture files against the schema, so the fixture-mode screens and the real API cannot drift apart.

**Gaps.** No test proves that each typed wrapper in `frontend/lib/api/` calls a path that exists in the snapshot. A renamed route would pass both tests until a user hits it.

**How to run.** `python -m pytest tests/test_openapi_snapshot.py` and, in `frontend/`, `npx vitest run lib/api/v2/fixtures/contract.test.ts`.

**Pass criterion.** Snapshot equal. Every fixture valid. Every wrapper path present in the snapshot, once that test exists.

## 5. Layer 3: security

**Scope and what exists today.**

| Area | Tests | CI job |
|---|---|---|
| Row-level security | `test_rls_integration.py`, `test_rls_conformance.py`, `test_workflow_rls_pg.py` and the `_pg` files that switch tenants | `rls-tests.yml`, `unit-tests.yml` |
| Object access by assignment | `test_object_access_pg.py`: SuccessFactors and ECC hcm are visible only to assigned stewards and analysts and to admins; managers and auditors read every other object; every write needs an assignment | `unit-tests.yml` |
| Authentication | `test_auth_lockout_pg.py`, `test_auth_refresh_pg.py`, `test_auth_audit_pg.py`, `test_auth_cookie_secure.py`, `test_auth_mode_fail_closed.py`, `tests/route_auth.py` | `unit-tests.yml` |
| Upload hardening | `test_security.py`, `test_upload_checks.py`, `test_upload_parse.py`, `test_upload_roundtrip_route.py`: magic bytes, formula injection that skips SAP-mapped columns, path handling | `unit-tests.yml` |
| Rate limits | `test_rate_limiter.py` | `unit-tests.yml` |
| Dependencies | pip-audit and npm audit | `security-scan.yml` (Mondays 04:00), `dependency-audit.yml` (Tuesdays 03:17, adds an SBOM diff over `requirements.lock`) |
| Images | Trivy over the four production images | `image-scan.yml` (pull requests, pushes, Mondays 05:00) |

**Gaps.** No browser test signs in as a manager or an auditor and proves that the SuccessFactors and hcm objects are absent from the map and return 403 on a direct URL. The rate-limit test uses a stub; no test drives the limit through Redis on the full stack.

**How to run.** The `_pg` files need `MERIDIAN_TEST_DB_URL` and `REDIS_URL`. The scanners run in their workflows or by `workflow_dispatch`.

**Pass criterion.** 0 failed. 0 high or critical findings from the scanners unless a waiver with an expiry date is committed with the finding.

## 6. Layer 4: integration

**Scope.** The real stack: Postgres, Redis, the API, a worker and the built frontend, driven through the browser.

**What exists today.** `fullstack-e2e.yml` boots the stack, runs `scripts/ci_fullstack_seed.py` and runs `frontend/e2e/acceptance.spec.ts` with `--grep " (3|4|5)\. "`. The seed loads business partner and material master only.

**Gaps.** The seed has no customer master and no SuccessFactors object, the other two licensed objects. The acceptance run selects three steps of 21. `tests/test_full_pipeline.py` (upload, checks, findings, DQS against a live API) exists but no job sets `MERIDIAN_INTEGRATION=1`, so it never runs.

**Extension.** Add customer master (`sd_customer_master`) and SuccessFactors employee central rows to `ci_fullstack_seed.py`. Run the full acceptance spec for each of the three licensed objects: pull, check, clean in Excel, upload, new DQS, export. Wire `test_full_pipeline.py` into the same job, or delete it.

**How to run.** Through `fullstack-e2e.yml`, or locally with the compose stack up and `npx playwright test e2e/acceptance.spec.ts`.

**Pass criterion.** Every acceptance step passes for each licensed object.

## 7. Layer 5: user interface

**Scope.** Every route under `frontend/app/(v2)` and `frontend/app/(auth)`, and every journey.

**What exists today.** 34 Playwright specs. vitest: 283 files and 1,779 tests passed on 4 December 2026. `node scripts/i18n-extract.mjs`: 7,010 keys used, 0 untranslated, 0 missing, 0 gaps. `npm run lint:tokens` passes. `npm run check:contrast`: 550 pairs pass. `tsc` passes.

**Specs and whether CI runs them.**

| Spec | Tests | In CI | axe | Screenshot compare | Phone width |
|---|---|---|---|---|---|
| `e2e/acceptance.spec.ts` | 21 | yes (steps 3 to 5) | | | |
| `e2e/admin-access.spec.ts` | 4 | no | | | |
| `e2e/admin-ops.spec.ts` | 2 | no | | | |
| `e2e/fix-flow.spec.ts` | 5 | no | yes | | |
| `e2e/guided-tours-v2.spec.ts` | 2 | yes | | | |
| `e2e/home.spec.ts` | 2 | no | | | |
| `e2e/insights.spec.ts` | 5 | no | | | |
| `e2e/journeys-mdm.spec.ts` | 19 | no | | | |
| `e2e/journeys-objects.spec.ts` | 14 | no | | | |
| `e2e/journeys-people.spec.ts` | 25 | no | | | |
| `e2e/journeys-work.spec.ts` | 13 | no | | | |
| `e2e/journeys/budgets.spec.ts` | 2 | yes | | | |
| `e2e/load-journeys.spec.ts` | 12 | no | | | |
| `e2e/load-move.spec.ts` | 3 | no | | | |
| `e2e/load.spec.ts` | 4 | no | | | |
| `e2e/locale-walk.spec.ts` | 4 | no | | | |
| `e2e/mdm-catalogue.spec.ts` | 3 | no | | | |
| `e2e/mdm.spec.ts` | 3 | no | | | |
| `e2e/object-detail.spec.ts` | 3 | no | | | |
| `e2e/object-tabs.spec.ts` | 3 | no | | | |
| `e2e/people.spec.ts` | 4 | no | | | |
| `e2e/redirects.spec.ts` | 8 | yes | yes | | |
| `e2e/rules.spec.ts` | 2 | no | | | |
| `e2e/runs.spec.ts` | 5 | no | | | |
| `e2e/shell.spec.ts` | 12 | no | | | yes |
| `e2e/sign-in-states.spec.ts` | 7 | yes | | | |
| `e2e/sweep-crawl.spec.ts` | 4 | no | | | |
| `e2e/sweep-flows.spec.ts` | 9 | no | | | |
| `e2e/systems.spec.ts` | 5 | no | | | |
| `e2e/ui-kit.spec.ts` | 3 | no | | | |
| `e2e/ui-object.spec.ts` | 3 | no | | | |
| `e2e/v2-a11y.spec.ts` | 9 | yes | yes | | yes |
| `e2e/v2-journeys.spec.ts` | 2 | yes | | | |
| `e2e/work.spec.ts` | 4 | no | | | |

7 specs run in CI. 27 specs, with 175 tests, run nowhere.

**Routes with no spec.** 97 routes. The routes below have no spec that visits them by name. `object-tabs.spec.ts` walks the object tabs in a loop, but it is not in CI and it does not assert the behaviour of each tab.

| Route | Status |
|---|---|
| `/o/[system]/[module]/analysis` | missing |
| `/o/[system]/[module]/clean` | missing |
| `/o/[system]/[module]/fixes` | missing |
| `/o/[system]/[module]/glossary` | missing |
| `/o/[system]/[module]/golden` | missing |
| `/o/[system]/[module]/lineage` | missing |
| `/o/[system]/[module]/processes` | missing |
| `/o/[system]/[module]/processes/design` | missing |
| `/o/[system]/[module]/profile` | missing |
| `/o/[system]/[module]/records` | missing |
| `/o/[system]/[module]/runs` | missing |
| `/o/[system]/[module]/source-config` | missing |
| `/login` | missing |
| `/reset-password` | missing |
| `/sign-in/[[...sign-in]]` | covered in part by `sign-in-states.spec.ts` |
| `/sign-up/[[...sign-up]]` | missing |

The other 81 routes are visited by at least one spec. The full route-to-spec map is in section 11.

**Visual regression.** No spec calls `toHaveScreenshot`. The 606 PNG files under `frontend/e2e` are not compared by anything and no workflow refreshes them. Visual regression does not exist today.

**Accessibility, locale and width.** axe runs in three specs (`fix-flow`, `redirects`, `v2-a11y`), and only `v2-a11y` runs in CI with axe. `locale-walk.spec.ts` walks German and Japanese but is not in CI. Phone width is set in two specs.

**How to run.** In `frontend/`: `npx playwright test` (fixture mode, `?fixture=1`), `npx vitest run`, `node scripts/i18n-extract.mjs`, `npm run lint:tokens`, `npm run check:contrast`, `npx tsc --noEmit`.

**Pass criterion.** Every spec in CI and passing. Every route visited by a spec that asserts its main behaviour. axe 0 violations on every route at desktop and at 390 px width. Screenshot comparison on the key screens with a maximum pixel difference set per screen. i18n 0 gaps, token lint clean, contrast clean.

## 8. Layer 6: performance

**Scope.** Check-engine throughput, extraction throughput and worker memory.

**What exists today.** `perf-400k.yml` runs `pytest -m perf tests/checks/test_perf_400k.py` weekly on Sundays at 04:00 UTC, on pull requests that touch the engine and on demand, with a 20 minute limit. `tests/test_perf_mm823.py` covers material master. The worker container is capped by `mem_limit: ${MERIDIAN_WORKER_MEM_LIMIT:-8g}` in `docker-compose.yml`. `test_worker_memory.py`, `test_store_memory_guard.py` and `test_extract_store_memory.py` prove that the store guard trips before the cap.

**Gaps.** No test extracts a full-history SuccessFactors tenant at production row counts under the 8 GiB cap. That load reached the cap in production. No test measures extraction rows per second, so a slowdown in the connectors would not be seen.

**How to run.** `python -m pytest -m perf -s tests/checks/test_perf_400k.py`. For the memory test, run the worker container with `--memory 8g` and a synthetic SuccessFactors source of the production size.

**Pass criterion.** 400,000 rows checked within the budget asserted in the test. Peak worker memory below 7 GiB on the full-history SuccessFactors fixture. Extraction rate no more than 10% below the last release.

## 9. Layer 7: operations

| Area | What exists | CI | Gap |
|---|---|---|---|
| Update | `scripts/update.sh`, tested by `tests/test_update_script.sh` and `test_update_guard.py`, `test_forced_update.py`, `test_system_update.py` | `unit-tests.yml` | none after the fix in section 14 |
| Schema rollback | `scripts/check_rollback_schema.sh` runs the previous release's code on the head schema | `rollback-schema.yml` | none |
| Backup and restore | `scripts/backup-restore-drill.sh`, `test_backup_script.py`, `test_backup_rotation_restore.py` | unit tests only | the drill script runs in no workflow, so a real restore is never proven |
| Deploy smoke | builds the images, boots the stack, `/health` returns 200 | `deploy-smoke.yml` | checks only `/health`; does not sign in or load a page |
| Module verification | `scripts/verify_module_prod.py`, `test_verify_module_prod.py` | unit tests | the script is run by hand after a release; no job runs it on the smoke stack |

**How to run.** `bash tests/test_update_script.sh`, `bash scripts/backup-restore-drill.sh` against a compose stack, and the workflows by `workflow_dispatch`.

**Pass criterion.** On each release: update from the previous tag succeeds, the previous tag runs on the new schema, a backup taken before the update restores to a stack that passes deploy smoke, and `verify_module_prod.py` passes for the three licensed objects.

## 10. Layer 8: data accuracy

**Scope.** The numbers the platform reports.

**What exists today.**

- DQS formula and caps: `tests/test_scoring_formula_caps.py`, new with this plan. It pins the weights (completeness 0.25, accuracy 0.25, consistency 0.20, timeliness 0.10, uniqueness 0.10, validity 0.10), a hand-calculated composite, both caps at their boundaries (one critical breach caps at 85, two or more at 70, a cap never raises a score), the exclusion of unmeasured dimensions, and the rescore of a legacy summary. `test_scoring.py`, `test_scoring_passrate.py` and `test_scoring_dimension_aliases.py` cover the rest of the scoring service.
- Record-level pass rates: `test_scoring_passrate.py` and the rule proofs.
- Export formats: 21 export test files, among them `test_cleaning_export_xlsx.py`, `test_export_centre.py` and `test_clean_cycle_monitor_export.py`.

**Gaps.** No test compares a full run's DQS with a hand-computed DQS for the same small data set end to end, from upload to the number on the screen. No test checks each standard target load format (the SuccessFactors import workbook, the S/4 migration cockpit template) column by column against the published template.

**Pass criterion.** Formula, caps and pass rates pinned. One golden data set per licensed object whose DQS is known by hand and asserted from upload to API response. Each target load export equal to its template's columns and order.

## 11. Traceability

| Feature or journey | Test files | CI job |
|---|---|---|
| Check engine and rules | `tests/checks/test_rule_proofs.py`, `tests/checks/*`, `test_*_rules*.py` | `unit-tests.yml` |
| DQS and caps | `test_scoring_formula_caps.py`, `test_scoring*.py`, `test_dqs_*.py` | `unit-tests.yml` |
| Tenant isolation | `test_rls_integration.py`, `test_rls_conformance.py`, `*_pg.py` | `rls-tests.yml`, `unit-tests.yml` |
| Object access by assignment | `test_object_access_pg.py` | `unit-tests.yml` |
| Sign-in and sessions | `test_auth_*`, `e2e/sign-in-states.spec.ts` | `unit-tests.yml`, `aurora-e2e.yml` |
| Upload and clean cycle | `test_upload_*`, `test_security.py`, `e2e/acceptance.spec.ts` | `unit-tests.yml`, `fullstack-e2e.yml` |
| Exports | `test_*export*.py` | `unit-tests.yml` |
| API contract | `test_openapi_snapshot.py`, `contract.test.ts` | `unit-tests.yml`, `aurora-e2e.yml` |
| Home and object map | `e2e/home.spec.ts`, `e2e/shell.spec.ts`, `e2e/v2-journeys.spec.ts` | `aurora-e2e.yml` (v2-journeys only) |
| Object detail and tabs | `e2e/object-detail.spec.ts`, `e2e/object-tabs.spec.ts`, `e2e/journeys-objects.spec.ts` | none |
| Runs and run compare | `e2e/runs.spec.ts`, `e2e/sweep-crawl.spec.ts` | none |
| Work, triage, exceptions | `e2e/fix-flow.spec.ts`, `e2e/work.spec.ts`, `e2e/journeys-work.spec.ts` | none |
| MDM (golden, match, survivorship, glossary, lineage) | `e2e/mdm.spec.ts`, `e2e/mdm-catalogue.spec.ts`, `e2e/journeys-mdm.spec.ts` | none |
| Load (plan, waves, move, go-live, S/4) | `e2e/load*.spec.ts` | none |
| Insights and monitor | `e2e/insights.spec.ts` | none |
| People, stewardship, assignments | `e2e/people.spec.ts`, `e2e/journeys-people.spec.ts` | none |
| Rules, dry run, promotion | `e2e/rules.spec.ts` | none |
| Systems | `e2e/systems.spec.ts` | none |
| Admin | `e2e/admin-access.spec.ts`, `e2e/admin-ops.spec.ts` | none |
| Redirects of old URLs | `e2e/redirects.spec.ts` | `aurora-e2e.yml` |
| Accessibility | `e2e/v2-a11y.spec.ts` | `aurora-e2e.yml` |
| Localisation | `scripts/i18n-extract.mjs`, `e2e/locale-walk.spec.ts` | `aurora-e2e.yml` (extract only) |
| Help recordings | `e2e/guided-tours-v2.spec.ts` | `record-help-videos.yml` |
| Performance | `tests/checks/test_perf_400k.py`, memory tests | `perf-400k.yml`, `unit-tests.yml` |
| Update and rollback | `tests/test_update_script.sh`, `scripts/check_rollback_schema.sh` | `unit-tests.yml`, `rollback-schema.yml` |
| Backup and restore | `test_backup_*.py`, `scripts/backup-restore-drill.sh` | `unit-tests.yml` (drill: none) |
| Deployment | `/health` smoke | `deploy-smoke.yml` |
| Dependencies and images | pip-audit, npm audit, Trivy | `security-scan.yml`, `dependency-audit.yml`, `image-scan.yml` |

## 12. Defect severity

| Severity | Meaning | Examples | Release |
|---|---|---|---|
| S1 critical | Wrong data, data loss, a security breach or the platform down | a DQS that is wrong, a tenant that reads another tenant's rows, an HR object visible to an unassigned manager, a failed restore | blocks |
| S2 major | A feature does not work and there is no workaround | an export with wrong columns, a journey that cannot finish, a failing update | blocks |
| S3 minor | A feature works with a workaround, or works wrongly in an edge case | a filter that drops a row on one locale, a slow screen within the budget | blocks under this plan |
| S4 cosmetic | Text, layout or styling | a truncated label, a missing translation | blocks under this plan |

The exit criterion is 0 open defects of any severity, so every severity blocks. Severity sets the order of the fixes, not whether they are needed.

## 13. Entry criteria, execution order and skip classes

**Entry criteria.** The release commit builds. Migrations reach head on an empty database. The throwaway Postgres and Redis are up for the `_pg` files. No production system is used by any test.

**Execution order.** Each step must pass before the next starts.

1. Static: requirements lock test, rule reconciler, DDIC check, `tsc`, token lint, i18n extract, contrast.
2. Unit and rule correctness, with the `_pg` files.
3. Contract.
4. Security: RLS, object access, auth, upload, rate limits, then the three scanners.
5. UI in fixture mode: vitest, every Playwright spec, axe at two widths, screenshot compare.
6. Integration on the full stack for the three licensed objects.
7. Performance.
8. Operations: update from the previous tag, rollback schema, backup and restore drill, deploy smoke, module verification.
9. Data accuracy golden sets.
10. Repeat steps 2 to 9 twice more for the flakiness check.

**Skip classes.** A skip is explained only if its message names one of these:

- `needs the test Postgres` (`MERIDIAN_TEST_DB_URL not set` and its variants): runs in `unit-tests.yml` and `rls-tests.yml`.
- `environment: <reason>; runs in CI`: a local sandbox limit, such as a blocked port bind or a blocked gpg-agent socket. Runs in CI.
- `perf`: deselected by default, runs in `perf-400k.yml`.
- `Integration test, set MERIDIAN_INTEGRATION=1`: today this runs nowhere, which breaks the exit criterion. See gap 3 below.

## 14. Top 20 missing tests by risk

1. 27 Playwright specs (175 tests) run in no CI job. Add them to `aurora-e2e.yml` shards.
2. The full-stack seed has no customer master or SuccessFactors object, so two of three licensed objects are never tested end to end.
3. `test_full_pipeline.py` runs nowhere. Wire it into `fullstack-e2e.yml` or delete it.
4. No browser test proves SuccessFactors and hcm are hidden from unassigned managers and auditors, including on a direct URL.
5. The backup and restore drill runs in no workflow. Add a job that backs up, wipes, restores and runs deploy smoke.
6. Visual regression is absent: no `toHaveScreenshot`, 606 orphan PNG files.
7. The analysis and clean tabs, the core of the clean cycle, have no behaviour spec.
8. The records, runs, fixes and source-config tabs have no spec.
9. No golden data set proves the DQS from upload to API response.
10. No full-history SuccessFactors extraction test under the 8 GiB worker cap.
11. Customer master rules are 17% hand-tested; hcm 4%.
12. Target load exports are not compared column by column with the published templates.
13. `/login`, `/reset-password` and `/sign-up` have no spec.
14. axe runs in CI on one spec only, and only at desktop width for most routes.
15. Phone width is covered in two specs.
16. Deploy smoke checks `/health` only; it does not sign in or render a page.
17. `verify_module_prod.py` is not run against the smoke stack.
18. No test that each typed wrapper in `frontend/lib/api/` calls a path present in the OpenAPI snapshot.
19. deliveries_billing, internal_orders, concur_travel and ariba_spend have no hand-written rule test; sd_sales_orders, quality_management and plant_maintenance are at 2% to 3%.
20. No extraction throughput measurement, so a connector slowdown would go unseen; the rate limiter is not tested through Redis on the full stack.

## Appendix A: baseline run, 4 December 2026

**Method.** Commit `bc1baf7d1`, Python 3.12, macOS. The suite ran in 8 parallel shards plus one shard for `tests/checks/test_rule_proofs.py`, with the default `-m "not perf"`. A second run took the 141 `_pg` files and `test_rls_integration.py` against a throwaway Postgres 16 and Redis 7.2 in local containers, the same images as CI.

**Run 1: without the test database.**

| Shard | Passed | Skipped | Failed | Deselected (`perf`) |
|---|---|---|---|---|
| 0 | 1644 | 105 | 0 | 0 |
| 1 | 845 | 160 | 0 | 1 |
| 2 | 4782 | 114 | 1 | 1 |
| 3 | 884 | 149 | 0 | 2 |
| 4 | 785 | 120 | 0 | 0 |
| 5 | 1909 | 89 | 0 | 0 |
| 6 | 1348 | 124 | 0 | 0 |
| 7 | 1718 | 79 | 0 | 0 |
| **Shards 0 to 7** | **13915** | **940** | **1** | **4** |
| Rule proofs (`tests/checks/test_rule_proofs.py`) | 20479 | 0 | 0 | 0 |
| **Run 1 total** | **34394** | **940** | **1** | **4** |

The one failure, `test_backup_script.py::test_encrypts_env_with_a_passphrase_file`, was environmental: gpg-agent could not open its socket in the sandbox. It is fixed below and now skips there with an explicit reason; it passes in CI.

**Skips in run 1, grouped by reason.**

| Count | Reason | Class |
|---|---|---|
| 687 | `MERIDIAN_TEST_DB_URL not set` | needs the test Postgres; covered by run 2 |
| 219 | `requires MERIDIAN_TEST_DB_URL` | needs the test Postgres; covered by run 2 |
| 12 | `MERIDIAN_TEST_DB_URL not set, or it points at the shared port` | needs the test Postgres; covered by run 2 |
| 9 | `needs MERIDIAN_TEST_DB_URL` | needs the test Postgres; covered by run 2 |
| 6 | `MERIDIAN_TEST_DB_URL not set, skipping RLS integration tests` | needs the test Postgres; covered by run 2 |
| 1 | `needs a migrated Postgres` | needs the test Postgres; covered by run 2 |
| 1 | `needs the test Postgres (MERIDIAN_TEST_DB_URL) and Redis (REDIS_URL)` | needs the test Postgres; covered by run 2 |
| 4 | `environment: local port binding not permitted (sandbox); runs in CI` | sandbox; the Aletheia stub server. All 51 Aletheia tests pass outside the sandbox |
| 1 | `Integration test, set MERIDIAN_INTEGRATION=1 to run` | runs nowhere; gap 3 |

**Run 2: the `_pg` files against the throwaway database.**

Before the fixes below: 776 cases, 770 passed, 3 failed, 3 skipped, 1 deselected.

- The 3 failures were one real defect, an order dependency on the shared login rate limiter (`429 rate_limited`, `auth_login`): `test_session_cookie_csrf_pg::test_me_heals_a_missing_csrf_cookie`, `test_session_revocation_pg::test_change_password_revokes_old_sessions_and_keeps_the_caller` and `test_session_revocation_pg::test_password_reset_revokes_sessions`.
- The 3 skips (`redis-server not installed` twice, `no local Redis on 6399` once) also skipped in CI, so those tests ran nowhere. That is a defect against the exit criterion.

After the fixes: the four login-heavy `_pg` files pass together (27 passed) and the two Redis files pass (7 passed, 0 skipped). The full rerun of all 145 files (every `_pg` file, including `tests/process_discovery/`, plus `test_rls_integration.py`) gives 785 passed, 0 failed, 0 skipped and 1 deselected (`perf`).

**Fixed in this change.**

- `scripts/update.sh`: `mktemp -d` took no template, and BSD `mktemp` ignores `TMPDIR`, so the staging directory landed outside the allowed temporary directory on macOS. It now passes `"${TMPDIR:-/tmp}/meridian-update.XXXXXX"`. `tests/test_update_script.sh` covers it.
- `tests/test_aletheia_engine.py`, `tests/test_aletheia_foresight.py`: the reported order dependency was not one. The tests fail only where binding a local port is not allowed. The stub server fixture now skips with an explicit environment reason in that case and runs everywhere else.
- `tests/test_backup_script.py`: the passphrase encryption test now probes a real gpg encryption first and skips with an explicit environment reason when gpg-agent cannot start, instead of failing.
- `tests/test_scoring_formula_caps.py`: new. Pins the DQS formula and the 85 and 70 caps at their boundaries.
- `tests/test_session_revocation_pg.py` (and `tests/test_session_cookie_csrf_pg.py`, which shares its client fixture): a real order dependency. The login limiter is Redis-backed and keyed by client IP, and every TestClient request comes from the same address, so these tests answered `429 rate_limited` (`auth_login`) whenever they ran after ten other logins in the same minute. The fixture now overrides the five auth limiters, as `tests/test_auth_lockout_pg.py` already did. The four login-heavy `_pg` files pass together.
- `tests/test_m2_work_counts_pg.py`, `tests/test_m2_run_predict_pg.py`: three Redis-backed tests skipped everywhere, including CI. One needed a `redis-server` binary that the CI runner does not have; the other looked for Redis on a fixed port 6399 while the CI service listens on `REDIS_URL`. Both now use `REDIS_URL` first and skip with an explicit environment reason only when no Redis is reachable. All three pass against the CI images.
