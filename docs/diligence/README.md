# Technical diligence package

The technical description of Meridian for an acquirer's engineering, security and legal reviewers.
The package was first measured at commit `5cf7161c` (branch `m2-complete`, release v0.0.536) on
2026-10-30. The structural figures (rules, modules, check classes, API shape, migrations, row-level
security, beat schedule, test files) were re-measured on 2027-01-02 at commit `d33a7b0bb` (branch
`feat/sap-load-complete`), and `tests/checks/test_claim_hygiene.py` now recomputes them from the tree on
every run and fails when a document here, `CLAUDE.md`, `README.md` or `docs/ARCHITECTURE.md` states another
value. Figures marked (2026-10-30) in the table below (coverage, audits, translations, end-to-end
test counts) were not re-run. Every number can be reproduced with a command named next to it or below.
Where a promise in older documents is not backed by code, these documents say so.

## Documents

| Document | Answers |
|---|---|
| [architecture.md](architecture.md) | What the components are, how data flows, how tenants are isolated, how the check engine and scoring work, where the model is and is not used, the SAP connectors, the control plane, and the frontend (map, canvas, inspector, tokens, i18n, fixture mode). |
| [security.md](security.md) | The threat model (STRIDE), authentication, authorisation and the route guard test, row-level security on every table (with the table list), secrets, encryption, input hardening, rate limiting, audit coverage, the error handler, dependency scanning, SBOMs, and every finding with its disposition. |
| [licences.md](licences.md) | Every third-party licence grouped by family, the decision on each copyleft or unusual one, the product's own licence, and whether the IP-protection build does what the documentation claims. |
| [quality.md](quality.md) | How many tests exist at each layer, what CI runs on every PR, measured coverage, type safety, lint gates, end-to-end and accessibility evidence, performance evidence. |
| [operations.md](operations.md) | Deployment, upgrade and migration, backup and restore, RPO and RTO, monitoring, retention, scaling, the licence worker's failure behaviour, the support model. |
| [data-governance.md](data-governance.md) | What data is stored and where, what leaves the deployment, retention and deletion, GDPR-relevant processing, policy packs, sandbox mode, the audit trail. |
| [roadmap-and-debt.md](roadmap-and-debt.md) | The technical debt register (35 items found by this review, the buyer's critique findings DR-1 to DR-5 and the PC items with a status each, and which items are fixed) and what the architecture allows next. |
| [competitive-position.md](competitive-position.md) | A capability comparison with the SAP-specialist vendors (SAP Information Steward, SAP MDG, Syniti, Precisely with Winshuttle, SNP) and the general platforms (Informatica, Collibra, Ataccama, Monte Carlo, Soda), each Meridian claim tied to a route or screen, and what the competitors do better. |
| [demo-script.md](demo-script.md) | A 30-minute buyer demo by role on fixture data (stated as such), a live demo from synthetic extracts, and a 10-minute technical deep dive with commands. |
| [provenance.md](provenance.md) | How the code was produced (AI-assisted development with Claude Code under one principal engineer), commits by author, what that means for IP, the history available, and the review process. |

Supporting material:

- `sbom/python.cdx.json`, `sbom/frontend.cdx.json`: CycloneDX SBOMs (checked for drift in CI).
- `generated/`: the raw outputs of the audit run (counts, scanner JSON, licence tables, coverage, the
  Playwright list, the source-strip reproduction). Do not edit by hand.
- Repository root: `LICENSE`, `SECURITY.md`, `THIRD_PARTY_NOTICES.md`.
- Older material these documents build on: `docs/ARCHITECTURE.md`, `docs/security/`,
  `docs/accessibility/`, `docs/ops/`, `docs/legal/` (templates awaiting counsel).

## Reproducing the figures

```bash
# fast (about 5 minutes): counts, pip-audit, npm audit, SBOMs, licence tables, notices
bash scripts/diligence_audit.sh

# full (about 30 minutes on 4 cores): adds pytest collection, live RLS, OpenAPI operations,
# pytest coverage on the fast unit set, Vitest coverage, the Playwright list
export MERIDIAN_TEST_DB_URL=postgresql://user@host/throwaway_db   # Postgres 16; tests migrate it
(cd frontend && npm ci)
bash scripts/diligence_audit.sh --full
```

| Figure | Value | Source |
|---|---|---|
| Rules | 19,486 (17,956 enabled, 1,530 DDIC-derived and shipped disabled), 46 modules, 28 check classes | `scripts/diligence_counts.py` |
| API | 1,258 operations on 1,100 paths; 186 route modules; 174 routers registered | `--openapi`, `api/main.py` |
| Migrations | 224 files, head `260`, one linear chain | `db/migrations/versions/` |
| Row-level security | 284 of 284 tenant tables enabled, 283 forced (`audit_chain_head` is written only by an owner-run trigger); 287 tables with RLS in total | `--rls` |
| Roles and permissions | 16 roles, 30 actions | `api/services/rbac.py` |
| Beat schedule | 47 entries | `workers/scheduler.py` |
| Python tests | 1,105 files, 38,982 collected (26 opt-in performance tests deselected by default), 230 Postgres files | `--collect` |
| Frontend unit tests | 578 Vitest files (2027-01-02); 1,264 tests and coverage (2026-10-30): 83.67% lines, 82.03% statements, 78.03% functions, 74.5% branches | `vitest --coverage` |
| End-to-end | 41 Playwright spec files (2027-01-02); 398 tests in the chromium project, 370 run in CI (2026-10-30) | `playwright test --list` |
| Translations (2026-10-30) | 4,074 keys used, 4,231 in the catalogue, 0 untranslated, 0 missing, 0 gaps | `node frontend/scripts/i18n-extract.mjs` |
| Python advisories (2026-10-30) | 0 in 134 locked packages | `pip-audit -r requirements.lock` |
| npm advisories, runtime (2026-10-30) | 0 frontend; 1 moderate in `cloudflare/portal` | `npm audit --omit=dev` |
| Licences (2026-10-30) | 0 strong copyleft inside our images; 4 weak-copyleft Python packages, 14 LGPL optional sharp binaries, 1 CC-BY data package; Garage (AGPL) as a separate container | `scripts/diligence_licences.py` |

## The things a reviewer should read first

A buyer's critique on 30 October 2026 found material omissions in the first version of this package. They
are now disclosed in the documents and logged in the register with a status:

- **The demo runs on fixture data** (DR-1, demo-script.md): no buyer has seen the engine compute numbers
  from SAP data.
- **Live write-back to on-premise SAP** (DR-2): live BAPI write-back for material master, customer and
  business partner with interface checks and a simulation before every commit is in the code behind
  `MERIDIAN_LIVE_WRITEBACK_ENABLED` (off by default), not yet run against a live SAP system; vendor (`LFA1`)
  fixes are export only.
- **The licence was not enforceable** (DR-3, security.md F-11): fixed with Ed25519 vendor signatures;
  enforcement switches on after the licence worker is deployed with `LICENCE_SIGNING_KEY_ED25519`, legacy
  signatures are an opt-in, `MERIDIAN_LICENCE_ALLOW_LEGACY_SIGNATURES`, off by default.
- **The tenant was hard-coded** (DR-4): fixed; the tenant comes from the verified token claim
  (architecture.md section 3, security.md section 4).
- **Most of the code was written with Claude Code under one principal engineer**, and the clone is shallow
  (DR-5, provenance.md).
- **On-premise extraction depended on `RFC_READ_TABLE`** (PC-1): the reader is now selectable
  (`/BODS/RFC_READ_TABLE2`, `BBP_RFC_READ_TABLE`, `auto`) with a read-only role template; ODP over RFC is in code behind a per-system setting (default off, fake-connector tested only, not run on live SAP); no CDS path.
- **xlsx stays on the SheetJS CDN** (PC-7, not fixed): the registry's 0.18.5 has two high advisories;
  vendoring the 0.20.3 tarball is open.

And from this review:

1. **The API image keeps its Python source** (security.md F-1, roadmap D-01): the strip step in
   `docker/Dockerfile.api.prod` is a silent no-op. Fixed: both images now compile and strip all source and
   fail the build if any remains.
2. **The HTTPS block in nginx is never enabled by the installer** (D-11): a default install serves HTTP
   unless the operator adds TLS. Fixed: `scripts/nginx-https.sh` enables it for SSL modes 2 and 3.
3. **Tenant isolation is enforced by Postgres**, not only by application code, and is tested both
   statically and against a live database (security.md section 5).
4. **Every number is deterministic**; the model writes prose around aggregates, and the product runs with
   no model at all. Two optional helpers do send redacted sample values to a configured model (security.md
   section 9).
5. **A licence worker outage no longer blocks connected installs within hours** (D-25, PC-14): the last
   valid signed response is honoured for 14 days (operations.md section 8).

## Method and limits

- Measured on Linux with Python 3.13 for the tooling and Postgres 16; CI and the images use Python 3.12.
  The dependency set measured is `requirements.lock`, which is what CI and the images install.
- Two Vitest tests failed in the full coverage run while the machine was shared with other builds and
  passed when run alone; both assert wall-clock budgets (D-28). Coverage figures come from that run.
- No Docker daemon was available, so the image findings were reproduced on the exact shell commands of
  the Dockerfiles with the same `find` version (findutils 4.9.0) rather than by building the images.
- Competitor cells in competitive-position.md come from desk research, not product trials.
