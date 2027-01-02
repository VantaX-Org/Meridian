# Competitive position

A capability comparison against the vendors SAP customers actually shortlist for SAP data quality,
master data and migration (SAP Information Steward, SAP MDG, Syniti, Precisely with Winshuttle, SNP),
and against the general data quality, governance and observability platforms (Informatica, Collibra,
Ataccama, Monte Carlo, Soda).

How to read it:

- **The Meridian column is built only from this repository.** Each cell names the route, screen or file
  that does it, checked with `grep` at the commit this package describes. Where a capability is partial
  or in progress the cell says so and points to the debt register ([roadmap-and-debt.md](roadmap-and-debt.md)).
- **The competitor columns are desk research, not product trials.** They come from vendor documentation,
  public product pages and community material known to the authors in October 2026. No competitor product
  was installed or demonstrated for this document. A cell marked **not verified** means we believe it but
  could not confirm it from a source we would cite; a cell marked **unknown** means we do not know. Neither
  means "absent". A buyer should confirm every competitor cell in a demo or with the vendor.
- Product names change often in this market (Precisely renamed the Winshuttle products; SNP has
  rebranded its platform). Names below are the ones most buyers will recognise.

## 1. What Meridian does, with the evidence

| Capability | Meridian (evidence in this repository) |
|---|---|
| Deployment | customer-hosted Docker Compose or Helm; SAP data stays on the customer host; air-gapped mode (`docker/docker-compose.customer.yml`, `helm/meridian`, `docs/air-gapped-deployment.md`). One deployment serves one customer; the tenant is fixed today (DR-4 in the register) |
| Unit of analysis | SAP business object per system: 47 rule modules across ECC, S/4HANA, SuccessFactors, Concur, Ariba, BTP, eWMS (`checks/rules/`, the landscape at `/`, the object canvas at `/o/{system}/{module}`) |
| Shipped rule content | 19,486 SAP rules in YAML across 46 modules (17,956 enabled, 1,530 derived from the SAP Data Dictionary and shipped disabled; counted 2027-01-02 and held by `tests/checks/test_claim_hygiene.py`), 28 check classes (`checks/rules/`, `checks/runner.py::REGISTRY`); each rule proved to fail one synthetic record and pass another (`tests/checks/test_rule_proofs.py`). The proofs show each rule discriminates; they do not prove SAP semantic correctness on a customer's data |
| SAP extraction | on-premise ECC, S/4HANA and eWMS over RFC with `RFC_READ_TABLE` (`sap/rfc.py`); OData V2 and V4 for SuccessFactors, S/4HANA Cloud and BTP; REST for Concur and Ariba (`sap/`, `api/services/connectivity_manager.py`). ODP over RFC (`RODPS_REPL_ODP_GET_DETAIL`, `OPEN`, `FETCH`, `CLOSE`; `sap/odp.py`) is in the code behind a per-system setting (`extraction_path` = `odp`, or `MERIDIAN_EXTRACTION_PATH`; default `table_reader`; `auto` never picks ODP because of SAP Note 3255746), tested on a fake connector only and not yet run on live SAP; no SLT or CDS-view path (PC-1 in the register) |
| Score | deterministic DAMA score, six weighted dimensions, record-level pass rates, critical cap at 85 and 70, raw and capped shown with the rules that capped it (`api/services/scoring.py`, `GET /api/v1/objects/{module}/receipt`, the ruler and receipt on `/o/{system}/{module}`) |
| Explaining a change | run against run by rule and object (`GET /api/v1/versions/compare`, the run canvas at `/run/{id}`; `GET /api/v1/explain/{metric}`) |
| Business consequence | 53 deterministic rules map failing checks to blocked or degraded SAP features (`agents/config_impact.py`, `db/seeds/config_impact_rules.yaml`, `GET /api/v1/config-impact/{version_id}`); value at risk from a cost model whose shipped values are starting assumptions, not benchmarks (`checks/cost_model.yaml`, `GET /api/v1/simulate/fix/top`) |
| Fix work | one ledger per record and failing field with current, suggested and new value, fill-down, accept, four-eyes approval, fix sheet export and import (`/work`, `GET /api/v1/work/records`, `POST /api/v1/work/decide`, `GET /api/v1/work/export`, `POST /api/v1/work/import`) |
| Write-back to SAP | file export always (`POST /api/v1/remediation/batches/{batch_id}/export`, `GET /api/v1/work/export`); live BAPI write-back for material master, customer, business partner and vendor (simulate then commit, per-record RETURN messages; a vendor only where it is a business partner, through the business partner BAPIs); other objects, vendor company code and purchasing data, and vendors on releases without CVI export only. Status: in the code behind `MERIDIAN_LIVE_WRITEBACK_ENABLED` (off by default) and tested against a fake RFC connector only; not yet run against a live SAP system (DR-2). S/4HANA Cloud and BTP business partner fields can be patched over OData (`api/services/golden_writeback.py`). Every write path needs an approved batch |
| Golden records, match and merge | match rules, scores, survivorship, golden records (`/api/v1/match-rules`, `/api/v1/master-records`, `/o/{system}/{module}/golden`) |
| Business glossary | terms linked to rules and fields (`/api/v1/glossary`, `/o/{system}/{module}/glossary`) |
| Lineage | SAP object lineage model and impact by run (`GET /api/v1/lineage/graph`, `/o/{system}/{module}/lineage`) |
| Data contracts | contracts with versions, breaches and freshness enforcement (`/api/v1/contracts`, `workers/scheduler.py` contract freshness entry) |
| Configuration intelligence | SAP configuration inferred from transactional data, drift alerts (`api/services/config_intelligence/`, `GET /api/v1/config/drift/alerts`) |
| Process readiness | L1 to L5 process documents with field-level status (`GET /api/v1/business-process/{version_id}/{module}`, `/o/{system}/{module}/processes`) |
| Migration readiness and load | waves and readiness certificates with sign-off (`/api/v1/migration/waves/{id}/certificate`, `/o/{system}/{module}/readiness`); since the load slices (re-checked 2027-01-02) it also loads approved data into SuccessFactors, S/4HANA on-premise staging tables, S/4HANA Cloud, Ariba, Concur and Fieldglass and reconciles each load by reading the target back (`docs/load/architecture.md`). None of these load paths is recorded as run against a live SAP system |
| Compliance packs | GDPR, SOX and GxP field classes evidenced by named rules (`/api/v1/policy-packs`, `sap/policy_packs.yaml`) |
| Natural language | rules-first parser into ledger filters, a model only for leftover words (`GET /api/v1/command/nl`, `api/services/nl_query.py`) |
| Role-shaped first screen | persona per role: lead, steward, owner, Basis, process analyst (`frontend/lib/v2/hooks.ts:useV2Session`, `/`). The Basis view is the landscape with a different next step, not a system-health home (PC-11) |
| Alert routing | email, Slack, Teams, webhooks with retries; digests (`/api/v1/webhooks`, `api/routes/notifications.py`, `/api/v1/digests`) |
| Identity | OIDC, SCIM 2.0, API keys, 14 roles with system and module scopes ([security.md](security.md)) |
| Model dependence | every number deterministic; the product runs with no model (`LLM_PROVIDER=none`) |

