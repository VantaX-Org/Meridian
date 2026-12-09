# NXT Meridian against the SAP data quality and master data market

Written 9 December 2026. This is a product and competitive analysis, not a sales document. Rules for reading it:

- A claim about NXT Meridian carries a repository path as evidence. Paths were read in the repository at commit `f55664501`; the earlier audit `docs/competitor-capability-audit.md` carries line-level evidence for most rows and is reused here rather than re-derived.
- A claim about a competitor carries a source URL. Most of those sources are the vendor's own pages, so they describe what the vendor says, not what a customer measured. Where no source was found the cell says **unknown**.
- Anything that is the author's reading rather than a sourced fact is labelled **inference**.
- Competitor products change quickly. Several sources below are marketing pages and press releases; verify against a current quote before using any row in a bid.

## 1. What NXT Meridian is, from the code

NXT Meridian is a customer-deployed platform for SAP data quality, master data matching and cleansing, and migration readiness. Evidence: `CLAUDE.md` (architecture, principles), `docs/market-positioning.md`, `docs/diligence/competitive-position.md`.

- Runtime: FastAPI, Celery, Postgres with row-level security, Next.js, Redis, Ollama; shipped as Docker Compose and Helm (`docker-compose.yml`, `helm/meridian`). The only cloud component is a licence-validation control plane (`cloudflare/`), with a signed offline grace period (`docs/diligence/roadmap-and-debt.md`, D-25).
- Sources: SAP over RFC (ECC and S/4HANA on premise), OData (S/4HANA Cloud, SuccessFactors, Concur, Ariba, BTP), file upload, and a read-only PostgreSQL source capped at 100,000 rows (`sap/`, `docs/diligence/competitive-position.md`).
- Rules: `checks/rules` holds 87 YAML files. `CLAUDE.md` states 18,995 rules and `docs/market-positioning.md` states 19,011. A count of `id:` lines gave roughly 18,807. The three numbers disagree and this document does not pick one; call it "about 19,000" until a single counting script is published (backlog item 10).
- Scoring: six DAMA dimensions, deterministic (`checks/`, `CLAUDE.md`). The language model sees aggregates only (`docs/aletheia/capability-matrix.md`).
- Matching: scored match bands with auto-merge at 95 and above and auto-dismiss below 30, survivorship, merge explanations, calibration (`api/services/match_engine.py`, `ai_semantic_matcher.py`, `survivorship.py`, `merge_explain.py`, `match_calibration.py`, `workers/tasks/run_match.py`).
- Governance: stewardship queues, an approval workflow engine, role-based access, change requests, an entry-time data quality firewall (`api/services/workflow.py`, `api/services/rbac.py`, `api/routes/change_requests.py`, `api/routes/dq_firewall.py`).
- Output to SAP: export files (csv, lsmw, bapi, idoc, sf_csv, xlsx) from `api/routes/cleaning.py`; BAPI write-back (`sap/bapi_writeback.py`) and S/4HANA Cloud OData write-back (`sap/s4hana_cloud.py`), both off unless `MERIDIAN_LIVE_WRITEBACK_ENABLED` is set (`api/config.py`); a Migration Cockpit staging-table load that needs a customer-supplied function module because SAP ships none (`api/routes/staging_load.py`, `api/config.py`).
- AI: Aletheia sidecar on premise; default local model `llama3.2:3b` (`api/config.py`); deterministic fallbacks.

## 2. What NXT Meridian is not (stated by its own diligence documents)

- It measures migration readiness and does not execute a migration end to end (`docs/diligence/competitive-position.md`).
- It holds no security certification and is single-tenant in code (`docs/diligence/competitive-position.md`, `docs/PRODUCTION_READINESS.md`).
- It depends on one principal engineer (`docs/diligence/provenance.md`, cited from the same document).
- Its largest production analysis hit a 6 hour limit at 2.78 million issues; a local synthetic benchmark after rework is not a production run (`docs/analysis-throughput.md`, D-24).
- The vendor master (LFA1) has no BAPI write-back path (`api/services/golden_writeback.py`, per earlier audit).
- Open gaps in the prior audit: third-party enrichment, postal reference data, foreign-key inference (`docs/competitor-capability-audit.md`).
- The user interface ships in three languages: en, de, ja (`frontend/lib/v2/i18n`).

## 3. Competitor profiles

Each profile follows: scope for SAP, AI cleansing, matching, governance, pricing, deployment, weaknesses. "Unknown" means a search found no usable source.

