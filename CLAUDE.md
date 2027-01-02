# Meridian Platform — Claude Code Instructions

You are building **Meridian**, a customer-deployed SAP Data Quality and Master Data Management platform. Read this file fully at the start of every session before touching any code.

---

## What you are building

Meridian analyses SAP data quality across **46 modules** and **19,486 YAML validation rules** (17,956 hand-authored, 1,530 DDIC-derived) on data from **9 SAP system types** (ECC, S/4HANA on-premise, EWM, S/4HANA Cloud, SuccessFactors, Concur, Ariba, BTP, Fieldglass), and cleans and loads data into SAP destinations (see Migration and load below). Every count in this file is recomputed from the tree by `tests/checks/test_claim_hygiene.py`; a change that moves a count fails that test until this file says the new number. It ships as a customer-hosted Docker Compose stack — SAP data, findings, and reports never leave the customer's own environment.

The product includes:
- **Data Quality Engine** — deterministic checks with DAMA DMBOK scoring (6 dimensions, record-level pass rates)
- **MDM Platform** — golden records, match & merge, business glossary, stewardship workbench, cleaning engine, exception management
- **Config Intelligence Engine** — reverse-engineers live SAP configuration from transactional data (3 layers: Discovery, Process Detection, Alignment Validation)
- **Config Impact Model** — maps DQ findings to downstream feature-level impact (blocked/degraded SAP features, opportunity cost)
- **L1-L5 Business Process Writer** — generates field-level process readiness documents enriched with DQ status
- **Multi-system Connectivity** — cloud SAP connectors (SF OData V2, Concur REST, Ariba REST, S/4HC OData V4), unified extraction, SPRO config reader with baseline fallback
- **Migration and load** — mapping packs to canonical models, target rules from each destination's own catalogue, dry run, four-eyes approval, load, reconcile and undo for SuccessFactors, ECC and S/4HANA on-premise (Migration Cockpit staging tables, BAPI), S/4HANA Cloud (OData), Ariba, Concur, Fieldglass and EWM (file). Live writes are off by default (`MERIDIAN_LIVE_WRITEBACK_ENABLED`). Contract and code map: `docs/load/architecture.md`; source register: `docs/load/gaps.md`
- **Analytics & NLP** — predictive DQS forecasting, natural language query interface, data contracts
- **Cloudflare Control Plane (Meridian HQ)** — licencing, billing, admin (never touches SAP data)

---

## Architecture — know this before writing a line of code

```
┌─────────────────────────────────────────────────────────┐
│                   CLOUDFLARE (Your infra)                │
│                                                          │
│  ┌──────────────────────┐  ┌──────────────────────────┐  │
│  │   Meridian HQ        │  │   Licence Worker         │  │
│  │   (Admin Portal)     │  │   (API)                  │  │
│  │  • Tenant CRUD       │  │  POST /api/licence/      │  │
│  │  • Module toggles    │  │       validate           │  │
│  │  • Rules engine      │  │  Cloudflare D1 database  │  │
│  │  • Stripe billing    │  │                          │  │
│  └──────────────────────┘  └─────────┬────────────────┘  │
└──────────────────────────────────────┼───────────────────┘
                                       │ Licence validation only
┌──────────────────────────────────────┼───────────────────┐
│              CUSTOMER ENVIRONMENT     │                   │
│                                      ▼                   │
│  ┌──────────────────────────────────────────────────┐    │
│  │   Customer Meridian Deployment                    │    │
│  │  ┌─────────┐ ┌─────────┐ ┌────────┐ ┌────────┐  │    │
│  │  │ Next.js │ │ FastAPI │ │Postgres│ │ Celery │  │    │
│  │  │Frontend │ │ Backend │ │  + RLS │ │Workers │  │    │
│  │  └─────────┘ └─────────┘ └────────┘ └────────┘  │    │
│  │  ┌─────────┐ ┌─────────┐                         │    │
│  │  │ Ollama  │ │ Garage  │  (Ollama: Tier 2 only)   │    │
│  │  └─────────┘ └─────────┘                         │    │
│  │  All SAP data stays HERE — never leaves           │    │
│  └──────────────────────────────────────────────────┘    │
└──────────────────────────────────────────────────────────┘
```

---

## Project structure