## 2. The SAP-specialist vendors

| Capability | SAP Information Steward | SAP MDG | Syniti | Precisely (Winshuttle, Data360, Data Integrity Suite) | SNP (CrystalBridge, Glue) |
|---|---|---|---|---|---|
| What it is, in one line | profiling, validation rules, scorecards and metadata on top of SAP Data Services | SAP's governance application for creating and changing master data | SAP data migration and data quality, resold by SAP as SAP Advanced Data Migration and Management by Syniti | Excel-to-SAP automation (Winshuttle) plus general data quality and integrity products | SAP transformation (S/4HANA conversion, selective data transition, carve-outs) and SAP data replication |
| Deployment | on-premise, with SAP Data Services and the BI platform | inside S/4HANA or as a hub; a cloud edition on BTP exists (its roadmap not verified) | cloud platform; on-premise options for older products (not verified for new sales) | desktop and server for Winshuttle; SaaS with agents for the Data Integrity Suite (not verified) | largely installed in the SAP landscape (not verified) |
| SAP extraction | through Data Services connections to SAP applications (tables and extractors) | native | deep, through its migration tooling | reads and writes SAP through transactions and BAPIs | native to its transformation tooling; Glue replicates SAP tables to cloud data platforms |
| Shipped SAP rule content | rules authored per customer; a packaged SAP rule library not verified | validations and derivations (BRF+) per change request; rule-based data quality evaluation reported in recent releases (not verified) | prebuilt SAP object content reported (not verified for size) | unknown | unknown |
| Score | data quality scorecards by dimension with trends | data quality scores reported (not verified) | dashboards and reports (not verified for a dimension score) | unknown for Winshuttle; dashboards in Data360 (not verified) | unknown |
| Fix work and write-back | failed rows viewable; correction through Data Services jobs or a governance tool (not verified) | native: change requests, workflow, approval, activation | loads corrected and migrated data into SAP at scale (core product) | mass create and change in SAP from spreadsheets with validation runs (core product) | writes as part of the transformation (core product) |
| Match and merge | match review workflow | consolidation with match and best record | matching product reported | matching heritage from Trillium (not verified as part of the SAP offer) | unknown |
| Glossary and lineage | Metapedia glossary; metadata lineage | not covered | unknown | catalogue in the Data Integrity Suite (not verified) | unknown |
| Migration readiness | profiling before migration | consolidation before migration (not verified) | core product | load tooling, not a readiness measure (not verified) | core product |

