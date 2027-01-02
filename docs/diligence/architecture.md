# Architecture

What the product is made of, how data moves through it, and where the boundaries are. The counts were first
measured at commit `5cf7161c` (branch `m2-complete`, release v0.0.536, 2026-10-30) and re-measured on 2027-01-02
at commit `d33a7b0bb` (branch `feat/sap-load-complete`) with `python3 scripts/diligence_counts.py --openapi --rls
--collect`; the command that reproduces each is named next to it or in [README.md](README.md). Rules, modules,
check classes, routers, route modules, migrations, test files and versions quoted here are recomputed from the
tree by `tests/checks/test_claim_hygiene.py`, which also holds `CLAUDE.md`, `README.md` and `docs/ARCHITECTURE.md`
to the same numbers. Figures marked (2026-10-30) were not re-measured.

## 1. Components

Meridian is two separate systems. The **customer deployment** runs inside the customer's own environment
and holds all SAP data. The **control plane** (Meridian HQ) runs on Cloudflare and holds licences and
billing only.

```mermaid
flowchart LR
  subgraph Customer environment
    N[nginx<br/>meridian-nginx] --> F[Next.js standalone<br/>meridian-frontend]
    N --> A[FastAPI<br/>meridian-api, uvicorn x API_WORKERS]
    A --> P[(Postgres 16<br/>RLS on 285 tenant tables)]
    A --> R[(Redis 7<br/>broker, cache, rate limits)]
    A --> S[(Garage S3<br/>parquet extracts, reports)]
    W[Celery workers<br/>meridian-worker] --> P
    W --> R
    W --> S
    B[Celery beat<br/>47 schedule entries] --> R
    W --> SAP[(SAP systems<br/>RFC, OData, REST)]
    A -- loads that run in the request --> SAP
    A -. optional .-> O[Ollama<br/>Tier 2 LLM]
    U[updater sidecar] -. docker socket .-> A
  end
  A -- licence key + machine fingerprint only --> L[Licence worker<br/>Cloudflare D1]
  subgraph Cloudflare control plane
    L
    HQ[HQ portal<br/>tenants, modules, Stripe]
    HQ --> L
  end
```

| Component | Source | Image | Notes |
|---|---|---|---|
| API | `api/` (188 route modules, 176 `include_router` calls, 321 service modules) | `docker/Dockerfile.api.prod` | 1,258 operations on 1,100 paths in the OpenAPI schema (684 GET, 413 POST, 79 PUT, 56 DELETE, 26 PATCH) |
| Workers and beat | `workers/` (101 files) | `docker/Dockerfile.worker.prod` | Celery; beat has 47 beat schedule entries in `workers/scheduler.py` |
| Check engine | `checks/` (28 check classes in `checks/runner.py::REGISTRY`, 19,486 rules in YAML) | inside API and worker | deterministic, see section 4 |
| Agents | `agents/` (6-node LangGraph graph) | inside worker | see section 6 |
| SAP connectors and load destinations | `sap/` | inside API and worker | RFC, OData V2/V4, REST, file upload, see section 7 and `docs/load/architecture.md` |
| Schema | `db/schema.py`, `db/migrations/versions/` (228 files, head `263`, one linear chain) | inside API | Alembic runs at API start (`docker/entrypoint.api.sh`) |
| Frontend | `frontend/` (1,676 TS/TSX files, 206,433 lines) | `docker/Dockerfile.frontend.prod` | Next.js 16.4.6, React 19.2.3, standalone output |
| Edge | `docker/nginx/meridian.conf` | `docker/Dockerfile.nginx` | the only published ports (80, 443) |
| Object storage | Garage v2.4.1 | `docker/Dockerfile.garage` | AGPL-3.0, unmodified, own container (see [licences.md](licences.md)) |
| Updater | `updater/main.py` | `docker/Dockerfile.updater` | holds the Docker socket; pulls and restarts on request |
| Control plane | `cloudflare/` (portal, licence-worker, llm-proxy, install-worker) | Cloudflare Workers | never receives SAP data |

Size (`python3 scripts/diligence_counts.py`, 2027-01-02): Python 176,342 lines in `api/`, 20,883 in `workers/`,
11,999 in `checks/`, 23,339 in `sap/`, 25,387 in `db/` (mostly migrations), 2,278 in `agents/`; tests 162,844 lines.

## 2. Data flow