```
meridian/
├── CLAUDE.md                        ← this file
├── docker-compose.yml / .dev.yml    ← production + dev overrides
├── docker/                          ← production Dockerfiles (IP-protected)
├── .github/workflows/               ← CI/CD (build, test, release, deploy)
│
├── api/                             ← FastAPI application
│   ├── main.py                      ← 175 registered routers + GzipMiddleware
│   ├── middleware/
│   │   ├── tenant.py                ← JWT → tenant_id → Postgres RLS
│   │   ├── licence.py               ← module entitlement enforcement
│   │   └── cache.py                 ← Redis response caching decorator
│   ├── routes/                      ← all API endpoints (187 route modules)
│   │   ├── connectivity.py          ← module-aware extraction, config sync, health
│   │   ├── spro_config.py           ← SPRO configuration reader
│   │   ├── config_impact.py         ← feature-level impact analysis
│   │   ├── business_process.py      ← L1-L5 process readiness
│   │   ├── events.py                ← SSE for real-time job status
│   │   ├── snapshots.py, ledger.py, decision_reviews.py, source_guard.py, replays.py  ← Phase 2 wave 1
│   │   ├── shadow_load.py, readiness_forecast.py, cutover.py, evidence.py  ← Phase 2 wave 4 (programme: predicted load errors, exit dates, cutover simulation, signed evidence packs)
│   │   ├── rule_gate.py, attributes.py, rule_packs.py  ← Phase 2 wave 5 (precision gate and intent check, attributes from text, rule layers and signed packs; record contracts extend contract_breaches.py). Specification: docs/phase2/W5-scale-aletheia-spec.md. Wave 6 close-out (report rebuild in report_library.py and services/report_render.py, CDPOS field detail in the source guard, agreed key mappings applied, more layer fields): docs/phase2/W6-closeout-spec.md
│   │   └── ...                      ← upload, findings, reports, analytics, etc.
│   └── services/
│       ├── connectivity_manager.py  ← unified connection, extraction, health check
│       ├── spro_reader.py           ← SPRO/FO config with live/baseline fallback
│       ├── process_writer.py        ← L1-L5 business process enrichment
│       ├── config_intelligence/     ← 3-layer Config Intelligence Engine
│       └── ...                      ← scoring, cleaning, NLP, export, etc.
│
├── agents/                          ← LangGraph agents
│   ├── orchestrator.py              ← 6-node graph: analyst → config_matching → config_impact → remediation → readiness → report
│   ├── config_impact.py             ← deterministic feature impact (53 rules)
│   └── state.py                     ← AgentState TypedDict
│
├── checks/                          ← deterministic check engine + YAML rules
│   ├── runner.py                    ← loads YAML rules, evaluates each at its record grain
│   ├── frames.py                    ← per-table frames + grain resolution over sap/dictionaries/joins.yaml
│   └── types/                       ← null, regex, domain, cross_field, freshness checks
│                                       (SF sets the dictionary does not map get generated tables and generic rules
│                                        per system from the tenant's $metadata, sap/sf_tables.py, table
│                                        sf_generated_tables; those rules are in no YAML and in none of the counts above)
│                                        (a SuccessFactors load destination gets target rules per system from its own $metadata
│                                         and live values, sap/sf_target_rules.py, table sf_target_rules, run on target-shaped
│                                         records before a load; also in no YAML and in no count above)
│                                       (an ABAP load destination, ECC, S/4HANA on-prem or EWM, gets target rules per system from its
│                                        own DDIC, the bundle overlaid with its live snapshot, sap/ddic_target_rules.py, same table
│                                        and routes; also in no YAML and in no count above)
│                                       (an S/4HANA Cloud destination gets target rules per system from the $metadata of its
│                                        released OData services, V2 and V4, one document per communication scenario stored
│                                        in s4_service_documents, sap/s4_catalogue.py and sap/s4_target_rules.py; same table,
│                                        routes and dry run; also in no YAML and in no count above)
│
├── sap/                             ← multi-system SAP connector layer
│   ├── base.py                      ← SAPConnector + CloudSAPConnector abstractions
│   ├── rfc.py                       ← ECC/S4 on-prem via PyRFC
│   ├── successfactors.py            ← SuccessFactors OData V2
│   ├── concur.py                    ← Concur REST v4
│   ├── ariba.py                     ← Ariba REST
│   ├── s4hana_cloud.py              ← S/4HANA Cloud OData V4
│   ├── btp.py                       ← SAP BTP OData (XSUAA OAuth, Business Partner)
│   ├── s4_load.py, ariba_load.py, concur_load.py, fieldglass.py  ← load destinations (dry run, load, reconcile)
│   ├── bapi_writeback.py, bapi_create.py  ← ABAP write-back and create through BAPIs (simulate, then commit)
│   ├── data_dictionary.py           ← hand-curated field metadata for 31 SAP tables (the full DDIC bundle lives in sap/dictionaries)
│   ├── baseline_config.py           ← baseline SPRO config (7 system types)
│   ├── extraction_registry.py       ← module-to-table mapping for all systems
│   ├── spro_tables.py               ← SPRO/FO registry (18 configuration areas, all connectors)
│   └── process_definitions.py       ← L1-L5 process hierarchy (PTP, OTC)
│
├── workers/                         ← Celery tasks (all have soft_time_limit + time_limit)
│   ├── db.py                        ← shared DB engine (single connection pool)
│   ├── tasks/
│   │   ├── run_checks.py            ← batch inserts, column pruning
│   │   ├── run_agents.py            ← asyncio.run(), 600s timeout
│   │   ├── run_extraction.py        ← module-aware multi-system extraction
│   │   ├── run_config_sync.py       ← SPRO/FO config sync
│   │   ├── run_health_check.py      ← connection health + check_all_systems
│   │   ├── snapshots.py, ledger.py, decision_guard.py, replay.py  ← Phase 2 wave 1 (sealed snapshots, decision ledger, source guard, replay)
│   │   └── ...                      ← cleaning, sync, PDF, notifications, etc.
│   └── scheduler.py                 ← 47 beat tasks inc. health check every 30min
│
├── db/                              ← SQLAlchemy schema + Alembic migrations (head 260)
│   ├── schema.py                    ← all models inc. ConfigImpactResult, ConfigSnapshot, SystemModuleMap
│   ├── migrations/versions/         ← 226 migration files, one linear chain (head 260; 221 is W3 integration, 222-225 are W4, 226-230 are W5, 231-232 are W6 close-out, 245-250 are the move policies, sources and undo, 251-257 are staging reconcile and the S/4HANA Cloud, Fieldglass, Ariba and Concur load destinations, 258 the SAP interface register, 259 the live-write gate, 260 the sealed JWT secret). Every new tenant table gets ENABLE and FORCE ROW LEVEL SECURITY in its own migration
│   └── seeds/config_impact_rules.yaml ← 53 feature impact rules
│
├── llm/provider.py                  ← swappable LLM with request_timeout=120
│
├── frontend/                        ← Next.js 16 dashboard (16.4.6)
│   ├── app/(app)/                   ← the one interface at the root: home /, /o, /work (Clean), /load, /monitor, /runs, /o/{system}/{module}, /rules, /mdm, /insights, /people, /admin, /status
│   ├── app/(auth)/                  ← sign-in, invite, password and licence pages on the same tokens
│   ├── ui/                          ← kit (ui/kit), screens (ui/screens), sheets registry, tokens.css
│   ├── lib/v2/                      ← hooks, i18n (en, de, ja), help index, keys, formatters
│   ├── lib/api/                     ← typed API client modules inc. connectivity.ts
│
├── cloudflare/                      ← Meridian HQ + licence worker
├── scripts/                         ← deploy, update, backup, package, export
├── helm/                            ← Kubernetes Helm chart
<<<<<<< HEAD
└── tests/                           ← 1,124 pytest files (Playwright specs live in frontend/e2e, 41 spec files); tests/conftest.py refuses every network connect except local Postgres, Redis and in-process servers
||||||| c2fd6a7ba
└── tests/                           ← 1,123 pytest files (Playwright specs live in frontend/e2e, 41 spec files); tests/conftest.py refuses every network connect except local Postgres, Redis and in-process servers
=======
└── tests/                           ← 1,125 pytest files (Playwright specs live in frontend/e2e, 41 spec files); tests/conftest.py refuses every network connect except local Postgres, Redis and in-process servers
>>>>>>> origin/feat/cert-auth-evidence
```