## 3. The general data quality, governance and observability platforms

| Capability | Informatica IDMC | Collibra DQ and Observability | Ataccama ONE | Monte Carlo | Soda |
|---|---|---|---|---|---|
| Deployment | cloud service, with secure agents in the customer network | cloud, with self-hosted options (not verified) | cloud or self-hosted (not verified) | cloud service | cloud service with an agent, or open-source core |
| Unit of analysis | data assets and profiles | data assets, catalogue-centric | data assets and catalogue | tables, domains, data products | datasets |
| SAP extraction | vendor documents SAP connectors (table reader, BAPI and RFC, IDoc, ODP); not tested by us | unknown | SAP connectors reported (not verified) | not covered (warehouse-oriented) | not covered (warehouse-oriented) |
| Rule content | rules built per customer with AI suggestions | rules built per customer, learned checks | rules built per customer, AI suggestions | learned monitors on tables | checks per dataset, no-code or code |
| Score | scorecards | data quality scores per dataset | data quality scores | table health | not covered |
| Explaining a change | unknown | unknown | unknown | incidents with lineage | incidents per dataset |
| Fix work | stewardship and exception tasks in MDM and data quality (not verified for SAP records) | issue workflow (not verified) | stewardship and issue tracking (not verified) | incidents, no record fix | incidents, no record fix |
| Write-back to SAP | possible through its SAP connectors (not verified as a packaged flow) | no | unknown | no | no |
| Golden records | MDM products | no | MDM reported | no | no |
| Glossary and lineage | governance catalogue, lineage | glossary, catalogue, lineage | glossary and lineage | table and field lineage | not covered |
| Data contracts | unknown | unknown | unknown | unknown | contracts with stakeholder approval |
| Alert routing | unknown | unknown | unknown | Slack, Teams, email, incident tools | Slack, Teams, webhooks |
| Model dependence | AI across the platform (CLAIRE) | ML-learned checks | AI features marketed | ML anomaly detection | AI assistant for checks |

## 4. Where Meridian is different, and how confident we are

These are the differences we believe hold. Each is tied to code above. None has been tested in a
side-by-side demo, so each is a hypothesis for the buyer's competitive calls, not a finding.

1. **An SAP-object rule library that ships.** 19,486 rules keyed to SAP tables and fields, each with a
   passing and a failing proof. The general platforms ship engines and build rules per customer. Syniti
   and SAP MDG ship SAP content of their own whose size we could not verify, so "largest SAP rule library"
   is **not** a claim we make.
2. **A score that explains itself.** The receipt shows dimension weights, rules measured, records checked,
   coverage, the measured score, the cap and the rules that caused it (`/o/{system}/{module}`).
   Information Steward also has dimension scorecards; what we have not seen elsewhere is the cap and the
   per-rule reconciliation on one screen. Unverified for MDG and Syniti.
3. **Business consequence in SAP terms.** Failing rules mapped to blocked or degraded SAP features (53
   rules). The money figure that sits beside it comes from assumptions the tenant must set (PC-3).
4. **One product from measurement to approved fix**, customer-hosted, with no dependency on a model.
   The fix leaves as a file by default; live BAPI write-back is in the code behind a switch and not yet
   run against a live SAP system (DR-2).