### SAP Master Data Governance (MDG)

- SAP scope: native. Governs SAP master data inside the SAP landscape. Source: https://www.sap.com/products/data-cloud/master-data-governance/pricing.html
- AI cleansing, matching, governance workflow: unknown from the sources gathered here. **Inference**: MDG's native workflow and consolidation are its core and are stronger than any third party's inside SAP; this was not verified in this session.
- Pricing: the cloud edition is metered by object volume in blocks of 5,000 objects per year, contracts of 3 to 36 months, price on request; it can be bought through SAP Business Data Cloud. On premise or embedded has no published list price; a licensing consultancy says named-user and engine packages apply, which is the consultancy's reading and not an SAP document. Sources: https://www.sap.com/products/data-cloud/master-data-governance/pricing.html and https://saplicensingexperts.com/blog/sap-master-data-governance-licensing
- Deployment: on premise, private cloud or public cloud (SAP pages above).
- Weaknesses: **inference** only, no source. It governs data going in; it is not a profiling and rule library for a legacy estate. Do not present this as fact.

### SAP Information Steward and SAP Datasphere

- Information Steward: heading toward end of maintenance. The dates found were not consistent across sources and are not repeated here; confirm with SAP's maintenance schedule. Scope for SAP data quality: unknown from this session's sources.
- Datasphere: a cloud data layer, not a rule-based data quality product. **Inference**, no source gathered.
- Pricing, matching, AI cleansing: unknown.
- Relevance: customers leaving Information Steward are an opening for NXT Meridian; whether they accept it as a replacement is untested (see gap 6).

### Syniti Knowledge Platform (now owned by Capgemini)