```mermaid
sequenceDiagram
  participant SAP as SAP system
  participant W as Worker (run_extraction)
  participant S as Object storage
  participant C as Worker (run_checks)
  participant DB as Postgres (RLS)
  participant AG as Worker (run_agents)
  participant LLM as LLM (optional)
  participant UI as Browser
  SAP->>W: tables / entity sets (RFC_READ_TABLE, OData, REST)
  W->>S: parquet per table, per run
  C->>S: read columns the rules need
  C->>DB: findings, failing records, scores, work_records (tenant_id on every row)
  AG->>DB: read aggregated findings only
  AG-->>LLM: finding summaries (check id, counts, pass rate, message)
  AG->>DB: narratives, remediation text, config impact
  UI->>DB: through the API, every query after SET LOCAL app.tenant_id
```

Upload is the second entry point: `POST /api/v1/upload` (`api/routes/upload.py`) validates magic bytes,
maps columns to SAP `TABLE.FIELD`, sanitises formula injection and writes the same parquet layout.
Meridian sends data towards SAP on several paths, all off until `MERIDIAN_LIVE_WRITEBACK_ENABLED` is set and
all behind an approval. Re-checked 2027-01-02; the first version of this section (30 October 2026) described
BAPI write-back as the only path, which is no longer true.

| Path | What it writes | Runs in | Code |
|---|---|---|---|
| BAPI write-back | approved field fixes for material master, business partner and customer: each record's call checked against the connected system's BAPI interface, simulated (`TESTRUN`, or a call followed by a rollback) and committed only when RETURN holds no E or A message | worker | `sap/bapi_writeback.py`, `api/routes/writeback.py`, `workers/tasks/run_batch_writeback.py` |
| BAPI create | new material and business partner records from approved change requests | worker | `sap/bapi_create.py`, `api/services/change_requests.py` |
| Migration Cockpit staging | the Cockpit's own template file from an approved workbook (default, no write by Meridian); SQL into the remote SAP HANA staging schema of S/4HANA on premise or S/4HANA Cloud Public Edition; legacy customer function module (`MERIDIAN_STAGING_LOAD_FUNCTION`, off by default, not certifiable) | API request | `api/services/migration/staging_load.py`, `api/services/migration/staging_hana.py`, `api/routes/staging_load.py` |
| SuccessFactors move | OData V2 upserts per person batch, module APIs, before-images for undo | worker | `api/services/migration/instance_move.py`, `workers/tasks/run_instance_move.py` |
| S/4HANA Cloud | released OData APIs, `$batch` | API request | `sap/s4_load.py`, `api/routes/s4_load.py` |
| Ariba, Concur | supplier data imports; User Provisioning Service v4 or the employee import file | API request | `sap/ariba_load.py`, `sap/concur_load.py`, `api/routes/cloud_load.py` |
| Fieldglass | upload connector files (CSV) | API request | `sap/fieldglass.py`, `api/routes/fieldglass_load.py` |
| S/4HANA Cloud and BTP business partner | OData PATCH of `A_BusinessPartner` fields | API request | `api/services/golden_writeback.py` |

File export needs no connection: `POST /api/v1/remediation/batches/{batch_id}/export`, `GET /api/v1/work/export`, and
the EWM upload files (`api/routes/ewm_load.py`). Vendor master (`LFA1`) fixes are export only. Which guards each
path applies (sandbox hold, production refusal, four-eyes bound to a hash, authentication preflight, re-check at
send time), the reconcile and undo of each, and the known limits are in
[../load/architecture.md](../load/architecture.md). The repository records no run of these paths against a live
SAP system (DR-2 in [roadmap-and-debt.md](roadmap-and-debt.md)).

## 3. Tenancy and row-level security

```
request ──> LocalAuthMiddleware (JWT, API key)  ──> TenantMiddleware ──> get_tenant(): the verified token's tenant_id claim
        ──> get_db(): SET LOCAL app.tenant_id = '<uuid>'  ──> every query
Postgres: ENABLE + FORCE ROW LEVEL SECURITY, policy tenant_isolation:
          USING (tenant_id = current_setting('app.tenant_id')::uuid)
Role:     the API and workers connect as meridian_app (no superuser, no BYPASSRLS);
          migrations run as the owner role meridian (DATABASE_URL_MIGRATE)
```