5. **Model survivorship that is proved before it wins.** When no survivorship rule decides a golden-record
   field, the model may pick a source. It sees only the shape of each source's value (a mask, a length, a
   blank flag, the extraction time, the confidence and whether sources agree), never a value, a preview or
   a hash. The server then checks that the pick names exactly one contributor, that the value is not blank
   and that the confidence is a number between 0 and 1; a pick that fails does not win, and the checks are
   stored with the pick and listed on `/aletheia-survivorship` (`api/services/ai_survivorship.py`,
   `api/routes/aletheia_survivorship.py`). Reltio, Ataccama and Informatica market AI survivorship; we have
   not seen how they bound what the model reads or whether they prove its pick, so this is a hypothesis, not
   a finding. The checks prove the pick is well formed and refers to real data. They do not prove the
   chosen source is the better value. By default a proved pick is only proposed: it is not applied until a
   steward other than the person who triggered the run approves it, and a rejection needs a written reason.
   Approver, time, decision and reason are stored and audited. A tenant can opt in to auto-approve, which
   is off by default. A steward's approval is a human check on a well-formed pick. How often stewards agree with the model is
   measured and shown (the accuracy view returns accepted, overridden and pending counts with the
   acceptance and override rate, per object, per field and per week), but no production figure exists
   yet, so we state none.

Claims we have removed from earlier drafts because we cannot support them:

- "No competitor does X." The earlier version of this document listed five gaps "the research found no
  competitor doing". That research did not cover the SAP-specialist vendors, so the statement was
  untested. It is withdrawn.
- "Write-back to SAP" as a proven differentiator. For on-premise SAP it is in the code behind a switch and
  has not been run against a live SAP system (DR-2).

## Aletheia advantage

Meridian runs its own instance of the Aletheia engine beside each deployment, and the competitors named above do not have it. What it adds, and its bounds:

- **A world model of the run trend.** The engine learns how the composite score, failing-rule and finding counts and the dimension scores move together from run to run, and flags each run that does not fit what it learned, naming the measure that diverged, what it expected and what it saw (`/aletheia/foresight`, `api/services/aletheia_engine.py`). It also learns each measure's normal range and the lead and lag links between measures (Insights, "What moves the score").
- **A go-live date with its uncertainty.** Foresight projects the composite toward the tenant's go-live target with a 95% band and gives a date, an earliest and a latest date. This part is deterministic and works without the engine.
- **Bounded by design.** Only run-level aggregates reach the engine, never a record, a field value or personal data. Every engine result carries an evidence panel (inputs, method, confidence) and sits beside a deterministic result, and the screen says why when the engine is off.

What we do not claim: that the engine's surprises are more accurate than a vendor's anomaly detection. No side-by-side has been run and no production figure exists. The capability map, with what is used and what is not, is in `docs/project/aletheia-capability-map.md`.

## 5. What the competitors do better

Written for the buyer's benefit; every item here is a reason a customer could choose someone else.

- **Production track record at SAP scale.** SAP Information Steward, SAP MDG, Syniti, Winshuttle and SNP
  have years of production use at large SAP estates, with reference customers, partner ecosystems and
  support organisations. Meridian has pilots and an internal acceptance run on synthetic data; this package
  contains no production reference, and nothing in it has been shown running against a live SAP system
  (DR-1).
- **Supported extraction.** SAP's own tools and the migration vendors read SAP through supported
  interfaces (Data Services, ODP extractors, transformation tooling installed in SAP). Meridian reads
  on-premise SAP through `RFC_READ_TABLE`, which SAP does not release for customer use and which many
  Basis teams refuse in production (PC-1).
- **Writing to SAP.** Loading corrected and migrated data into SAP at volume is the core business of
  Syniti, Winshuttle and SNP, and SAP MDG owns the create and change process itself. Meridian exports
  load files, writes back through BAPIs (material, customer, business partner and, where it is a business
  partner, vendor) and, since the load slices, loads into seven destination families (see Migration
  execution); none of this is proven against a live system or at volume.