---

## Core principles

1. **Deterministic before probabilistic.** Every number comes from a Python check function, not an LLM. The LLM receives only aggregated findings.
2. **The LLM never sees raw SAP data.** Agents receive structured finding summaries only.
3. **Tenant isolation is non-negotiable.** Every query includes `tenant_id`. Postgres RLS is enabled on every tenant table and forced on all but `audit_chain_head` (written only by an owner-run trigger), and the app connects as a role without BYPASSRLS; it is the enforcement, not a backstop. Always `SET app.tenant_id` before sessions.
4. **Check logic lives in YAML + Python.** New rules go into YAML files and check classes — not prompts.
5. **AI is always the fallback, never the primary.** Deterministic rules run first.
6. **IP protection.** Production images compile `.pyc`, strip source. Next.js standalone. Multi-stage Docker builds.

---

## SAP connector layer

All SAP connectivity goes through `sap/`. Never import connector libraries directly.

```python
# On-premise (ECC, S/4HANA, eWMS) — RFC
from sap import get_connector
from sap.base import SAPConnectionParams
with get_connector() as conn:
    conn.connect(params)
    df = conn.read_table("BUT000", ["PARTNER", "BU_TYPE"])

# Cloud (SF, Concur, Ariba, S/4HC) — OData/REST
from sap.base import CloudConnectionParams
from sap.successfactors import SuccessFactorsConnector
conn = SuccessFactorsConnector()
conn.connect(CloudConnectionParams(base_url=..., company_id=..., auth_type="oauth2_saml", username=api_user_id, client_id=..., private_key=pem))
df = conn.read_entity_set("EmpEmployment", select=["userId", "startDate"])
```