- Every table with a `tenant_id` column has RLS enabled: 285 of 285 on a database migrated to head `263`
  (2027-01-02), 284 of them also `FORCE`d; the exception, `audit_chain_head`, is written only by the audit
  hash-chain trigger running as the owner, and the app role holds SELECT on it only. Measured live with
  `python3 scripts/diligence_counts.py --rls`; the static guard is `tests/test_rls_conformance.py`, which
  fails the build when a model with `tenant_id` has no RLS-enabling migration. The table list is in
  [security.md](security.md), section 5.
- The session variable is set in `api/deps.py:get_db` (`SET LOCAL`, transaction-scoped) and in the workers'
  shared engine (`workers/db.py`).
- The non-superuser role is created by migration 040 and written into `.env` by `scripts/meridian-deploy.sh`
  (lines 574 to 576). `docs/ops/rls-hardening.md` is the runbook for deployments installed before 040.
- **Tenant resolution (fixed 30 October 2026, DR-4).** Until that day `api/deps.py:get_tenant` returned a
  hard-coded development tenant. Now `api/middleware/local_auth.py` verifies each token with the secret of the
  tenant its `tenant_id` claim names (cached per tenant) and makes the verified claim the request's tenant and
  RLS context; `get_tenant` refuses a signed-in request without one outside development; licensed modules
  come from the licence cache; the deployment's own tenant (sign-in, public pages, API keys) is
  `MERIDIAN_TENANT_ID` (`api/config.py`). `tests/test_tenant_isolation_api_pg.py` proves a token for one tenant
  cannot read another's rows.
- A deployment is single-customer by design (EULA section 2). The schema is multi-tenant, so serving several
  business units or a hosted model needs no schema change; the authentication side (DR-4,
  [roadmap-and-debt.md](roadmap-and-debt.md)) is in place, tenant provisioning is the remaining work.

## 4. The deterministic check engine

```
checks/rules/<system>/<module>.yaml          hand-written rules (17,960; 17,956 enabled)
checks/rules/<system>/<module>.generated.yaml DDIC-derived rules (1,526, shipped disabled)
        │  checks.runner.module_rules() merges them; tenant overrides from the rules table
        ▼
checks/frames.py   per-table frames, grain resolution over sap/dictionaries/joins.yaml
        ▼
checks/types/*_check.py   28 check classes in REGISTRY (BaseCheck -> CheckResult with pass_rate, counts)
        ▼
findings, failing records, record_issues, work_records   (workers/tasks/run_checks.py)
```

- 19,486 rules across 46 modules in 5 rule families (ECC and S/4HANA 14,941, SuccessFactors 2,888, warehouse
  1,402, Ariba 146, Concur 108) plus 1 cross-module Z-table rule. By check class: regex 6,077, cross-field 4,087,
  referential 2,974, domain value 2,825, null 1,546, exists 1,325, uniqueness 316, freshness 113, others 223.
  Severity: critical 469, high 4,047, medium 5,510, low 9,452, info 8. Command:
  `python3 scripts/diligence_counts.py` (2027-01-02).
- Generated rules come from the SAP Data Dictionary bundle by `scripts/generate_ddic_rules.py`; CI checks
  they are current (`--check`) and that every shipped rule reconciles with the field dictionary
  (`python -m checks.rule_reconciler --strict`), both in `.github/workflows/unit-tests.yml`.
- Null detection belongs to `null_check` only; regex and domain checks exclude nulls; `cross_field_check`
  uses `DataFrame.eval`.
- A 400,000-row extract runs inside a 60 second budget with exact counts: `tests/checks/test_perf_400k.py`
  (opt-in, `pytest -m perf`), run weekly by `.github/workflows/perf-400k.yml`.

## 5. Scoring

```
per rule      pass_rate = passing records / records in the rule's population (record level, not pass/fail)
per dimension severity-weighted mean of the rules in that dimension      (api/services/scoring.py)
composite     0.25 completeness + 0.25 accuracy + 0.20 consistency
            + 0.10 timeliness  + 0.10 uniqueness + 0.10 validity        (DEFAULT_WEIGHTS, per-tenant override)
cap           1 critical rule over tolerance -> at most 85; 2 or more -> at most 70   (_cap)
reported      raw_score (before cap) and composite_score (after), with the rule ids that capped it
```

A dimension with no measured rule is `None`, not 100 (`score_module`). The ruler in the UI draws the same
six segments, the raw tick and the capped number. Rules declaring a dimension outside the six (66
`lifecycle`, 2 `freshness`) do not enter the score (debt item D-08).

## 6. Agents and where the model is used