- **Migration execution.** Syniti and SNP move the data, convert systems and carve out companies.
  Meridian measures readiness, certifies waves and, since the load slices (re-checked 2027-01-02), executes
  loads into SuccessFactors, S/4HANA on-premise (Migration Cockpit staging tables), S/4HANA Cloud, Ariba, Concur
  and Fieldglass, each behind a live-write switch, a four-eyes approval and a dry run, and each reconciled by
  reading the target back (`docs/load/architecture.md`, with its known limits). It does not convert systems or
  carve out companies, and no load path is recorded as run against a live SAP system. It also compares a migration
  run's load files with the target system's next extraction (post-load reconciliation: records
  expected, found, missing and different per target table, and the source, projected and actual
  target data quality score side by side; `/api/v1/migration/runs/{run_id}/reconcile`). That file-based
  reconciliation has not been run against a live SAP system; it has been
  tested only on synthetic extractions. It compares only against a target extraction. It does not
  schedule one: a person starts it from the reconciliation (`POST /api/v1/migration/runs/{run_id}/extract-target`),
  now or not at all. It reads whole business objects of the run's objects, not only the tables the load files carry; it
  answers 409 when an extraction on that system is already running and never queues behind or interrupts it. A
  reconciliation that failed for want of a target analysis starts again by itself when one completes. At export, Meridian keeps a parquet copy of the files
  handed over in object storage (keyed by tenant and export, with a content digest on the export
  record), and the reconciliation compares against the latest copy and says which export it used.
  If the copy cannot be written the export still succeeds and the reconciliation rebuilds the
  expected side from the current mappings and says so. The copy holds record values, personal
  fields included: it is deleted with its run, version purge and tenant purge, and a data-subject
  erasure rewrites it without the person (matched on the source record key; a copy that cannot be
  rewritten is deleted). Copies are not in backups or in files already downloaded. A copy over
  `MERIDIAN_MIGRATION_SNAPSHOT_MAX_MB` (2 GB by default) is not kept and the export records why; only the three newest
  copies of a run stay, and when the newest export has no copy the comparison uses an older one and says so. `DELETE /api/v1/migration/runs/{run_id}` removes a run, its gaps, load files and reconciliations and
  these copies (409 while the run is running; if the copies cannot be removed the run is kept so the delete can be
  retried). Copies already downloaded stay with whoever downloaded them. A table extracted with dropped non-key columns
  and every record present is compared on the remaining fields; a windowed or scoped read, and
  older extractions recorded as partial, still report as not compared.
- **Governance of creation.** SAP MDG stops bad master data at the point of entry with workflow inside
  SAP. Meridian now also checks at entry for the licensed objects (material master, customer master,
  SuccessFactors employee data): the data quality firewall (`/api/v1/dq-firewall/validate`) returns
  block or warn for a candidate record, sample ABAP for the material master BAdI `BADI_MATERIAL_CHECK`
  and a generic customer master hook calls it (`sap/abap/`, `docs/point-of-entry.md`), and an opt-in
  suggestion gives a fix only when the rule itself defines one (its auto-fix steps or its allowed
  values), checked again by the engine. An opt-in duplicate search at entry (material master, customer
  master and business partner) scores a candidate against the golden records Meridian holds, using the
  tenant's match rules, and warns with the existing record's key, score and matched fields; it never
  blocks. The Entry gate screen shows the traffic and the duplicate result. What remains behind
  MDG: the approval chain and staging area are Meridian's and not inside SAP (the opt-in hold, below, stops the SAP save until a Meridian request is approved, but it has not run against a live SAP system); the duplicate search finds candidates only
  by exact normalised value of a match field plus a trigram similarity pass on the three free-text fields (about 114 ms for one query on 1,000,000 synthetic rows, under the application role with row level security on) and a near-value pass on five identifier fields, tax numbers KNA1 STCD1, STCD2 and STCEG and part numbers MARA BISMT and MFRPN, that finds a value one character different or with two neighbouring characters swapped (migration 139; a median of 4 to 14 ms for the whole search of a record on the same 1,000,000 rows). It does not find a difference of two or more characters, skips keys under 5 or over 40 normalised characters, and a near match always warns because adjacent part numbers can be different parts; it skips semantic match rules, searches
  Meridian's golden records rather than live SAP; an opt-in route to a steward opens a change request
  of kind create for a blocked, warned or duplicate-flagged record, deduplicated while open, but only for
  material, customer and vendor objects (SuccessFactors has none and the answer says so), and whether a
  steward is assigned depends on the tenant's change request workflow; an opt-in `hold` of `blocked` or `flagged` makes the same call answer whether the SAP save may go on: a covered record is
  held while its request waits, stays stopped when rejected or already written, and is released once, for 24 hours, when the
  request is approved (a released request cannot also be exported as a load file); the added time was measured locally at
  about 127 ms when a request is opened and none for a repeat, not at SAP scale; and the
  ABAP samples have not been run against a live SAP system. For SuccessFactors there is no sample,
  only a documented integration pattern. Meridian still fixes most bad data after the fact.