| System | Connector | Protocol | Auth |
|--------|-----------|----------|------|
| ECC/S4 On-Prem | `sap/rfc.py` | RFC | User/Password |
| S/4HANA Cloud | `sap/s4hana_cloud.py` | OData V4 | OAuth 2.0 |
| SAP BTP | `sap/btp.py` | OData V2/V4 | OAuth 2.0 (XSUAA) |
| SuccessFactors | `sap/successfactors.py` | OData V2 | OAuth 2.0 SAML bearer (X.509 key, or SF /oauth/idp); Basic (being retired by SAP) |
| Concur | `sap/concur.py` | REST v4 | OAuth 2.0 |
| Ariba | `sap/ariba.py` | REST | OAuth 2.0 + API Key |
| Fieldglass (load target) | `sap/fieldglass.py` | REST connector upload/download (CSV) | OAuth 2.0 client credentials + application key |
| EWM | `sap/rfc.py` | RFC | User/Password |

Connector is chosen by `sap_systems.system_type` (ABAP systems always use RFC via the SAP NW RFC SDK).

---

## DQS scoring formula

```
DQS = (Completeness × 0.25) + (Accuracy × 0.25) + (Consistency × 0.20)
    + (Timeliness × 0.10) + (Uniqueness × 0.10) + (Validity × 0.10)
```

- Dimension scores use **record-level pass_rate averaging** (not binary pass/fail)
- One Critical failure caps DQS at 85; two+ caps at 70
- Weights configurable per tenant

---

## LangGraph agent flow

```
analyst → config_matching → config_impact → remediation → readiness → report_agent
```

The `config_impact` node is deterministic (no LLM) — maps check_ids to blocked/degraded features using 53 rules from `db/seeds/config_impact_rules.yaml`.

---

## Database schema — key tables

```sql
-- Core
tenants, analysis_versions, findings, reports, users

-- MDM
master_records, match_scores, glossary_terms, stewardship_queue

-- Config Intelligence
config_inventory, config_processes, config_process_steps,
config_alignment_findings, config_health_scores, config_drift_log

-- Connectivity (migrations 030-033)
sap_systems (extended: system_type, base_url, auth_type, health_status, ...)
system_credentials, sync_profiles (extended: modules[], sync_type, extraction_mode)
sync_runs, system_module_map, config_snapshots, record_hashes

-- Config Impact
config_impact_results (version_id, feature, status, blocking_findings, opportunity_cost)

-- RBAC + Audit
users, llm_audit_log, licence_cache, rules, field_mappings
```

RLS policy on every data table — always set `app.tenant_id` before queries.

---

## LLM tiers

| Tier | Provider | Config |
|------|---------|--------|
| Tier 1 | Cloud API | `LLM_PROVIDER=anthropic` or `azure_openai` |
| Tier 1.5 | Ollama Cloud | `LLM_PROVIDER=ollama_cloud` + `OLLAMA_API_KEY` |
| Tier 2 | Bundled Ollama | `LLM_PROVIDER=ollama` (request_timeout=120) |
| Tier 3 | BYOLLM | `LLM_PROVIDER=custom` + endpoint URL |

---

## Frontend design system

Source of truth: `frontend/DESIGN.md`. When this summary and DESIGN.md
disagree, follow DESIGN.md.

- **One interface**: Flowboard (2026-12-03, replaces "The line"): a six-column clean-cycle board home, object detail with stepper, gates and Continue action, same shell. One score ruler with the 70 and 85 gates
  drawn on it, a top bar with five sections (Home, Objects, Clean, Load,
  Monitor), a More menu and the command palette for every other place (Runs,
  Insights, Rules, MDM, Systems, People, Requests, Approvals, Reports, Admin),
  an Aletheia dock at the foot of every screen that opens the one chat, and
  sheets for tasks. Steppers show where a page sits in a sequence. Routes live
  in `frontend/app/(app)`; old URLs redirect permanently (table in
  `frontend/docs/guide/redirects.md`, checked by a test).