```
analyst -> config_matching -> config_impact -> remediation -> readiness -> report_agent -> END
            (agents/orchestrator.py, LangGraph StateGraph over agents/state.py:AgentState)
```

| Node | Model? | What it does without a model |
|---|---|---|
| analyst | optional | `agents/deterministic.py:run_deterministic_analyst` groups root causes |
| config_matching | optional | rule-based matching of findings to configuration |
| config_impact | never | 53 rules in `db/seeds/config_impact_rules.yaml` map check ids to blocked or degraded SAP features |
| remediation | optional | templated fix text |
| readiness | optional | deterministic readiness verdicts |
| report_agent | optional | `agents/narrator.py`, 30 hand-written templates |

The graph's input is `findings_summary`: check id, module, severity, dimension, affected and total counts,
pass rate and message. `tests/agents/test_state.py::test_findings_summary_no_raw_data` and
`tests/agents/test_prompts.py::test_no_prompt_contains_raw_data_references` hold that boundary. Every number
a user sees comes from the check engine and scoring; the model writes prose around numbers it is given.
With `LLM_PROVIDER=none` the product runs fully (`llm/provider.py:llm_is_noop`).

Outside the graph, 15 further modules call the model, all optional and all off when no provider is set:
column matching on upload, glossary enrichment, semantic value matching, survivorship tie-breaks, natural
language query, rule authoring, AI triage, impact scoring and narratives
(`grep -rln "safe_invoke\|get_llm(" api agents workers llm` lists 21 files: these 15, the 5 agent nodes and
`llm/provider.py`). Some of these send sample field values, not only
aggregates; [security.md](security.md) section 9 states exactly which, and the redaction applied.

Providers (`llm/provider.py`): Tier 1 cloud API (Anthropic, Azure OpenAI), Tier 1.5 Ollama Cloud, Tier 2
bundled Ollama inside the deployment, Tier 3 a customer endpoint, or none. Calls are logged to
`llm_audit_log`, have a 120 s request timeout and a circuit breaker.

## 7. Connector layer

| System type | Connector | Protocol | Auth |
|---|---|---|---|
| ECC, S/4HANA on-premise, EWM | `sap/rfc.py` (PyRFC over the customer-supplied SAP NW RFC SDK); S/4HANA on-premise also over OData (`sap/s4hana_onprem.py`) | RFC, OData | user and password; SNC optional |
| S/4HANA Cloud | `sap/s4hana_cloud.py` | OData V4 | OAuth 2.0 |
| SAP BTP | `sap/btp.py` | OData V2/V4 | OAuth 2.0 (XSUAA) |
| SuccessFactors | `sap/successfactors.py` | OData V2 | OAuth 2.0 SAML bearer, or Basic |
| Fieldglass | `sap/fieldglass.py` | REST upload connectors (CSV) | OAuth 2.0 client credentials and application key |
| Concur | `sap/concur.py` | REST v4 | OAuth 2.0 |
| Ariba | `sap/ariba.py` | REST | OAuth 2.0 and API key |

Dispatch is `api/services/connectivity_manager.py` on `sap_systems.system_type`
(`RFC_SYSTEM_TYPES = ("ecc", "s4hana_onprem", "ewm")`, `CLOUD_SYSTEM_TYPES = ("successfactors", "concur", "ariba",
"s4hana_cloud", "btp", "fieldglass")`: 9 SAP system types). Credentials are
AES-256-GCM encrypted per tenant (`api/services/credential_store.py`). `sap/extraction_registry.py` maps
modules to tables; `sap/spro_tables.py` and `sap/baseline_config.py` read configuration live or fall back to
a baseline. Extraction is read-only (writes are the separate, guarded paths of section 2); the RFC SDK is never in the repository or the published images
(`vendor/nwrfcsdk/README.md`).