- SAP scope: Migrate content packs cover 90+ SAP S/4HANA data objects, plus 60+ for life sciences, with ECC to S/4HANA mapping. Match is described as AI-powered matching for business partner consolidation. Replicate offers incremental replication from S/4HANA through SAP change data capture. The platform is also sold as an SAP solution extension, "SAP Advanced Data Migration and Management by Syniti". Sources: https://support.syniti.com/hc/en-us/articles/8215218001943-Knowledge-Platform-SKP-Accelerators-and-Utilities, https://www.syniti.com/news/syniti-match-and-syniti-replicate-now-available-on-sap-store/, https://skthelp.syniti.com/docs/change-data-capture-for-sap-s4hana
- AI cleansing: the Match description is the only AI claim found; detail unknown.
- Governance workflow: unknown.
- Pricing: quote-based (**inference** from no published price; not confirmed).
- Deployment: unknown from the sources gathered. A support notice dated 1 October 2026 says engineering is reviewing RFC connectivity problems after SAP kernel updates (https://support.syniti.com/hc/en-us), which is a customer-visible risk of any RFC-based tool, NXT Meridian included.
- Weaknesses: none sourced. Listing on the SAP Store and SAP resale is a strength to compete against.

### Informatica (CLAIRE, Cloud MDM)

- SAP scope: no SAP S/4HANA accelerator was found in the sources gathered; this does not prove none exists.
- AI: CLAIRE Agents were announced in May 2025; the Data Quality Agent was in public preview in the fall 2025 release and a roadmap lists general availability for spring 2026, which this session could not confirm. Agentic multidomain MDM was announced in May 2026; general availability not confirmed. Sources: https://www.techtarget.com/data-technologies/news/366633382/Informatica-launches-agents-adds-new-AI-development-tools and https://www.salesforce.com/news/press-releases/2026/05/20/informatica-delivers-trusted-data-foundation/
- Matching, governance: broad multidomain MDM across the enterprise (`docs/diligence/competitive-position.md` states this as a Meridian limit); detail unknown here.
- Pricing: prepaid consumption units; MDM metered separately (from earlier research in this session; the source page is not re-cited here, so treat as unverified).
- Deployment: cloud first; on-premise status unknown.
- Weaknesses: unknown. Informatica is now part of Salesforce per the press-release host above.

### Collibra

- SAP scope: unknown. Collibra is a governance and catalogue platform; **inference** that it relies on connectors and partners for SAP specifics.
- AI cleansing and matching: unknown. Quote-priced (earlier research, not re-sourced).
- Governance workflow: its main strength, per `docs/diligence/competitive-position.md`, which groups it with Informatica and Ataccama as covering the whole estate with catalogue, lineage and MDM.
- Deployment: unknown.

### Ataccama ONE

- SAP scope: unknown. Breadth across the estate, per `docs/diligence/competitive-position.md`.
- Pricing: quote-based. Deployment: SaaS or hybrid (earlier research, not re-sourced).
- Matching, AI cleansing, workflow: unknown from the sources gathered.

### Tamr

- Entity resolution and mastering using machine learning (**inference** from general knowledge; not sourced here). Deployment: cloud, or an on-premise Core edition (earlier research, not re-sourced). Quote-priced. SAP-specific content: unknown.

### Precisely and Winshuttle

- Precisely owns Winshuttle (earlier research, not re-sourced). Winshuttle automates SAP master data entry and mass change through forms and scripts; Precisely adds address verification and data enrichment. This is **inference**; no source was gathered in this session. Precisely's enrichment and postal reference data is the specific area where NXT Meridian has a documented gap.

### BackOffice Associates

- The company became Syniti, so it is covered above.

## 4. Capability matrix

Legend for NXT Meridian: Yes (code found), Partial, No, Opt-in (off by default). For competitors: Y means the vendor claims it in a cited source, U means unknown. A "U" is not a "no".

| Capability | NXT Meridian | SAP MDG | Syniti | Informatica | Collibra | Ataccama | Tamr | Precisely |
|---|---|---|---|---|---|---|---|---|
| SAP rule library, published scale | Yes, about 19,000 rules, proof harness (`docs/market-positioning.md`) | U | U | U | U | U | U | U |
| Migration content by SAP object | Partial: readiness and export formats (`api/services/migration/`) | U | Y, 90+ S/4HANA objects (Syniti support URL above) | U | U | U | U | U |
| Migration execution | Opt-in: BAPI, OData, staging load needing a customer function module | Y inside SAP (**inference**) | Y (SAP resells it, `docs/diligence/competitive-position.md`) | U | U | U | U | U |
| Profiling and scoring | Yes, six DAMA dimensions (`checks/profiling.py`) | U | U | U | U | U | U | U |
| Matching and merge | Yes, banded, explained (`api/services/match_engine.py`) | U | Y, AI matching (Syniti Match page) | Y (**inference**) | U | U | Y (**inference**) | U |
| AI assisted cleansing | Partial: aggregate-only model, small local default (`api/config.py`) | U | U | Y, agents in preview or GA (Informatica URLs) | U | U | U | U |
| Steward workflow and approvals | Yes (`api/services/workflow.py`) | Y (**inference**) | U | U | Y (**inference**) | U | U | U |
| Entry-time validation | Yes (`api/routes/dq_firewall.py`) | Y (**inference**) | U | U | U | U | U | U |
| Third-party enrichment and postal | No (`docs/competitor-capability-audit.md`) | U | U | U | U | U | U | Y (**inference**) |
| Whole-estate catalogue and lineage | No cross-system lineage (`docs/diligence/competitive-position.md`) | U | U | Y | Y | Y | U | U |
| Non-SAP sources | Minimal: files and PostgreSQL (`docs/diligence/competitive-position.md`) | No (**inference**) | Y, replicate (Syniti CDC URL) | Y | Y | Y | Y | Y |
| Air-gapped, on-premise install | Yes (`docs/air-gapped-deployment.md`) | Y (SAP pricing page) | U | U | U | SaaS or hybrid | Core edition | U |
| Security certifications | None (`docs/PRODUCTION_READINESS.md`) | U | U | U | U | U | U | U |
| Pricing model | Not found in repo; licence validated by control plane | Cloud: per 5,000 objects per year; on premise: quote | Quote (**inference**) | Consumption units (unverified) | Quote | Quote | Quote | U |

## 5. Real advantages of NXT Meridian

1. **Data stays on the customer's side.** Single stack on premise or air-gapped, language model on premise and fed aggregates only (`docs/air-gapped-deployment.md`, `docs/aletheia/capability-matrix.md`). For regulated or sovereignty-sensitive SAP estates this is a procurement gate, not a feature. Competitor comparison is partial: the cloud-first vendors above mostly sell SaaS, but Ataccama, Tamr and MDG state on-premise or hybrid options.
2. **Depth of SAP-specific checks that can be inspected.** About 19,000 YAML rules and a harness that proves each rule fails at least one record and passes at least one (`docs/market-positioning.md`). The same document says only CDQ and DQOps publish rule counts among the vendors it compared; no competitor above was found publishing one.
3. **Deterministic and explainable scoring.** The model never decides a score; it explains from aggregates (`CLAUDE.md`, `docs/aletheia/capability-matrix.md`). This is easier to audit than an agent that writes rules.
4. **One product spans measure, match, clean, steward and write back.** Competitors split these across products or modules (**inference**, from Syniti's separate Catalog, Match, Migrate and Replicate products in the Syniti URLs).
5. **Multi-system SAP coverage.** SuccessFactors, Concur, Ariba, S/4HANA Cloud and BTP through OData, as well as RFC for ECC and S/4HANA (`sap/`, `sap/s4hana_cloud.py`).

## 6. Real gaps, ranked by customer impact

1. **No enterprise assurance.** No SOC 2 or ISO 27001, no 24x7 vendor support, no SAP resale or partner listing, single principal engineer. This blocks large procurements regardless of features. (`docs/diligence/competitive-position.md`, `docs/PRODUCTION_READINESS.md`)
2. **Not a migration executor.** Readiness and export are strong; writes cover a few objects and several stay off by default; vendor master has no write path; the staging load needs a function module the customer must supply. Syniti sells content for 90+ objects and SAP resells it. (`api/services/golden_writeback.py`, `api/config.py`, Syniti URL)
3. **Scale evidence.** The largest production run hit its time limit; extraction hits SAP GUI and memory ceilings recorded in operations notes. Prospects with tens of millions of records will ask for a published benchmark that does not yet exist. (`docs/analysis-throughput.md`)
4. **No enrichment or address verification.** Precisely competes here; NXT Meridian has no reference data. (`docs/competitor-capability-audit.md`)
5. **Narrow estate coverage.** No cross-system catalogue or lineage, no non-SAP warehouse sources, no relationship to SAP MDG change requests or Information Steward artefacts (an import bridge was not found; absence not exhaustively proved). (`docs/diligence/competitive-position.md`)
6. **Replacement positioning is unproven.** Information Steward customers need a migration path for their rules and scorecards; none exists in the repo. **Inference** from the absence of an importer.
7. **AI quality ceiling.** Default model is 3 billion parameters and the UI has three languages, which limits non-English estates (`api/config.py`, `frontend/lib/v2/i18n`). Informatica's agents write rules from natural language, in preview or general availability; NXT Meridian does not (Informatica URLs above).

## 7. Prioritised backlog

Effort: S under a week, M weeks, L months. Owner names the specialist function, not a person.

| # | Item | Why (gap) | Effort | Owner |
|---|---|---|---|---|
| 1 | Start a SOC 2 Type I then ISO 27001 programme; name a second engineer for continuity and a support rota | Gap 1 | L | Security and compliance lead, with engineering management |
| 2 | Publish a scale benchmark on customer-like data and remove the extraction ceilings (wide reads, SAP GUI row limits) | Gap 3 | M | Performance engineer, SAP extraction engineer |
| 3 | Vendor master and business partner write path (BAPI or OData), tested on a sandbox system | Gap 2 | M | SAP integration engineer |
| 4 | Ship a reference staging function module for Migration Cockpit, with install guide | Gap 2 | M | SAP integration engineer, ABAP developer |
| 5 | Migration object coverage map: for each S/4HANA object, state rules, export, write and staging status, and fill the top 20 | Gap 2 | M | Migration product owner |
| 6 | Information Steward and MDG importer: read rule and score exports, produce NXT Meridian rule equivalents | Gaps 5 and 6 | M | Rules engineer, product manager |
| 7 | Reference data hooks: postal validation and optional enrichment through a customer-supplied licence, keeping data on premise | Gap 4 | M | Data quality engineer |
| 8 | Natural-language rule drafting that always writes to the proof harness before activation | Gap 7 | M | Aletheia engineer |
| 9 | Larger multilingual model option and UI languages for the first target markets (pick by pipeline, not guess) | Gap 7 | S to M | Aletheia engineer, frontend engineer |
| 10 | One rule-count script wired to CI that feeds CLAUDE.md, positioning docs and the proof dashboard | Resolves 18,995, 19,011 and about 18,807 | S | Rules engineer |

Suggested order: 10 first because it is cheap and removes a credibility risk, then 1 and 2 in parallel because they gate large deals, then 3, 4 and 5 together, then 6 to 9.

## 8. Open questions this document could not answer

- Competitor pricing for Informatica, Collibra, Ataccama, Tamr, Syniti and Precisely: no cited source gathered.
- Whether MDG, Syniti, Collibra or Ataccama offer any capability the matrix marks U: not searched to completion.
- Information Steward maintenance end date: sources conflict.
- The correct NXT Meridian rule count.
- NXT Meridian pricing: not found in the repository.