- **One component kit**: `frontend/ui/kit` (`@/ui/kit`, parts listed in its
  `README.md`); screens are one folder per journey under `frontend/ui/screens`. Up to five
  views of one thing are `Tabs`; more than five means the screen splits.
- **Tokens**: `frontend/ui/tokens.css` defines every `--mx-*` token, light and
  dark (light is the default). `npm run lint:tokens` rejects raw hex,
  gradients, blur, ad hoc shadows and motion literals outside the token files.
  `frontend/scripts/lint-tokens.allow.txt` is empty. Never add a line to it.
- **Type**: IBM Plex Sans for UI and numerals (tabular figures), IBM Plex Mono
  for SAP identifiers only, self-hosted from `frontend/app/_fonts` through
  `frontend/app/fonts.ts`. Sentence case. Words of the trade. Never a middle
  dot (U+00B7) anywhere under `frontend/`; a test fails on it.
- **Localisation**: every user-visible string goes through `lib/v2/i18n`
  (`t`, `tn`, `lc`) with English, German and Japanese entries in the typed
  catalogue; `node scripts/i18n-extract.mjs` must report 0 untranslated,
  0 missing, 0 gaps.
- **Fixture mode**: `?fixture=1` answers every read from `lib/api/v2/fixtures`;
  tests, recordings and the e2e specs run on it.
- **Help**: chapters in `frontend/docs/guide`, recordings in
  `frontend/docs/help-videos/guide2-*`, index built by `npm run help:index`;
  every route under `app/(app)` must map to a chapter (`lib/v2/help.test.ts`).

## SAP module coverage — 46 modules

Rule packs under `checks/rules/<family>/<module>.yaml` with their `<module>.generated.yaml` DDIC sidecars; rule counts include both (derived rules ship disabled). `checks/rules/ztables/common.yaml` holds 1 cross-module rule and is not a module.

| Family | Modules | Rules |
|--------|---------|-------|
| ECC and S/4HANA (21) | accounts_payable, accounts_receivable, asset_accounting, banking_tax, business_partner, controlling, deliveries_billing, fi_gl, hcm, interface_health, internal_orders, material_master, mm_purchasing, plant_maintenance, production_planning, project_system, quality_management, s4_readiness, s4hc_master_data, sd_customer_master, sd_sales_orders | 14,941 |
| SuccessFactors (9) | benefits, compensation, employee_central, learning_management, payroll_integration, performance_goals, recruiting_onboarding, succession_planning, time_attendance | 2,888 |
| Warehouse (9) | batch_management, cross_system_integration, ewms_stock, ewms_transfer_orders, fleet_management, grc_compliance, mdg_master_data, transport_management, wm_interface | 1,402 |
| Ariba (4) | ariba_contracts, ariba_procurement, ariba_spend, ariba_supplier | 146 |
| Concur (3) | concur_expense, concur_travel, concur_users | 108 |

---

## Coding standards

- Python 3.12. Type hints on every function. Pydantic models for API request/response bodies.
- FastAPI DI for db sessions, tenant context, auth.
- Celery tasks must be idempotent (ON CONFLICT). All tasks have `soft_time_limit` + `time_limit`.
- All workers use shared `workers.db.get_sync_engine()` (no per-file engine creation).
- Check classes inherit from `checks/base.py:BaseCheck`, return `CheckResult` with `pass_rate`.
- Regex/domain checks exclude nulls — null detection is sole responsibility of `null_check`.
- `cross_field_check` uses `df.eval()`, not `df.query()`.
- Frontend: Next.js 16 App Router, TypeScript strict, Tailwind v4, shadcn/ui. No `any` types.
- API calls through typed wrappers in `frontend/lib/api/`.

### Security standards
- No stack traces to callers. Uploads: magic byte validation, formula injection sanitisation (skips SAP-mapped columns). NLP filter sanitisation. Rate limiting via Redis.

---

## Development setup

```bash
git clone https://github.com/VantaX-Org/Meridian.git && cd Meridian
cp .env.example .env
# edit .env — set LLM_PROVIDER=ollama_cloud for dev
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d
docker compose exec api alembic upgrade head
```

---

## If you are uncertain

Stop. State the uncertainty. Ask before proceeding. Do not guess at schema names, module IDs, or SAP field names. Do not invent check logic. Do not pass raw data to the LLM. When in doubt: put it in a deterministic Python function, not a prompt.