**How on-premise tables are read, and why a Basis team may object.** Every on-premise table read calls one
function module, `RFC_READ_TABLE` (function group `SDTX`), from `sap/rfc.py` (`read_table` at line 273 and
the paged `read_table_full`). The reader is selectable (below), and an ODP path over RFC exists behind a setting
(`sap/odp.py`; fake-connector tested, not run on live SAP); there is no SLT or CDS-view path. To live within that function's limits the reader splits wide tables
into column groups that each fit its 512-byte work area and joins them back on the key, pages by ranges of
the leading key instead of `ROWSKIPS` (which makes SAP hold every skipped row and can repeat or miss rows),
and can open a small pool of extra sessions for large reads. The cost for the customer: `RFC_READ_TABLE` is
not released by SAP for customer use, needs `S_RFC` on `SDTX` and table-read authorisation
(`S_TABU_NAM` per table, or broad `S_TABU_DIS` groups), and many Basis teams refuse it in production. The
authorisations it needs are listed in `docs/sap-connector.md` section 2. Since 30 October 2026 the reader is
selectable: `/BODS/RFC_READ_TABLE2` (rows up to 30,000 bytes) or `BBP_RFC_READ_TABLE`, per connection
(`SAPConnectionParams.read_function`) or per deployment (`MERIDIAN_RFC_READ_FUNCTION`), or `auto`, which probes
`RFC_FUNCTION_SEARCH` (`sap/rfc.py`); the default stays `RFC_READ_TABLE` and the data read is the same. The
read-only PFCG role is `docs/sap/authorisation-role-template.md`. ODP over RFC is selectable per system (`extraction_path`, default `table_reader`) and untested on live SAP; there is still no SLT or CDS-view path;
see PC-1 in [roadmap-and-debt.md](roadmap-and-debt.md).

## 8. Control plane

```
HQ portal (cloudflare/portal, Next.js on Workers)  ── tenants, module toggles, rules, Stripe
Licence worker (cloudflare/licence-worker, D1)     ── POST /api/licence/validate
LLM proxy (cloudflare/llm-proxy)                   ── optional Tier 1 routing for customers without their own key
Install worker (cloudflare/install-worker)         ── serves the install script
```

The customer API sends the licence key and a SHA-256 machine fingerprint (hostname and MAC hash,
`api/middleware/licence.py:_get_machine_fingerprint`) every 6 hours; it never sends SAP data. Offline and
air-gapped installs use a signed token (`MERIDIAN_LICENCE_TOKEN`) or file instead. Every path verifies an
Ed25519 signature against the vendor public key compiled into the image (`api/middleware/licence_keys.py`) and
fails closed; the licence worker signs with `LICENCE_SIGNING_KEY_ED25519`. DR-3 is fixed: the transition window
`MERIDIAN_LICENCE_ALLOW_LEGACY_SIGNATURES` is off by default (`api/config.py`, re-checked 2027-01-02); turned on, it
accepts the old HMAC and RSA signatures (and, with no RSA key set, an unsigned online response), logging each. When the worker is unreachable, the last valid signed response is honoured for 14 days
(`offline_grace`, PC-14). Behaviour when the licence worker is unreachable is in
[operations.md](operations.md), section 8.

## 9. Frontend

Re-described 2027-01-02; the source of truth is `frontend/DESIGN.md`. The earlier map, canvas and inspector
layout (`frontend/design/v2`, `app/(v2)`) has been replaced.

- One interface at the root: 121 pages under `frontend/app/(app)` plus 7 sign-in, invite, password and licence
  pages under `app/(auth)`. A top bar with five sections (Home, Objects, Clean, Load, Monitor), a More menu and a
  command palette for every other place, an Aletheia dock at the foot of every screen, sheets for tasks. Old URLs
  redirect permanently (`frontend/docs/guide/redirects.md`, checked by a test).
- One component kit, `frontend/ui/kit`; screens are one folder per journey under `frontend/ui/screens`.
- Tokens: `frontend/ui/tokens.css` defines 207 `--mx-*` custom properties for light and dark. `npm run lint:tokens`
  rejects raw colours, gradients, blur, ad hoc shadows and motion literals outside the token files; its allow-list
  is empty.
- Localisation: every visible string goes through `lib/v2/i18n` (`t`, `tn`, `lc`) with English, German and
  Japanese catalogues; `node scripts/i18n-extract.mjs` must report 0 untranslated, 0 missing, 0 gaps, and CI runs
  it.
- Fixture mode: `?fixture=1` answers every read from `lib/api/v2/fixtures` (116 files), so tests, recordings and
  the demo run with no backend.
- Auth in the browser: the session JWT lives only in an httponly, SameSite=Lax cookie (no `localStorage`), with a
  double-submit CSRF cookie and header on writes; bearer headers remain for API keys and machine clients.
  `frontend/proxy.ts` keeps signed-out users off the app shell (see [security.md](security.md) section 3 and D-12).
- Help: 33 chapters in `frontend/docs/guide`, 32 recordings `guide2-*.mp4`, every route mapped to a chapter
  (`lib/v2/help.test.ts`).