- **Breadth beyond SAP.** Informatica, Collibra and Ataccama cover the whole enterprise estate with a
  catalogue, lineage and MDM across systems; Monte Carlo and Soda cover warehouses and lakehouses
  (Snowflake, Databricks, BigQuery). Meridian is SAP, file upload and, new, a read-only PostgreSQL source: a tenant
  admin registers a connection, picks a table or one SELECT, maps columns, and the rows go through the same path as a file
  upload so existing rules score them (Admin, Database sources). Limits: PostgreSQL only; SQL Server is not supported
  because no driver is installed; Snowflake, Databricks and BigQuery are out of scope. A load is one-off and manual,
  not scheduled, capped at 100,000 rows and 60 seconds per statement; the credential rotation script re-encrypts these
  passwords with the same skip-if-already-rotated rule as SAP passwords; a read-only session does not stop a server-side function that writes, so the database
  user must be SELECT-only; the live read-only and row-cap behaviour was tested only against stubs, not a real PostgreSQL
  server. There is still no catalogue or cross-system lineage for these sources.
- **Learned monitoring.** Observability tools lead with learned anomaly monitors. Meridian now learns a
  baseline per object and rule from its own run history (records checked, score, rule fail rate, field
  empty share, field distinct-value share), using median and MAD with weekday seasonality once about 28 runs exist. It flags volume
  drops and spikes, fail-rate jumps, score drops and fields that went empty, shifts in the share of distinct values of a field, stays silent under 5 earlier
  runs, explains each break from aggregate figures only, and takes steward feedback (acknowledge, expected,
  snooze) that feeds back into the baseline. What it does not do: baselines are per tenant and per system,
  with no cross-tenant or industry priors; they run once per analysis run, plus a 15-minute volume-only check between runs: when a sync's extraction has landed and its analysis has not finished, the rows extracted are judged against the rows of earlier synced runs with the same baseline and learned minimum. Score, fail rate and empty share exist only after the checks run, so they have no intra-day signal and are not faked; delta, sampled and multi-module profiles are left out; there are no source change streams; the minimum effect of a monitor is now learned from steward decisions (raised just above the largest effect marked expected in the last 90 days, capped at 3 times the fixed floor, lowered by a confirmed smaller break, never below the floor), for volume, score, fail rate, empty share and distinct share (the empty-share floor keeps today's firing exactly); a break outside the usual range but under a raised minimum is stored as below minimum, raises nothing, shows on the Learned monitors screen and can be confirmed, which lowers the minimum; severity only scales with the learned minimum, the minimum is one number per monitor learned from decisions alone, the rule is a deterministic fold, not a trained model, and no other profile shape is watched (value patterns, numeric or date ranges, top values are never read); and the checks themselves remain
  declared rules (`checks/anomaly.py`, `checks/outliers.py`, `/api/v1/mining/anomalies` are the older layer).
- **Enterprise assurance.** The established vendors offer certifications (for example SOC 2 or ISO 27001
  for their cloud services; buyer to confirm per vendor), multi-tenant operation, SAP partnership or resale
  (SAP resells Syniti's migration product), and 24x7 support. Meridian holds no certification
  (`docs/PRODUCTION_READINESS.md`), is single-tenant in code today (DR-4), and depends on one principal
  engineer ([provenance.md](provenance.md)).
- **Scale evidence.** Meridian's largest production analysis hit a 6 hour limit at 2.78 million issues. After the
  rework, a synthetic local benchmark (one laptop, generated data, 2.8 million issues) ran the issue lifecycle in
  204 seconds. That is not a production run and is not comparable as a speedup; a re-run on the real customer
  system is still open (D-24, `docs/analysis-throughput.md`).
