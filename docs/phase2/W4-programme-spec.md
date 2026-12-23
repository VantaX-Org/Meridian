# Meridian Phase 2, Wave 4 (Programme): build specification

Author: NXT Meridian
Date: 2026-12-23
Branch: `feat/phase2-w4` (from the Wave 1 specification commit; builds after Waves 1, 2 and 3 are merged)
Status: ready to build. This document is the contract for the build lanes in section 15. It contains no production code.

Wave 4 turns the cleaned data of Waves 1 to 3 into a programme the migration lead can run: a prediction of what the target will reject before a record is sent (shadow load), a date by which each object will be ready (readiness forecast), a runbook with a predicted duration against the cutover window (cutover simulation), and a signed proof of what each load carried (evidence pack).

Migrations are numbered 222 to 225 (the specification first called them 230 to 233): 222 revises 221, the head W3 integration leaves. Where this document still says "migration 230 to 233" in running prose, read 222 to 225.

---

## 1. What was verified in the code

Every statement here was read in the worktree. Builders re-check line numbers, not facts.

| Topic | Verified fact |
|---|---|
| Two load simulation modules | `api/services/migration/load_sim.py` produces `s4_load` gaps during an `s4_dry_run` analysis (six `check_*` functions, catalogue `sap/dictionaries/migration/s4_load_rules.yaml`, 15 rules, append-only ids `S4L-*`). `api/services/migration/load_simulation.py` only regroups stored `migration_gap_findings` into a Migration Cockpit style report (`build`, `would_fail`, `message`). Neither stores a prediction per record that can be compared with a real load. |
| Findings are capped, blocked keys are not | `engine._per_record` adds every failing key to the `blocked` set but writes at most `MAX_FINDINGS_PER_GAP` (50,000) `Gap` rows per gap. `migration_gap_findings` therefore cannot be the per-record prediction set. `ModuleResult.ready_keys` is complete. |
| Target configuration | `workers/tasks/run_migration.load_target_config` returns allowed values by `CHECKTABLE.FIELD` from the target's latest config load, else its live `config_snapshots`, else the baseline, with a basis of `live` or `baseline`. `load_simulation` already marks a check-table miss measured on the baseline as `provisional`. |
| Field status | `api/services/migration/field_status.resolve_source_groups` resolves vendor and customer groups (`T077K`, `T077D`) and the material composite (`MARA.MTART`, `MARA.MBRSH`) through `sap/field_status_config.py`. `run_migration` passes only the vendor and customer single-group segments to `analyze`; the code comment names the material composite as a follow-on. |
| Actual load messages | Only `api/services/migration/staging_load.load` sees target messages: it keeps `TYPE` and `MESSAGE` of the load function's `ET_RETURN`, at most 50, and returns them to the caller. Nothing is stored. There is no load log table and no log upload. |
| Post-load | `api/services/migration/post_load.reconcile` compares the export snapshot with the target extract per target table on the DDIC key (`normalise_key`), reports `missing`, `differing`, `unexpected`, and classifies differences. Results are in `migration_reconciliations` (migration 140). Task `workers.tasks.run_reconciliation.run_reconciliation`. |
| Export snapshot | `api/services/migration/snapshot.py` keeps the load and held-back tables of an export as Parquet under `migration-snapshots/<tenant>/<run>/<export>/{load,held}/`, with `digest()` over sorted (object name, sha256). `migration_export_files` holds `snapshot_prefix`, `snapshot_sha256` (migration 143). Only the newest three copies of a run are kept (`KEEP`). |
| Stages | `Stage = Literal["plan", "mock1", "mock2", "dress", "cutover"]` at `api/routes/migration.py:90`; `migration_waves.stage` with the same check constraint (migration 068). A wave has one `target_date` and no dates per stage. `migration_runs` has `wave_id`, `started_at`, `completed_at` and no stage. Nothing records when a wave changed stage. |
| Readiness today | `api/services/insights_readiness.py` is a pure verdict grid (module by wave). `api/services/wave_gate.forecast_gate` projects the score trend. Neither reads open decisions, predicted load errors or steward throughput. |
| Run prediction | `api/services/run_prediction.py` predicts run duration from the tenant's past runs (median rate, quartile band, `confidence`, `percentile`). It reads `analysis_run_steps` (migration 066: `step_name`, `started_at`, `finished_at`, `duration_ms`). The same arithmetic fits steward throughput and cutover steps. |
| Certificate | `api/services/readiness_certificate.py` builds certificate content, hashes canonical JSON (`canonical`, `content_hash`) and stores it in `wave_certificates` with named signatures in `wave_certificate_signatures` (migration 106). The signature is a database row, not a cryptographic signature. |
| Audit chain | `api/services/audit_chain.py` (migration 175). Its own note says an owner of the database can rewrite chain and head together and advises anchoring the head off the box. |
| Crypto available | `cryptography` is already locked (`requirements.lock`, pulled by `PyJWT[crypto]`). `api/utils/crypto.py` encrypts secrets at rest with Fernet under `LLM_KEK`. Ed25519 needs no new dependency. |
| Reconciliation pack | `api/services/reconcile.py` is the SE16 reproduction pack of one rule (`build_pack`), not a load reconciliation. `api/services/receipt_math.py` holds score receipt arithmetic (`breach_ids`, `cap_level_of`, `records_checked_of`). |
| Object ownership | `api/services/migration/load_plan.OWNED_TABLES` maps each object to its tables; `build_plan` derives the load order and its `required` and `reference` edges from DDIC check tables. |
| Frontend | Load journey screens are in `frontend/ui/screens/load` (`Wave.tsx`, `Waves.tsx`, `GoLive.tsx`, `MigrationRun.tsx`, `Plan.tsx`, `LoadTabs.tsx`); routes `frontend/app/(app)/load/...`. `MigrationRun.tsx` already carries ten tabs, twice the kit limit, so Wave 4 adds no tab there. Insights forecast is `frontend/ui/screens/insights/Forecast.tsx`. |

### 1.1 SAP tables and fields cited, and their place in `sap/dictionaries`

All of the following are present in `sap/dictionaries/ecc6/tables` and were read there:

`NRIV` (`OBJECT`, `SUBOBJECT`, `NRRANGENR`, `TOYEAR`, `FROMNUMBER`, `TONUMBER`, `NRLEVEL`, `EXTERNIND`), `T077K` (`KTOKK`, `NUMKR`), `T077D` (`KTOKD`, `NUMKR`), `TB001` (`BU_GROUP`, `NRRNG`), `T134` (`MTART`, `NUMKI`, `NUMKE`, `FLREF`), `T137` (`MBRSH`, `FLREF`), `T003` (`BLART`, `NUMKR`), `T004F` (`BUKRS` holding the field status variant, `FSTAG`), `T001` (`BUKRS`, `FSTVA`, `OPVAR`), `T001B` (`BUKRS` holding the posting period variant, `MKOAR`, `FRYE1`, `FRPE1`, `TOYE1`, `TOPE1`), `T077S` (`KTOKS`, `FAUSS`), `SKB1` (`BUKRS`, `SAKNR`, `FSTAG`), `LFA1.KTOKK`, `KNA1.KTOKD`, `MARA` (`MTART`, `MBRSH`), `BUT000` (`PARTNER`, `BU_GROUP`), `BKPF` (`BUKRS`, `BELNR`, `GJAHR`, `BLART`, `BUDAT`, `MONAT`), `BSID` (`BUKRS`, `KUNNR`), `BSIK` (`BUKRS`, `LIFNR`), and the organisational fields of section 6.2.

Not in `sap/dictionaries`, and therefore not cited as fields anywhere in this document:

| Object | Consequence |
|---|---|
| `T100` (message texts) | Wave 4 ships no table of message numbers. A message class and number is an identifier that arrives with a real load log and is learned from it (section 5.6). Open decision 1. |
| `BAPIRET2` (the row type of `ET_RETURN`) | `staging_load.py` already reads its `TYPE` and `MESSAGE` components. Wave 4 needs the class and number components too. The lane adds `BAPIRET2` to the dictionary from a live DDIC read before it reads those two components; it does not type the names from memory. Until then the staging load path feeds the log with type and text only. Open decision 1. |
| `T130F`, `T130A`, `TMODO`, `TMODU` | Read today by `sap/field_status_config.py`. Wave 4 calls that resolver and adds no new use of these tables. |
| Tables that hold field status per transaction | None is in the dictionary. "Mandatory per transaction" is therefore limited in this wave to what the existing resolver gives per group, plus what the learned rules add from real logs. Open decision 2. |
| `VBFA` | Expected from Wave 3. Section 2. |

---

## 2. What Wave 4 binds to in Waves 1 to 3

This section was first written before Waves 2 and 3 existed. Every name below was read in the code of the worktree
(branch `feat/phase2-w4`, stacked on W3) on 2026-12-23 and corrected where the first text was wrong. Wave 4 still binds
to each wave through one adapter function, so a later rename costs one edit. Corrections to the first text are marked
**corrected**.

### 2.1 Wave 1

| Used for | Real name | Bound in |
|---|---|---|
| The source snapshot an evidence pack names | `snapshot_store.manifest(session, tenant_id, version_id) -> dict or None`, key `manifest_sha256` (also `purged`, `objects`); table `snapshot_manifests.manifest_sha256`. `snapshot_store.current_objects(session, tenant_id, version_id, kind="table") -> {table: row}` is the per-table form. **corrected:** the spec named the table column only | `evidence.source_snapshot()` |
| Reading a sealed snapshot table in DuckDB | `columnar.table_view(con, session, tenant_id, version_id, table, *, kind="table", columns=None, view=None) -> view name` (reads through tombstones). **added:** the first text did not list it | `evidence_totals`, `readiness_forecast.org_units_of` |
| Reading and writing Wave 4's own Parquet (`migration-shadow/`, outside any manifest) | `columnar.connect()`, `register_rows(con, view, batches_or_table)`, `stream(con, sql, params=None, batch_rows=50_000)`, `copy_to(con, sql, params, path, fmt)` with `fmt` `"parquet"` or `"jsonl"`, and `columnar.filesystem()` (S3, or a local directory when `MERIDIAN_SNAPSHOT_FS=local:<dir>`, which the tests use). The object key is `<minio_bucket_uploads>/<object key>` | `shadow_store` |
| Ledger head and anchor | `ledger.head(session, tenant_id) -> {last_seq, last_hash, anchored_seq, anchored_at}`; `ledger.anchor(session, tenant_id, actor=None) -> int or None`. **corrected:** `anchor` writes nothing and returns None when no ledger row was added since the last anchor, so `evidence.seal` must not read its return value as "anchored now". The `evidence.sealed` audit row carries `ledger_through_seq` and `ledger_through_hash` itself, so the two-way binding of section 8.6 holds either way | `evidence.seal` |
| Keyed hash of a value | `ledger.tenant_key(session, tenant_id) -> bytes` (the column `tenants.ledger_hash_key`) and `ledger.keyed(key, digest) -> bytes`. **added:** the first text said "keyed hash under `tenants.ledger_hash_key`" without a function | `shadow_predictors.learned`, `shadow_load.record` |
| Decisions as throughput | Tables `decision_ledger` (`ledger_seq`, `decision`, `origin`, `module`, `key_hash`, `decided_at`, `source_table`, `source_id`, `rule_hash`, `rule_set`), `decision_current` (primary key `tenant_id, scope, check_id, key_hash`), `ledger_chain_head`. `ledger.ACTIVE = ("accept", "fix_value", "reject", "waive")`. **corrected:** `origin` takes `steward`, `approval`, `carry`, `input_changed`, `review`, `undo`, `backfill`, `anchor`. Throughput counts `steward`, `approval`, `review` only. `carry`, `backfill`, `input_changed`, `undo` and `anchor` are not work done in the window | `readiness_forecast.weekly` |
| Open decisions | `decision_reviews.status` takes `open`, `shadow`, `confirmed`, `revised`, `dismissed`, `superseded`. **corrected:** a record has an open decision only at `status = 'open'`; `shadow` is observation mode and does not block | `readiness_forecast.not_ready_sets` |
| Audit row | `api.services.purge.write_audit_row(session, tenant_id, actor, action, entity_type, entity_id, after) -> None`. It returns no `chain_seq`; section 8.6 step 3 reads it back by tenant, action and `entity_id`, as written | `evidence.seal` |
| Rule set of a run | `analysis_versions.metadata->>'rule_set'` (as `ledger.py` and `ledger_carry.py` read it) | `evidence.build_handover` |

### 2.2 Wave 2

| Used for | Real name | Bound in |
|---|---|---|
| Rule identity of a run's findings | **corrected:** the columns are on `findings`, as written by migration 210: `check_id` (the rule id), `rule_hash text NULL`, `rule_revision integer NULL`, `snapshot_id uuid NULL`, `advisory boolean NOT NULL DEFAULT false`. `rule_hash`, `rule_revision` and `snapshot_id` are NULL on runs made before 210 until the nightly back-fill (`rule_identity.backfill`). There is no separate "version" column: the number is `rule_revision`, a per-tenant per-rule counter kept in `rule_revisions (tenant_id, check_id, rule_hash, revision, module, source, tenant_version, app_version, first_version_id, ...)`. `rule_identity.snapshot_id(session, tenant_id, version_id)` returns the manifest id | `evidence.rule_versions()`, the only function that names these columns |
| Evidence rule list | `SELECT DISTINCT check_id, rule_revision, rule_hash, advisory FROM findings WHERE tenant_id = :t AND version_id = :v`. A line is `check_id:rule_revision:rule_hash` (first text: `rule_id:version:rule_hash`). `versions_sha256` is over the sorted lines. A finding with a NULL `rule_hash` is not left out: it is counted in `rules.unversioned` (new manifest key) and listed with an empty hash, so a pack never claims a version it does not know | `evidence.rule_versions`, manifest `rules` |
| Per-predictor precision (section 5.7) | Pattern only: `rule_precision` (migration 211) and `rule_precision.interval(real, n, confidence)`, `rule_precision.measure(session, tenant_id, check_ids)`. No code dependency | |
| Collision forecast beside the shadow load | `api/services/key_forecast.py` (migration 212). No code dependency | |
| Number range object names | **added:** `api/services/golden_keys.py` already holds four of the five: `RANGE_OBJECTS = {material: MATERIALNR, customer: DEBITOR, vendor: KREDITOR, business_partner: BU_PARTNER}`, `range_objects(override)` (a tenant overrides through the setting `key_forecast.range_objects`), and `KEY_OBJECTS` with the group table, group field and range-number fields of each (`range_table`, `range_group`, `range_internal`, `range_external`). The catalogue file keeps all five names (section 5.3) and `tests/test_load_predictors_catalogue.py` asserts the four agree with `RANGE_OBJECTS`; `number_ranges` applies a tenant override through `golden_keys.range_objects`. `RF_BELEG` is Wave 4's own | `shadow_predictors.number_ranges` |
| `NRIV` in the target configuration | **corrected:** W2 reads `NRIV` for the four key objects only (`sap/extraction_registry.py` filters `OBJECT = 'MATERIALNR' OR 'DEBITOR' OR 'KREDITOR' OR 'BU_PARTNER'`, and `tests/test_config_registry_fields.py` guards it). `RF_BELEG` is therefore not read, and `SL-NR-*` on accounting documents is `not_evaluated` until a lane widens that filter (one more `OR OBJECT = 'RF_BELEG'`; the test accepts it). The spine adds `NRIV` to the `fi_gl` entries of `sap/spro_tables.py` (the SPRO read has no filter) | `shadow_predictors.number_ranges` |
| Target configuration as rows | **corrected:** `run_migration.load_target_config` returns `(dict[str, set[str]], basis)`: the allowed values by `TABLE.FIELD`. It does not keep rows, so it cannot give `NRIV` intervals or `T001B` periods. Section 5.8 `config: dict[str, list[dict]]` is a new reader, `shadow_predictors.config_rows(session, dest_system_id, tables) -> (dict[str, list[dict]], basis)`, over `config_snapshots (config_table, config_data)` with the same order of precedence (latest config load, live snapshots, baseline). Lane A writes it | lane A |

### 2.3 Wave 3

| Used for | Real name | Bound in |
|---|---|---|
| Document flow for `SL-REF` on transactional loads | **corrected:** there is no `VBFA`, and no `process_evidence.open_items`. `VBFA` is not in the dictionary (`docflow.py` says so). The flow is built from the fields documents carry about their predecessors: `api/services/process_evidence/docflow.py` `edges_sql(views) -> str or None` and `chain(con, views, doc_type, doc_key, limit=50)`, over views from `process_evidence.views(con, session, run, tables)`, where the run is `process_evidence.current(session, tenant_id, system_id)` and `process_evidence.coverage(session, tenant_id, run_id)` says per table `ok`, `partial`, `not_read`, `not_in_dictionary` or `not_licensed`. Open items are `BSIK` and `BSID`, read into the evidence run (`probe.OPEN_ITEM_TABLES`) | `shadow_predictors.reference_sets` |
| What `SL-REF` actually needs | A master-data reference (`BSID.KUNNR` to a blocked customer, `KNB1` to `KNA1`) needs only the load plan edges, the blocked key sets and the target extract: no W3 call. W3 is used only to extend references along documents (`EKBE` to `EKPO`): when `coverage` shows the tables `ok` the edges are added; otherwise the predictor reports `not_evaluated` with the coverage reason | `reference_sets` |
| Blast radius to order the error list | **corrected:** `api/services/blast.py` has `for_record(session, tenant_id, system_id, module, record_key) -> dict` (one record) and `assess`, `latest`, `documents`; it has no batch function by group. The data is `open_document_totals (evidence_run_id, system_id, object, kind, object_id, org_key, doc_count, row_count, by_currency, ...)`. `object` is `vendor`, `customer` or `material`; `object_id` is the record key (`LIFNR`, `KUNNR`, `MATNR`). The adapter `shadow_load.blast_counts(session, tenant_id, system_id, samples) -> dict[(object, object_id), int]` sums `doc_count` from the system's current evidence run; `shadow_load.rank(groups, blast)` takes that dict (or None). Both are gated on `settings.process_evidence` and skipped when it is off or no run is done | `shadow_load.rank`, `shadow_load.blast_counts` |

If a table a predictor needs was not read, that predictor reports `not_evaluated` with the reason. It never guesses.

### 2.4 Corrections to other sections found while building the spine

| Where | Correction |
|---|---|
| 5.4 primary keys | `PRIMARY KEY ... NULLS NOT DISTINCT` is not valid SQL (a primary key column cannot be NULL). `load_message_map`, `load_predictor_stats` and `readiness_snapshots` carry a `UNIQUE ... NULLS NOT DISTINCT` constraint instead; `load_shadow_groups` has a plain primary key (every column is NOT NULL). Postgres 16 ships, which supports it |
| 5.4 columns added | `load_logs.header_key text` (the sorted header names, to look up a remembered column map); `load_shadow_matches` gains `successes` (`measured` or `inferred`), `unresolved_keys`, `held_back_predicted`, `learned jsonb` (the `Match` response of 9.1 needs them). `load_learned_rules.msg_class` and `msg_no` are `NOT NULL DEFAULT ''` (an unmapped rule has no message yet) |
| 6.3 stage | The wave's `stage` takes `plan` as well. `migration_runs.stage` is stamped `plan` for a run of a wave still in planning; `wave_stage_plan` and `cutover_step_runs` take only `mock1`, `mock2`, `dress`, `cutover`, so capture ignores a `plan` run. The stage trigger also stamps `load_logs.stage`. `wave_stage_events` also gets a first row (NULL to stage) for a wave created after the migration, by an `AFTER INSERT` trigger; the table is not write-once (a wave delete cascades to it) |
| 6.4 arrival | The column of `record_issues` is `first_seen_at` (with `first_seen_version`), not `first_seen` |
| 5.8 `post_load` | The spine adds `keys_out: dict | None = None` to `post_load.reconcile` (accepted and unused). Lane A fills it from `_comparison`. `run_reconciliation` passes a dict and calls `shadow_load.store_reconciliation_log(session, tenant_id, run_id, reconciliation_id, export_id, keys)` (a new stub, section 5.5 source 3) before it sends `compare_run` |
| 5.8 `sap/spro_tables.py` | `NRIV`, `T077D`, `T077K`, `T134`, `TB001`, `T003` were already read (W2). The spine adds `T001` (with `FSTVA`, `OPVAR`), `T004F`, `T001B`, `T077S` and `NRIV` to `fi_gl`. `T137` is read by `sap/field_status_config.py`, not by the SPRO registry |
| 1.1 `T004F`, `T001B` | In the dictionary the first field of both is named `BUKRS` but holds the variant, as the first text says. `T001` carries `FSTVA` and `OPVAR` |
| 8.6 evidence_packs | The write-once guard reuses `snapshot_write_once()` (migration 196). `signing_keys` has its own guard function, `signing_keys_guard()` |
| 15.1 evidence required | With `MERIDIAN_EVIDENCE_REQUIRED` the export row is already committed when the pack fails; the 503 is returned before the file is streamed, and the row stays (the file was never handed over) |

---

## 3. Design decisions in one page

1. **A prediction is a row per record and cause, stored as Parquet.** Postgres holds the run, the grouped counts and the comparison. The findings cap of 50,000 does not apply to predictions.
2. **Predictors are deterministic and named.** Each has a stable id `SL-*` in a catalogue file, a basis (`live`, `baseline`, `learned`) and a measured precision. No model sees a value.
3. **The message class and number is learned, not shipped.** A predictor gains its message when a real log shows which message its records failed with.
4. **Learning is association, not statistics.** A learned rule says: every record carrying this value in this target field failed with this message and none carrying it loaded. It is stored with its support and is withdrawn when a later load contradicts it.
5. **Actual failures come from two sources:** an ingested load log (the message), and the post-load reconciliation (`missing` means the record did not land). Either alone is enough to compute a match rate.
6. **Readiness is counted in records.** A record is ready when it has no open blocking rule result, no open decision and no predicted load error. The score per object, organisational unit and process is ready records over records.
7. **The exit date comes from measured throughput,** read from the decision ledger per object, less the measured arrival of new work. No throughput is assumed. Without history the forecast says so.
8. **Stages get dates.** A wave gains a plan per stage (planned start, planned end, window). A database trigger stamps every run with the stage its wave was in and records every stage change.
9. **A cutover runbook is a list of steps with predecessors.** Meridian steps are timed automatically from tables that already exist; steps outside Meridian are timed by hand. The duration model is the one `run_prediction.py` uses.
10. **The evidence pack is a canonical manifest signed with Ed25519.** One key pair per tenant, private key encrypted at rest in Postgres with the existing key-encryption key, public key exportable. A stand-alone script verifies a pack with the public key alone.
11. **"Anchored in the ledger" means bound both ways.** The pack names the ledger head it was built at. The pack hash, signature and that ledger head are written to the audit chain in the same transaction as a ledger anchor.
12. **An evidence pack has two editions:** `handover` when the load file is exported, `landed` after the reconciliation, carrying the same totals computed on the target extract.

---

## 4. Settings and feature flags

Add to `api/config.py` (`Settings`, with `validation_alias`) and `.env.example`. Workers read the same variables.

| Variable | Default | Meaning |
|---|---|---|
| `MERIDIAN_SHADOW_LOAD` | `true` | Write per-record predictions at the end of every migration analysis. |
| `MERIDIAN_SHADOW_LEARN` | `true` | Derive message mappings and learned rules after each comparison. |
| `MERIDIAN_SHADOW_LEARN_MIN_SUPPORT` | `5` | Failed records a value must explain before a learned rule is kept. |
| `MERIDIAN_SHADOW_LEARN_MAX_DISTINCT` | `500` | A target field with more distinct values than this is not mined. |
| `MERIDIAN_SHADOW_PRECISION_FLOOR` | `0.6` | A predictor measured below this over at least 50 predicted records is shown as provisional and no longer counts against readiness. |
| `MERIDIAN_LOAD_LOG_MAX_MB` | `200` | Largest load log upload. |
| `MERIDIAN_READINESS_FORECAST` | `true` | Take the daily readiness snapshot and serve the forecast. |
| `MERIDIAN_READINESS_THROUGHPUT_DAYS` | `28` | Trailing window for throughput and arrival. |
| `MERIDIAN_READINESS_FREEZE_DAYS` | `2` | Days before a stage's planned start by which an object must be ready. |
| `MERIDIAN_CUTOVER_SIM` | `true` | Capture step timings and serve the runbook. |
| `MERIDIAN_EVIDENCE_PACK` | `true` | Build and sign an evidence pack for each export and each finished reconciliation. |
| `MERIDIAN_EVIDENCE_REQUIRED` | `false` | When true, an export whose pack cannot be signed returns 503 and hands over no file. |

Each task returns `{"status": "disabled"}` at once when its flag is off. Each new endpoint returns 404 with `detail: "This feature is off on this server."` when its flag is off.

---

## 5. Feature 1: shadow load

### 5.1 What it answers

Before a mock: for each record of the load, will the target reject it, with which cause, and (when known) with which SAP message. After a mock: how many of those predictions were right, which real failures were not predicted, and what was learned for the next mock.

### 5.2 Predictor catalogue

New file `sap/dictionaries/migration/load_predictors.yaml`. Append-only; an id is never renumbered or reused. `s4_load_rules.yaml` stays as it is and its rules enter the catalogue by reference.

```yaml
predictors:
  - id: SL-CT            # one entry per predictor
    family: check_table  # field_status | check_table | value_table | number_range | key | format | period | reference | s4_rule | learned
    severity: critical   # default; an s4_rule keeps the severity of its S4L rule
    from_gap: [check_table_value]        # existing gap types that become this predictor, or
    from_rule: null                      # an S4L id, or
    function: null                       # the name of a function in shadow_predictors.py
    reads: []                            # target config tables the function needs
    scope: record                        # record | group (every record of a group or org unit)
    words: "Value is not in the target's check table"
```

| Id | Family | Source of the prediction | Target configuration read |
|---|---|---|---|
| `SL-CT` | check table | Gap `check_table_value` | Allowed values by `CHECKTABLE.FIELD` (`load_target_config`) |
| `SL-DOM` | value table | Gap `domain_value` | Domain fixed values of the target dictionary |
| `SL-VMAP` | value table | Gap `value_unmapped` | `transfer_value_mappings` |
| `SL-FS-REQ` | field status | Gaps `target_mandatory`, `field_status_blank_in_target`; plus the material composite, which Wave 4 switches on (`resolve_source_groups` already returns it keyed by `MARA.MTART` and `MARA.MBRSH`) | Field status per group through `sap/field_status_config.py` (`T077K`, `T077D`, `T134.FLREF`, `T137.FLREF`) |
| `SL-FS-SUP` | field status | Gap `field_status_obsolete_in_target`, as a warning | Same |
| `SL-FS-GRP` | field status | New. `SKB1.FSTAG` of a G/L account is not defined for its company code: no `T004F` row with `T004F.BUKRS` equal to the company code's `T001.FSTVA` and `T004F.FSTAG` equal to the account's value | `T001` (`BUKRS`, `FSTVA`), `T004F` (`BUKRS`, `FSTAG`) |
| `SL-NR-EXT` | number range | New. The record's number lies outside the external interval of its group | Section 5.3 |
| `SL-NR-NONE` | number range | New. The record's group has no interval in the target | Section 5.3 |
| `SL-NR-FULL` | number range | New, scope `group`. The internal interval has fewer free numbers than the load needs | Section 5.3 |
| `SL-NR-INT` | number range | New, warning. The group's interval is internal and the load file supplies a number | Section 5.3 |
| `SL-KEY-MISS`, `SL-KEY-DUP`, `SL-KEY-EXISTS` | key | Gaps `key_missing`, `key_collision`, `target_key_exists` | Target extract for the last |
| `SL-LEN`, `SL-TYPE`, `SL-PREC` | format | Gaps `length_truncation`, `type_conversion`, `precision_loss` | Target dictionary |
| `SL-PERIOD` | period | New, scope `group`. The planned posting date of an open item load falls in a period that is closed for the company code | `T001` (`BUKRS`, `OPVAR`), `T001B` (`BUKRS`, `MKOAR`, `FRYE1`, `FRPE1`, `TOYE1`, `TOPE1`) |
| `SL-REF` | reference | New. A record refers, through a `required` edge of the load plan, to a record that is held back and is not in the target extract (for example `BSID.KUNNR` whose customer is blocked) | Load plan, blocked key sets, target extract; W3 document flow for transactional loads |
| `SL-S4L-*` | S/4 rule | One per rule of `s4_load_rules.yaml`, id `SL-` plus the S4L id | As `load_sim.py` |
| `SL-LRN` | learned | Section 5.6 | Learned rules of the tenant and target |

Rules of evaluation:

- A predictor judged on the baseline (no connected target, or the table was not read) has basis `baseline` and is provisional. It is shown, and it does not count against readiness.
- A predictor whose configuration table could not be read reports `not_evaluated` with the table name. It is listed under "Not evaluated" so that silence is never taken for a pass.
- `SL-PERIOD` needs a planned posting date. It is `wave_stage_plan.posting_date` (section 6.3). Without one the predictor is `not_evaluated`.
- The decoding of `T004F` status strings into field names is not in scope (no decoding table is in the dictionary). Open decision 2.

### 5.3 Number ranges

Read from the target: `NRIV` and the group tables. The number range object for each load object is data in `NRIV.OBJECT`, not a field name, so it is held in the catalogue file and checked at run time:

| Load object | Group field | Group table and its range field | `nr_object` in the catalogue |
|---|---|---|---|
| Supplier | `LFA1.KTOKK` | `T077K.NUMKR` | `KREDITOR` |
| Customer | `KNA1.KTOKD` | `T077D.NUMKR` | `DEBITOR` |
| Business partner | `BUT000.BU_GROUP` | `TB001.NRRNG` | `BU_PARTNER` |
| Material | `MARA.MTART` | `T134.NUMKI` (internal), `T134.NUMKE` (external) | `MATERIALNR` |
| Accounting document (open items) | `BKPF.BLART` | `T003.NUMKR`, with `NRIV.SUBOBJECT` the company code and `NRIV.TOYEAR` the fiscal year | `RF_BELEG` |

The five object names are SAP standard values stated from knowledge, not read from the repository. The lane verifies each against the `NRIV` rows of a connected system before the catalogue entry merges. At run time, an `nr_object` with no row in the target's `NRIV` makes its predictors `not_evaluated`; it never yields a prediction.

Logic per record: group, then range number, then the `NRIV` row. `EXTERNIND` set and the number outside `FROMNUMBER` to `TONUMBER` gives `SL-NR-EXT`. No row gives `SL-NR-NONE`. `EXTERNIND` blank and a number present in the load file gives `SL-NR-INT`. Per group with a blank `EXTERNIND`: `TONUMBER` minus the greater of `NRLEVEL` and `FROMNUMBER` less than the records of the group gives `SL-NR-FULL`. Numbers are compared in the internal form (`checks.frames.internal_format`), numeric when both ends are all digits, else as text of equal length.

`NRIV`, `T001B`, `T004F`, `T077D`, `T077S` are added to the target's configuration read (`sap/spro_tables.py`; `T134`, `TB001`, `T003`, `T077K` are there already). The read is by the existing config sync; Wave 4 adds no connector call.

### 5.4 Storage

Parquet, in the uploads bucket, outside `staging/` (as `migration-snapshots/` is, and for the same reason):

```
migration-shadow/<tenant>/<run>/predicted.parquet
migration-shadow/<tenant>/<run>/actual/<log_id>.parquet
```

`predicted.parquet` columns (all string unless noted): `module`, `source_table`, `record_key`, `target_table`, `target_key` (the DDIC key of the target record in the form `post_load.normalise_key` gives; null when the record has no target key yet), `target_field`, `predictor`, `severity`, `basis`, `provisional` (bool), `org_unit` (section 6.2), `value_digest` (keyed hash of the offending value under `tenants.ledger_hash_key`, so equal values group without the value being stored).

`actual/<log_id>.parquet` columns: `target_table`, `target_key`, `record_key` (filled by the join to the export snapshot when it resolves), `msg_type`, `msg_class`, `msg_no`, `msg_text`, `line_no` (int).

Neither file holds a field value. Both hold record keys, which can be personal (an employee number), so:

- `api/services/subject_requests.py` removes the erased keys from both files of every run, the way it rewrites `migration-snapshots/` today.
- `api/services/purge.py` and `delete_run` remove the `migration-shadow/<tenant>/<run>/` prefix with the run.
- `msg_text` is stored only after it is passed through the existing masking of sensitive values (`checks.base.MASKED` for any substring equal to a value of a personal field of that record in the export snapshot).

Tables (migration 222). All: `tenant_id uuid NOT NULL REFERENCES tenants(id)`, `ENABLE` and `FORCE ROW LEVEL SECURITY`, policy `<table>_rls USING (tenant_id = current_setting('app.tenant_id')::uuid)`.

**`load_shadow_runs`** (one per migration run)

| Column | Type | Notes |
|---|---|---|
| `run_id` | uuid pk | `REFERENCES migration_runs(id) ON DELETE CASCADE` |
| `tenant_id` | uuid | |
| `target_system_id` | uuid NULL | |
| `config_basis` | text NOT NULL | `CHECK IN ('live','baseline')` |
| `catalogue_sha256` | text NOT NULL | Of `load_predictors.yaml` plus `s4_load_rules.yaml` |
| `object_key` | text NOT NULL | The predicted Parquet |
| `sha256` | text NOT NULL | Of the stored bytes |
| `records` | bigint NOT NULL | Records judged |
| `predicted_fail` | bigint NOT NULL | Distinct records with a blocking, non-provisional prediction |
| `predicted_provisional` | bigint NOT NULL | |
| `not_evaluated` | jsonb NOT NULL DEFAULT '[]' | `[{predictor, reason, table}]` |
| `created_at` | timestamptz NOT NULL | |

**`load_shadow_groups`** (the grouped view the screen reads; one row per run, module, predictor, target table, target field, org unit)

`run_id`, `tenant_id`, `module`, `predictor`, `target_table`, `target_field`, `org_unit`, `severity`, `basis`, `provisional`, `records bigint`, `msg_class text NULL`, `msg_no text NULL`, `msg_support numeric NULL` (share of past matched failures that carried that message), `samples text[]` (at most 5 record keys). Primary key over the first seven with `NULLS NOT DISTINCT`. Index `(tenant_id, run_id, records DESC)`.

**`load_logs`** (one per ingested actual load log)

| Column | Type | Notes |
|---|---|---|
| `id` | uuid pk | |
| `tenant_id`, `run_id` | uuid | `run_id REFERENCES migration_runs(id) ON DELETE CASCADE` |
| `export_id` | uuid NULL | The `migration_export_files` row the log belongs to |
| `wave_id` | uuid NULL | |
| `stage` | text NULL | Stamped by trigger from the wave (section 7.2) |
| `source` | text NOT NULL | `CHECK IN ('upload','staging_load','reconciliation')` |
| `filename` | text NULL | |
| `column_map` | jsonb NOT NULL DEFAULT '{}' | Section 5.5 |
| `target_table` | text NULL | When the log is of one table |
| `started_at`, `finished_at` | timestamptz NULL | From the log when it carries times, else NULL |
| `lines`, `records`, `failed_records`, `unresolved_keys` | bigint NOT NULL DEFAULT 0 | |
| `object_key`, `sha256` | text NULL | The actual Parquet |
| `status` | text NOT NULL | `CHECK IN ('queued','parsed','compared','failed')` |
| `error_detail` | text NULL | |
| `created_by` | uuid NULL, `created_by_label` text NULL, `created_at` timestamptz NOT NULL | |

**`load_shadow_matches`** (one per comparison; a run can be compared again when a second log arrives)

`id`, `tenant_id`, `run_id`, `export_id`, `stage`, `log_ids uuid[]`, `reconciliation_id uuid NULL`, `scope_records bigint` (records both predicted on and loaded), `tp`, `fp`, `fn`, `tn bigint`, `match_rate numeric` ((tp + tn) / scope), `precision numeric NULL`, `recall numeric NULL`, `by_predictor jsonb` (`[{predictor, predicted, confirmed, precision}]`), `by_message jsonb` (`[{msg_class, msg_no, text, records, predicted, top_predictor}]`), `unpredicted jsonb` (the top 50 message groups with no prediction, with sample keys), `created_at`. Index `(tenant_id, run_id, created_at DESC)`.

**`load_message_map`** (learned: which message a predictor's failures carry)

`tenant_id`, `target_system_id` (NULL means any target), `predictor`, `target_table`, `target_field`, `msg_class`, `msg_no`, `msg_text`, `support bigint`, `of bigint`, `last_match_id uuid`, `updated_at`. Primary key `(tenant_id, target_system_id, predictor, target_table, target_field, msg_class, msg_no)` `NULLS NOT DISTINCT`.

**`load_learned_rules`** (learned: a value that the target rejected)

| Column | Type | Notes |
|---|---|---|
| `id` | uuid pk | |
| `tenant_id`, `target_system_id` | uuid | |
| `target_table`, `target_field` | text NOT NULL | |
| `value_digest` | bytea NOT NULL | Keyed hash of the value |
| `value_shown` | text NULL | The value itself, NULL when the field is personal (`is_pii_field`) |
| `msg_class`, `msg_no`, `msg_text` | text | |
| `support` | bigint NOT NULL | Failed records carrying the value |
| `contradicted` | bigint NOT NULL DEFAULT 0 | Loaded records carrying the value, counted in later loads |
| `status` | text NOT NULL | `CHECK IN ('active','withdrawn','dismissed')` |
| `first_match_id`, `last_match_id` | uuid | |
| `created_at`, `updated_at` | timestamptz | |

`UNIQUE (tenant_id, target_system_id, target_table, target_field, value_digest, msg_class, msg_no)`.

**`load_predictor_stats`** (running precision per predictor)

`tenant_id`, `target_system_id`, `predictor`, `predicted bigint`, `confirmed bigint`, `matches integer`, `updated_at`. Primary key the first three, `NULLS NOT DISTINCT`. Precision is `confirmed / predicted`.

### 5.5 Getting the actual log in

Three sources, one table.

1. **Upload** (`POST /migration/runs/{run_id}/load-logs`). CSV, XLSX or tab-separated text; magic byte validation and formula sanitisation as every upload. The caller maps the file's columns to Meridian's log fields: `key` (one or more columns, in the order of the target table's DDIC key), `msg_type`, `msg_class`, `msg_no`, `msg_text`, optional `target_table`, optional `time`. Only `key` and one of `msg_type` or `msg_text` are required. The mapping is remembered per tenant and file header set (in `load_logs.column_map`, looked up by the sorted header names) so the second upload needs no mapping. A log with no class and number still gives a match rate; it gives no message learning.
2. **Staging load.** `api/routes/staging_load.py` stores the messages `staging_load.load` returns as a `load_logs` row with source `staging_load`. Type and text today; class and number once `BAPIRET2` is in the dictionary (section 1.1). The cap of 50 messages in `staging_load.load` is raised to all messages for storage; the response keeps 50.
3. **Reconciliation.** When `run_reconciliation` finishes, each `missing` record of a comparable table is an actual failure with no message. Stored as a `load_logs` row with source `reconciliation`. `post_load.reconcile` gains a `keys_out` argument that receives the complete `missing` and found key sets per table (today the record rows are capped at 100).

Key resolution: log keys are normalised with `post_load.normalise_key` against the target dictionary and joined in DuckDB to the export snapshot's load side (which carries the target key and `SOURCE_RECORD`). Keys that do not resolve are counted in `unresolved_keys` and listed (first 100) in the comparison; they are excluded from the match rate and shown, never dropped silently.

A record is an **actual failure** when a log holds a message of type `E` or `A` for it, or the reconciliation reports it missing. A record is an **actual success** when the reconciliation found it, or, with no reconciliation, when it is in the load file and the log holds no `E` or `A` message for it. With a log that lists only errors and no reconciliation, successes are inferred; the comparison says `successes: inferred`.

### 5.6 Comparison and learning

`shadow_load.compare(run_id)`:

1. Scope: records of the export's load side. Predicted failures that were held back and never sent are outside the scope and reported apart as `held_back_predicted`.
2. For each record: predicted (any blocking prediction, provisional included, since the question is whether the predictor was right) against actual. Counts `tp`, `fp`, `fn`, `tn`. Match rate is `(tp + tn) / scope`. Precision `tp / (tp + fp)`, recall `tp / (tp + fn)`, each NULL when its denominator is zero.
3. Per predictor: predicted and confirmed. Upsert `load_predictor_stats`.
4. Per message (class, number): records, how many were predicted, by which predictor most. Message groups with no predicted record go to `unpredicted`.
5. **Message map.** For each (predictor, target table, target field) and each message its confirmed records carry, upsert `load_message_map` with `support` and `of`. The next shadow run shows the message with the highest `support / of` for that predictor and field, when that share is at least 0.5, as "expected message".
6. **Learned rules.** For each unpredicted message group with at least `MIN_SUPPORT` records: for each target field of the group's table in the export snapshot with at most `MAX_DISTINCT` distinct values, find values `v` such that at least `MIN_SUPPORT` failed records of the group carry `v` and no loaded record carries `v`. Each such (field, value, message) becomes an `active` `load_learned_rules` row. When several fields qualify for the same group, keep the one that covers the most failed records, ties broken by field name. Done in DuckDB as one grouped query per table.
7. **Contradiction.** For every `active` learned rule of the target, count loaded records of this load that carry the value. Any makes `contradicted` rise; a rule with `contradicted > 0` is set to `withdrawn`. A steward can also `dismiss` a rule (for example after the configuration was transported).
8. Write the `load_shadow_matches` row and audit `shadow.compared`.

In the next shadow run, `SL-LRN` predicts a failure for each load record that carries the value of an `active` learned rule in that target field, with the rule's message. A learned rule is provisional (it does not count against readiness) until it has been confirmed by a second load; then it counts.

Everything above is counted, never estimated. With fewer than `MIN_SUPPORT` records nothing is learned and the group stays listed as unpredicted for a person to read.

### 5.7 Per-predictor precision

After each comparison, a predictor whose `load_predictor_stats` precision is below `MERIDIAN_SHADOW_PRECISION_FLOOR` over at least 50 predicted records is treated as provisional in every later shadow run for that target: shown with its measured precision, excluded from `predicted_fail` and from readiness. It returns when its precision recovers. The predictor list endpoint shows the figure for every predictor, so the rule is visible.

### 5.8 Service modules

`api/services/migration/shadow_predictors.py` (new; pure, frames in, arrays out)

```python
@dataclass(frozen=True)
class Predictor: id: str; family: str; severity: str; from_gap: tuple[str, ...]; from_rule: str | None
                 function: str | None; reads: tuple[str, ...]; scope: str; words: str

def catalogue() -> dict[str, Predictor]                               # lru_cache; load_predictors.yaml + s4_load_rules.yaml
def catalogue_sha256() -> str
def predictor_for_gap(gap_type: str, detail: str) -> str | None       # 'check_table_value' -> 'SL-CT'; 's4_load' + 'S4L-..' -> 'SL-S4L-..'
def number_ranges(load: dict[str, pd.DataFrame], config: dict[str, list[dict]], dictionary) -> tuple[list[Prediction], list[NotEvaluated]]
def field_status_group(load, config, dictionary) -> tuple[list[Prediction], list[NotEvaluated]]     # SL-FS-GRP
def posting_period(load, config, posting_date: date | None) -> tuple[list[Prediction], list[NotEvaluated]]
def reference_sets(plan, blocked: dict[str, set[str]], target_keys: dict[str, set[str]], load) -> list[Prediction]
def learned(load, rules: list[dict], key: bytes) -> list[Prediction]
```

`api/services/migration/shadow_store.py` (new; Parquet in and out through `columnar`)

```python
def write_predicted(tenant_id: str, run_id: str, rows: "pa.RecordBatchReader") -> tuple[str, str, int]   # object_key, sha256, rows
def write_actual(tenant_id: str, run_id: str, log_id: str, rows) -> tuple[str, str, int]
def predicted_view(con, tenant_id: str, run_id: str) -> str
def actual_view(con, tenant_id: str, run_id: str, log_ids: list[str]) -> str
def erase_keys(tenant_id: str, run_id: str, record_keys: set[str]) -> int
def delete_run(tenant_id: str, run_id: str) -> int
```

`api/services/migration/shadow_load.py` (new; orchestration)

```python
def record(session, tenant_id: str, run_id: str, sink: "ShadowSink", config, plan, dictionary) -> dict   # called by run_migration
def groups(session, tenant_id: str, run_id: str, *, module=None, predictor=None, org_unit=None) -> list[dict]
def records(session, tenant_id: str, run_id: str, *, predictor, target_field=None, limit: int, after: str | None) -> list[dict]
def ingest_log(session, tenant_id: str, log_id: str, data: bytes) -> dict
def compare(session, tenant_id: str, run_id: str, export_id: str | None = None) -> dict
def learn(session, tenant_id: str, match_id: str) -> dict                                   # steps 5 to 7 of section 5.6
def rank(groups: list[dict], blast: dict | None) -> list[dict]
```

Changes to existing modules:

| File | Change |
|---|---|
| `api/services/migration/engine.py` | `analyze` takes an optional `shadow: ShadowSink`. `_per_record` and the key checks call `shadow.add(table, keys, gap_type, target, severity, provenance, values)` with every failing index, before the cap. `ShadowSink` is a small class in `shadow_predictors.py` that buffers Arrow arrays per 100,000 rows. No behaviour changes when `shadow` is None. |
| `api/services/migration/load_sim.py` | `simulate` takes the same optional sink; `_gaps` feeds it. A new `check_number_ranges` is not added here: the new predictors live in `shadow_predictors.py` so this module stays the S4L rule module. |
| `api/services/migration/load_simulation.py` | `build` takes optional `shadow_groups` and adds to each group row `predictor`, `expected_message` (`{class, number, text, support}` or null), `measured_precision`, and to the report `match` (the newest `load_shadow_matches` summary or null). `message()` is unchanged: it stays the fallback text when no message was learned. |
| `api/services/migration/post_load.py` | `reconcile` and `_comparison` take `keys_out: dict | None` and fill the complete missing and found key sets per table. |
| `api/services/migration/field_status.py` | No change; `run_migration` now passes the material composite it already returns. |
| `workers/tasks/run_migration.py` | Create the sink, pass it, and after the module loop call `shadow_load.record`. Pass the material field status segment. Read the target's `NRIV`, `T001`, `T001B`, `T004F`, group tables from `config_snapshots` into `config`. |
| `workers/tasks/run_reconciliation.py` | After a finished reconciliation: store the `reconciliation` load log, then `send_task("workers.tasks.shadow_load.compare_run", ...)`. |
| `api/routes/staging_load.py` | Store the returned messages as a load log. |
| `sap/spro_tables.py` | Add `NRIV`, `T001B`, `T004F`, `T077D`, `T077S` to the configuration read for the modules that own them. |
| `api/services/subject_requests.py`, `api/services/purge.py`, `api/routes/migration.py` (`delete_run` only) | Erase and delete the shadow prefix. |

---

## 6. Feature 16: readiness forecast

### 6.1 The readiness of a record

For a wave, a record of an object's anchor table (`OWNED_TABLES[module][0]`) on the wave's newest finished run is **ready** when all three hold:

| Class | Not ready when | Read from |
|---|---|---|
| `rule` | It has an open record issue of a blocking severity (`critical`, `high`) | `record_issues` with `status` in `open`, `in_progress`, scope the wave's source system |
| `decision` | It has an open decision review, or a remediation item in a batch that is not yet approved | W1 `decision_reviews` (`status = 'open'`), `remediation_items` joined to `remediation_batches` in `draft` |
| `load` | It has a blocking, non-provisional shadow prediction on the wave's newest migration run | `predicted.parquet` |

A record with a signed-off issue (`accepted`) is ready: the decision was made. A record of a dependent table (for example `KNB1` under `KNA1`) counts against its anchor record through the join graph the check engine already uses (`checks/frames.py` over `sap/dictionaries/joins.yaml`).

`readiness = ready records / records * 100`, two decimals, with the same rule as `engine.verdict_for`: a score that rounds to 100 with any record not ready is shown as 99.99.

### 6.2 Dimensions

**Object**: the module.

**Organisational unit**: read from the record's own tables. New file `sap/dictionaries/migration/org_units.yaml`, every entry checked against the dictionary by a test:

```yaml
# table: {field: FIELD, kind: company_code | plant | sales_org | purchasing_org | valuation_area | controlling_area}
KNB1: {field: BUKRS, kind: company_code}
LFB1: {field: BUKRS, kind: company_code}
SKB1: {field: BUKRS, kind: company_code}
ANLA: {field: BUKRS, kind: company_code}
BSID: {field: BUKRS, kind: company_code}
BSIK: {field: BUKRS, kind: company_code}
EKKO: {field: BUKRS, kind: company_code}
MARC: {field: WERKS, kind: plant}
MARD: {field: WERKS, kind: plant}
MBEW: {field: BWKEY, kind: valuation_area}
KNVV: {field: VKORG, kind: sales_org}
MVKE: {field: VKORG, kind: sales_org}
VBAK: {field: VKORG, kind: sales_org}
LFM1: {field: EKORG, kind: purchasing_org}
CSKS: {field: KOKRS, kind: controlling_area}
```

A record of a client-level table (`MARA`, `KNA1`, `LFA1`, `BUT000`) belongs to every organisational unit its dependent rows name and, with none, to the unit `(client)`. A table not in the file has the single unit `(client)`. Names of units come from the configuration already read (`T001`, `T001W`, `TVKO`, `T024E`) when present, else the code alone.

**Process**: the L1 processes of `sap/process_definitions.py` (each lists its `modules`). A process's readiness is the pooled ready records over records of its objects, with the weakest object named. No new mapping is introduced.

### 6.3 Stage plan (shared with feature 17)

Table **`wave_stage_plan`** (migration 223): `tenant_id`, `wave_id uuid REFERENCES migration_waves(id) ON DELETE CASCADE`, `stage text CHECK IN ('mock1','mock2','dress','cutover')`, `planned_start timestamptz NULL`, `planned_end timestamptz NULL`, `posting_date date NULL`, `parallel_loads integer NOT NULL DEFAULT 0` (0 means no limit), `note text NULL`, `updated_by`, `updated_at`. Primary key `(wave_id, stage)`. `CHECK (planned_end IS NULL OR planned_start IS NULL OR planned_end > planned_start)`. The window of a stage is `planned_end - planned_start`.

Table **`wave_stage_events`** (migration 223, append-only): `id`, `tenant_id`, `wave_id`, `from_stage`, `to_stage`, `changed_by uuid NULL`, `changed_at timestamptz NOT NULL DEFAULT now()`. Filled by an `AFTER UPDATE OF stage ON migration_waves` trigger when the stage changes. This gives the real start of every stage without a change to the wave routes.

Column **`migration_runs.stage text NULL`** (migration 223), set by a `BEFORE INSERT` trigger from the wave's stage when the run has a `wave_id` and no stage. Existing rows stay NULL (their stage is not known and is not guessed).

The **next mock** of a wave is the stage after its current one in the order of the `Stage` literal that has a `planned_start` in the future. `migration_waves.target_date` is used as the cutover start when the cutover row has no `planned_start`.

### 6.4 Throughput and the exit date

Per object and class, over the trailing `THROUGHPUT_DAYS`, split into whole weeks ending today:

| Class | Closed per week | Arrived per week |
|---|---|---|
| `rule` | `decision_ledger` rows of the module with `decision` in `ledger.ACTIVE` and `origin` in `steward`, `approval`, `review`, by `decided_at`, counted in distinct `key_hash` | `record_issues` of the module and blocking severity by `first_seen` (the column the issue table already has for the first run that saw it; the lane reads its exact name) |
| `decision` | `decision_reviews` resolved, and `remediation_batches` approved, by their timestamps, in items | The same tables by creation time |
| `load` | The fall in distinct predicted records between successive `load_shadow_runs` of the wave, spread evenly over the days between them | The rise, likewise |

Carried decisions (`origin = 'carry'`) and back-filled rows are not throughput: nobody did that work in the window.

`net = closed - arrived` per week. With `remaining` the records of the class that are not ready beyond what the wave's threshold allows (`records * (1 - min_readiness / 100)`, shared across classes in proportion to their open counts):

- `days = remaining / (median weekly net / 7)`; exit date P50 is today plus `days`.
- Early and late dates use the 75th and 25th percentile weekly net (`run_prediction.percentile`); with fewer than four weeks, the highest and lowest week.
- Confidence by `run_prediction.confidence` on the number of weeks that had any closure.
- An object's exit date is the latest of its three classes. A wave's is the latest of its objects.

Status per object against the next mock's `planned_start` less `FREEZE_DAYS`:

| Status | When |
|---|---|
| `ready` | `remaining` is 0 in every class |
| `on_track` | The late date is on or before the deadline |
| `at_risk` | The P50 date is on or before the deadline and the late date is after it |
| `will_miss` | The P50 date is after the deadline |
| `not_converging` | Median net is zero or negative in a class with work remaining |
| `no_history` | No closure in the window; no date is given |
| `no_deadline` | The wave has no future stage with a planned start; dates are given, no flag |

Each status carries its reasons in words built from the numbers ("412 records with an open rule result; 38 closed and 51 arrived per week over 4 weeks"). The required rate to make the deadline is also returned (`remaining / days to deadline`) so a lead can see the gap between measured and needed.

### 6.5 Snapshots

Table **`readiness_snapshots`** (migration 223): `tenant_id`, `wave_id`, `taken_on date`, `dimension text CHECK IN ('object','org_unit','process')`, `ref text` (module, `kind:code`, or process id), `module text NULL` (for an org unit row: the object it is of), `records bigint`, `ready bigint`, `open_rule bigint`, `open_decision bigint`, `open_load bigint`, `score numeric`, `run_id uuid NULL`, `migration_run_id uuid NULL`. Primary key `(wave_id, taken_on, dimension, ref, module)` `NULLS NOT DISTINCT`. One snapshot per wave per day, upserted, so a second run the same day replaces the first. Kept 400 days (pruned by the task).

Table **`readiness_forecasts`** (migration 223): `tenant_id`, `wave_id`, `taken_on`, `module`, `status`, `exit_p50 date NULL`, `exit_early date NULL`, `exit_late date NULL`, `deadline date NULL`, `deadline_stage text NULL`, `required_per_week numeric NULL`, `by_class jsonb` (per class: remaining, closed, arrived, net, weeks), `confidence text`, `reasons jsonb`. Primary key `(wave_id, taken_on, module)`. Keeping each day's forecast lets the screen show whether the date is moving out.

### 6.6 Service modules

`api/services/insights_readiness.py` (extended; stays pure)

```python
CLASSES = ("rule", "decision", "load")

@dataclass
class ReadinessCount: ref: str; records: int; ready: int; open_rule: int; open_decision: int; open_load: int
                      @property score -> float

def readiness_score(records: int, not_ready: int) -> float
def combine(counts: list[ReadinessCount], ref: str) -> ReadinessCount          # pooled; for process and wave
def forecast_status(exit_p50, exit_late, deadline, remaining: dict, net: dict, weeks: int) -> str
def allowed_not_ready(records: int, min_readiness: float) -> int
```

`api/services/run_prediction.py` (extended)

```python
def predict_throughput(weekly_closed: list[float], weekly_arrived: list[float], remaining: int,
                       today: date) -> dict   # net_median, net_low, net_high, exit_p50, exit_early, exit_late, weeks, confidence
```

`api/services/readiness_forecast.py` (new; reads the database)

```python
def not_ready_sets(session, tenant_id: str, wave) -> dict[str, dict[str, set[str]]]      # module -> class -> anchor record keys
def org_units_of(session, tenant_id: str, wave, module: str) -> dict[str, set[str]]      # 'kind:code' -> anchor keys (DuckDB over the snapshot)
def counts(session, tenant_id: str, wave) -> list[tuple[str, str | None, ReadinessCount]]   # (dimension, module, count)
def weekly(session, tenant_id: str, wave, module: str, today: date) -> dict[str, dict[str, list[float]]]
def snapshot(session, tenant_id: str, wave_id: str, today: date | None = None) -> dict   # writes both tables; idempotent
def read(session, tenant_id: str, wave_id: str, *, dimension: str = "object", module: str | None = None) -> dict
def history(session, tenant_id: str, wave_id: str, module: str | None, days: int = 90) -> list[dict]
def next_deadline(session, tenant_id: str, wave) -> tuple[str | None, date | None]
```

`api/services/readiness_certificate.py` (extended): the certificate content gains, per object, `readiness` (`score`, `open_rule`, `open_decision`, `open_load`), `forecast` (`status`, `exit_p50`), and `shadow` (`predicted_fail`, the newest `match_rate` or null). The gate is unchanged in this wave: predicted load errors are shown on the certificate and do not refuse it. Open decision 6. The content hash now also gets an Ed25519 signature (section 8.6).

`api/services/migration/cockpit.py`: `load_cockpit` adds `readiness` (the newest snapshot rows of the wave) and `forecast` keeps its existing trend field under the name it has; the new forecast is returned as `exit_forecast` so the screen can show both until the trend card is retired.

---

## 7. Feature 17: cutover simulation

### 7.1 Runbook

Table **`cutover_steps`** (migration 224; the runbook of a wave)

| Column | Type | Notes |
|---|---|---|
| `id` | uuid pk | |
| `tenant_id`, `wave_id` | uuid | `wave_id REFERENCES migration_waves(id) ON DELETE CASCADE` |
| `seq` | integer NOT NULL | Display order |
| `name` | text NOT NULL | |
| `kind` | text NOT NULL | `CHECK IN ('extract','check','fix','analyse','export','load','reconcile','manual')` |
| `module` | text NULL | The object, for a step of one object |
| `owner_label` | text NULL | |
| `depends_on` | uuid[] NOT NULL DEFAULT '{}' | Predecessor step ids, same wave |
| `auto` | boolean NOT NULL | True when Meridian times it |
| `fixed_minutes` | numeric NULL | A planned duration for a manual step with no rehearsal yet |
| `scales_with` | text NOT NULL DEFAULT 'none' | `CHECK IN ('none','records')` |
| `in_window` | boolean NOT NULL DEFAULT true | False for preparation before the downtime window |
| `removed_at` | timestamptz NULL | A removed step keeps its timings |
| `created_at`, `updated_at` | timestamptz | |

`UNIQUE (wave_id, name)`. A trigger refuses a `depends_on` that names a step of another wave. The service refuses a cycle (422 with the cycle named).

`cutover.seed(wave)` builds the first runbook from what is known: per object of the wave in `load_plan.build_plan` order, the steps extract, check, analyse, export, load, reconcile, with `depends_on` from the plan's `required` edges between objects (a `reference` edge adds no predecessor; the delta pass it implies is added as its own load step, as `load_plan` describes), and with each step's own chain inside the object. Seeding is idempotent on `(wave_id, name)` and never removes a step a person added.

### 7.2 Timings

Table **`cutover_step_runs`** (migration 224; one row per step, stage and rehearsal)

`id`, `tenant_id`, `wave_id`, `step_id`, `stage text CHECK IN ('mock1','mock2','dress','cutover')`, `source text CHECK IN ('auto','manual','log')`, `ref_kind text NULL`, `ref_id text NULL`, `started_at timestamptz NOT NULL`, `finished_at timestamptz NULL`, `records bigint NULL`, `ok boolean NULL`, `note text NULL`, `entered_by uuid NULL`, `created_at`. `UNIQUE (step_id, stage, ref_kind, ref_id)` `NULLS NOT DISTINCT` so capture is idempotent. `CHECK (finished_at IS NULL OR finished_at >= started_at)`.

Automatic capture, `cutover.capture(wave_id, stage)`, reads only tables that exist:

| Step kind | Start and finish | Records |
|---|---|---|
| `extract`, `check` | `analysis_run_steps` of the versions the wave's stage runs read (`step_name` matched to the kind by the mapping `run_steps.py` already defines), min `started_at` to max `finished_at` | Records checked of the object (`receipt_math.records_checked_of`) |
| `analyse` | `migration_runs.started_at`, `completed_at` where `stage` is the stage | `gap_summary[module].records` |
| `export` | `job_history` rows of kind export for the run when present (job `started_at`, `finished_at`), else the `migration_export_files.created_at` as finish with no start (then the step has no measured duration and says so) | `record_count` |
| `load` | `load_logs.started_at`, `finished_at` when the log carries times; else a manual entry | `load_logs.records` |
| `reconcile` | `migration_reconciliations.created_at`, `completed_at` | `summary.expected` |
| `fix` | Not timed automatically: steward work is forecast by feature 16, not by the runbook | |
| `manual` | Entered by a person: start and finish, or a duration | |

A run belongs to a stage through `migration_runs.stage` (section 6.3). A run with a NULL stage (made before Wave 4) is never attributed.

### 7.3 Prediction

Per step, from its `cutover_step_runs` in stage order, newest first, at most `run_prediction.HISTORY`:

- `scales_with = 'records'`: the history is `[{records, run_records: records, seconds}]` and the prediction is `run_prediction.predict_object(history)` rescaled to the **cutover volume**: the object's record count on the wave's newest finished run (not the median of rehearsals, because a mock is often a subset). Low and high use the quartile rates.
- `scales_with = 'none'`: the median duration, with the lowest and highest as the band (quartiles from four).
- No rehearsal: `fixed_minutes` as P50 with no band, confidence `none`, flagged `planned, not measured`. A step with neither is `unknown` and the whole simulation reports `incomplete` and names it.

A failed rehearsal (`ok = false`) is kept out of the median and counted, so a step that failed twice in three mocks shows that.

### 7.4 Schedule and critical path

`cutover.schedule(steps, durations, parallel_loads)`, pure:

1. Topological order of the steps with `in_window = true`. Steps outside the window are scheduled the same way and reported apart as preparation.
2. Forward pass for earliest start and finish, backward pass for latest start and finish, slack per step. The critical path is the chain of zero-slack steps from a start to the end, ties broken by `seq`.
3. When `parallel_loads > 0`, steps of kind `load` are placed by a serial schedule: at each moment at most that many loads run; among loads whose predecessors are done, the one with the longest remaining path goes first, ties by `seq`. The pass is repeated with P50, low and high durations.
4. Result per step: `start_offset`, `end_offset` (seconds from the window start), `slack`, `critical: bool`; overall `duration_p50`, `duration_low`, `duration_high`.

Gap to the window: `window = planned_end - planned_start` of the cutover row. `gap_p50 = duration_p50 - window`, `gap_high = duration_high - window`. Verdict:

| Verdict | When |
|---|---|
| `fits` | `duration_high <= window` |
| `tight` | `duration_p50 <= window < duration_high` |
| `over` | `duration_p50 > window` |
| `no_window` | No cutover window is planned |
| `incomplete` | A step in the window has no duration |

With the verdict come the three critical steps with the largest P50, each with its share of the path, so the lead sees where an hour could be won. Nothing is recommended beyond that.

Table **`cutover_simulations`** (migration 224): `id`, `tenant_id`, `wave_id`, `basis_stage text` (the newest stage with timings), `window_seconds bigint NULL`, `duration_p50`, `duration_low`, `duration_high bigint NULL`, `verdict text`, `critical_path uuid[]`, `steps jsonb` (the per-step result), `volume jsonb` (records per object used), `overrides jsonb NULL`, `created_by`, `created_at`. A simulation is stored when it is run by the nightly task or saved by a person; a what-if (`overrides` in the request: a step's duration, `parallel_loads`, a step left out) is computed and returned without being stored unless `save` is true.

### 7.5 Service module `api/services/cutover.py` (new)

```python
KINDS = ("extract", "check", "fix", "analyse", "export", "load", "reconcile", "manual")

def seed(session, tenant_id: str, wave) -> int                                         # steps added
def steps(session, tenant_id: str, wave_id: str) -> list[dict]
def upsert_step(session, tenant_id: str, wave_id: str, body: dict, actor) -> dict      # refuses a cycle
def remove_step(session, tenant_id: str, step_id: str, actor) -> None
def capture(session, tenant_id: str, wave_id: str, stage: str) -> dict                 # captured, skipped
def record_manual(session, tenant_id: str, step_id: str, stage: str, started_at, finished_at, ok, note, actor) -> dict
def durations(session, tenant_id: str, wave, steps: list[dict]) -> dict[str, dict]     # step id -> p50, low, high, basis, confidence
def schedule(steps: list[dict], durations: dict[str, dict], parallel_loads: int = 0) -> dict      # pure
def simulate(session, tenant_id: str, wave, overrides: dict | None = None, save: bool = False, actor=None) -> dict
def stage_summary(session, tenant_id: str, wave_id: str) -> list[dict]                 # per stage: actual start, end, duration, steps timed
```

---

## 8. Feature 18: signed evidence pack per load

### 8.1 What a pack is

One pack per load file handed over (a `migration_export_files` row), edition `handover`. A second pack for the same export after its reconciliation finishes, edition `landed`. A pack is a canonical JSON manifest, its SHA-256, an Ed25519 signature over that hash, and a row in the audit chain. It can be downloaded as a zip of `manifest.json`, `signature.json` and `public_key.pem`, and verified off the box.

### 8.2 Manifest

Canonical form: `readiness_certificate.canonical` (sorted keys, compact separators, UTF-8). Numbers that are totals are written as decimal strings, never floats.

```
{
  "format": "meridian-evidence/1",
  "edition": "handover" | "landed",
  "pack_id", "supersedes": pack id or null,
  "tenant": {"id", "name"},
  "load": {"run_id", "export_id", "export_format", "filename", "wave_id", "wave", "stage",
           "exported_at", "exported_by", "approved_by", "approved_at"},
  "source": {"system_id", "version_id", "snapshot_manifest_sha256"},            # W1
  "target": {"system_id", "release", "config_basis"},
  "files": {"snapshot_sha256", "objects": [{"name", "sha256", "bytes"}]},        # the export snapshot digest and its parts
  "objects": [                                                                    # one per object, table and org unit
    {"module", "table", "org_unit", "records",
     "key_hash_total", "row_hash_total",
     "value_totals": [{"field", "type", "unit_field", "unit", "sum", "non_blank"}]}],
  "held_back": [{"module", "table", "records", "by_cause": {gap_type: n}}],
  "decisions": {"ledger_through_seq", "ledger_through_hash", "applied": n,
                "by_decision": {"accept": n, "fix_value": n, "reject": n, "waive": n},
                "applied_sha256", "first_seq", "last_seq"},
  "rules": {"rule_set", "versions_sha256", "count",
            "s4_load_rules_sha256", "load_predictors_sha256", "field_map_sha256", "value_map_sha256"},
  "shadow": {"predicted_fail", "predicted_provisional", "predicted_sha256"} or null,
  "engine_version",
  "built_at"
}
```

Edition `landed` adds:

```
  "landed": {"reconciliation_id", "target_version_id", "target_snapshot_manifest_sha256",
             "objects": [{"table", "org_unit", "expected", "found", "missing", "unexpected",
                          "key_hash_total_found", "value_totals_found": [...],
                          "expected_differences", "real_differences", "totals_agree": bool}],
             "accepted_by", "accepted_at",
             "shadow_match": {"match_rate", "precision", "recall", "tp", "fp", "fn", "tn"} or null}
```

The list of rule versions and the list of applied ledger ids are not inside the manifest (they can be long). Each is written as its own JSON Lines object beside the manifest (`rules.jsonl`, `decisions.jsonl`), included in the zip, and bound by its hash in the manifest.

### 8.3 Totals, exactly

Computed in DuckDB over the export snapshot's load side (`evidence_totals.py`), per target table and organisational unit (section 6.2; `(client)` when the table has none):

- **`records`**: row count.
- **`key_hash_total`**: SHA-256 hex of the concatenation, in ascending order, of the SHA-256 of each record's normalised key (`post_load.normalise_key` per key field, joined with U+001F). Independent of row order; the same on the target extract when the same records landed.
- **`row_hash_total`**: the same construction over every loaded field: for each row, SHA-256 of the U+001F-joined values in dictionary field order, each trimmed, null as empty. This proves the file content; it is not expected to equal a target figure, because the target converts values.
- **`value_totals`**: for each field of DDIC type `CURR` or `QUAN` in the table, the decimal sum (DuckDB `DECIMAL(38, decimals)`; a value that does not parse as a number is counted in `unparsed` and left out of the sum) and the count of non-blank values. When the table has exactly one field of type `CUKY` (for `CURR`) or `UNIT` (for `QUAN`), totals are given per value of that field and `unit_field` names it. With none or several, one total is given and `unit_field` is null: the manifest does not pretend a mixed-currency sum has a currency. The dictionary JSON carries no reference field per amount, which is why the rule is this plain.

`landed` computes `key_hash_total_found` and `value_totals_found` on the target extract restricted to the keys the load carried, with the same functions. `totals_agree` is true when counts and key hash totals are equal and every value total is equal after the DDIC decimals; a value total that differs is listed with both figures.

Personal data: the manifest holds counts, sums and hashes only. A sum over a personal amount field (`is_pii_field`) in a group of fewer than five records is withheld (`"sum": null, "withheld": true`) so a single salary cannot be read from a total.

### 8.4 Decisions applied and rule versions

- **Decisions applied**: the ledger rows whose value reached this load. `export.approved_fixes` already selects the approved remediation items the export applies; their ledger rows are found by `(source_table = 'remediation_items', source_id)`. Plus, for the records of the load, the `decision_current` rows with `reject` or `waive` (records loaded with a signed-off exception). `applied_sha256` is the SHA-256 of the sorted `ledger_seq:row_hash` lines. `ledger_through_seq` and `ledger_through_hash` are `ledger.head` at build time.
- **Rule versions**: through `evidence.rule_versions(session, tenant_id, version_id)`, the one function that reads the W2 rule id, version and snapshot columns of the run's findings. `versions_sha256` is the SHA-256 of the sorted `rule_id:version:rule_hash` lines. `rule_set` is `analysis_versions.metadata.rule_set` (W1).

### 8.5 Signing scheme

**Ed25519**, through `cryptography.hazmat.primitives.asymmetric.ed25519` (already locked; no new dependency).

Table **`signing_keys`** (migration 225): `id uuid pk`, `tenant_id`, `purpose text CHECK IN ('evidence')`, `algorithm text CHECK IN ('ed25519')`, `public_key bytea NOT NULL` (32 raw bytes), `fingerprint text NOT NULL` (SHA-256 hex of the raw public key), `private_key_enc bytea NOT NULL` (the 32-byte seed, encrypted with `api/utils/crypto.py`), `created_at`, `created_by_label`, `retired_at timestamptz NULL`. `UNIQUE (tenant_id, purpose) WHERE retired_at IS NULL`. A `BEFORE UPDATE OR DELETE` trigger allows only setting `retired_at` once, and a delete only under `app.snapshot_purge = 'on'` (tenant purge).

- The key is made on first use, per tenant, on the box. The private seed never leaves the database unencrypted and is never returned by any endpoint or written to a log.
- Message signed: the bytes `b"meridian-evidence/1\n"` followed by the 32 raw bytes of the manifest's SHA-256. The domain tag stops a signature being replayed as something else.
- Rotation: `POST /evidence/keys/rotate` retires the active key and makes a new one. Retired public keys stay, so old packs still verify. Each pack names its `key_id` and `fingerprint`.
- Public key export: PEM (`SubjectPublicKeyInfo`) and the fingerprint. The fingerprint is printed on the readiness certificate PDF and shown in the product, so a customer can record it somewhere Meridian cannot write.
- Honest limit, stated in the product help: the signature proves a pack was not changed after signing by anyone without the tenant's private key. A person with both the database owner role and the key-encryption key could sign a false pack. What limits that is the public record of the fingerprint, the audit chain entry made at signing time, and the nightly verification. A key held outside the box is open decision 4.

### 8.6 Tables and anchoring

Table **`evidence_packs`** (migration 225; write-once: a guard trigger refuses update and delete, except delete under `app.snapshot_purge = 'on'`)

| Column | Type | Notes |
|---|---|---|
| `id` | uuid pk | The `pack_id` of the manifest |
| `tenant_id` | uuid | |
| `edition` | text NOT NULL | `CHECK IN ('handover','landed')` |
| `run_id`, `export_id` | uuid NOT NULL | No foreign keys: the pack outlives a deleted run |
| `wave_id` | uuid NULL, `stage` text NULL | |
| `reconciliation_id` | uuid NULL | For `landed` |
| `supersedes` | uuid NULL | The `handover` pack, on a `landed` pack |
| `manifest` | jsonb NOT NULL | |
| `manifest_sha256` | text NOT NULL | |
| `signature` | bytea NOT NULL | 64 bytes |
| `key_id` | uuid NOT NULL, `key_fingerprint` text NOT NULL | |
| `ledger_through_seq` | bigint NULL, `ledger_through_hash` text NULL | |
| `audit_seq` | bigint NULL | The `chain_seq` of the anchoring audit row |
| `attachments` | jsonb NOT NULL DEFAULT '[]' | `[{name, object_key, sha256, bytes}]` for `rules.jsonl`, `decisions.jsonl` |
| `totals_agree` | boolean NULL | For `landed` |
| `built_by_label` | text NULL, `created_at` timestamptz NOT NULL | |

`UNIQUE (export_id, edition, reconciliation_id)` `NULLS NOT DISTINCT`: one `handover` pack per export, and one `landed` pack per reconciliation of it. Index `(tenant_id, wave_id, created_at DESC)`.

Table **`evidence_verifications`**: `id`, `tenant_id`, `pack_id`, `ok boolean`, `detail jsonb`, `checked_at`. Appended by the nightly task and by the verify endpoint.

Anchoring, in one transaction, in `evidence.seal`:

1. `ledger.anchor(session, tenant_id, actor)` (W1): pins the ledger head into `audit_log`.
2. `write_audit_row(session, tenant_id, actor, "evidence.sealed", "evidence_pack", pack_id, {"edition", "manifest_sha256", "signature" (hex), "key_fingerprint", "ledger_through_seq", "ledger_through_hash", "export_id"})`. The audit trigger chains it.
3. Read that row's `chain_seq` (by tenant, action and `entity_id = pack_id`) and insert the `evidence_packs` row with it as `audit_seq`. The pack row is write-once, so it is inserted last and complete.

A failure at any step rolls back all three.

So the pack names the ledger head, and the audit chain names the pack hash and the same ledger head. Changing a pack, or the ledger before its head, breaks one of the two.

`wave_certificates` gains `signature bytea NULL`, `key_id uuid NULL`, `key_fingerprint text NULL` (migration 225). `readiness_certificate` signs `content_sha256` with the same key under the domain tag `meridian-certificate/1\n` when it issues a certificate, and the PDF prints the fingerprint and the first 16 hex characters of the signature beside the hash it prints today.

### 8.7 Service modules

`api/services/evidence_totals.py` (new; pure over DuckDB views and the dictionary)

```python
def row_hash_total(con, view: str, fields: list[str], group: str | None) -> dict[str, tuple[int, str]]   # org unit -> (records, hash)
def key_hash_total(con, view: str, table: str, dictionary, group: str | None, keys: "pa.Table | None" = None) -> dict[str, str]
def value_totals(con, view: str, table: str, dictionary, group: str | None) -> dict[str, list[dict]]
def org_unit_column(table: str) -> tuple[str | None, str | None]                                  # field, kind from org_units.yaml
```

`api/services/signing.py` (new)

```python
def active_key(session, tenant_id: str, purpose: str = "evidence") -> dict        # creates on first use; never returns the seed
def sign(session, tenant_id: str, tag: bytes, digest: bytes) -> tuple[bytes, str, str]   # signature, key_id, fingerprint
def verify(public_key: bytes, tag: bytes, digest: bytes, signature: bytes) -> bool        # pure
def public_keys(session, tenant_id: str) -> list[dict]                            # id, fingerprint, pem, created_at, retired_at
def rotate(session, tenant_id: str, actor) -> dict
```

`api/services/evidence.py` (new)

```python
FORMAT = "meridian-evidence/1"
TAG = b"meridian-evidence/1\n"

def source_snapshot(session, tenant_id: str, version_id: str) -> str | None        # W1 manifest sha
def rule_versions(session, tenant_id: str, version_id: str) -> Iterator[dict]     # the W2 adapter
def decisions_applied(session, tenant_id: str, run, load_keys) -> Iterator[dict]
def build_handover(session, tenant_id: str, export_id: str) -> tuple[dict, list[tuple[str, bytes]]]   # manifest, attachments
def build_landed(session, tenant_id: str, export_id: str, reconciliation_id: str) -> tuple[dict, list[tuple[str, bytes]]]
def seal(session, tenant_id: str, manifest: dict, attachments, actor) -> dict     # section 8.6; returns the pack row
def verify_pack(session, tenant_id: str, pack_id: str) -> dict                    # recompute hash, check signature, audit row, ledger head, attachment hashes
def bundle(session, tenant_id: str, pack_id: str) -> bytes                        # the zip
def list_packs(session, tenant_id: str, *, wave_id=None, run_id=None, limit=50, after=None) -> list[dict]
```

`scripts/verify_evidence.py` (new; stdlib plus `cryptography`): `python verify_evidence.py pack.zip [--public-key key.pem]`. Recomputes the manifest hash from `manifest.json`, checks the signature with the key in the zip or the one given, checks each attachment hash, prints `OK` or the first failure and exits 0 or 1. It imports nothing from the application, so an auditor can read all of it.

Changes to existing modules:

| File | Change |
|---|---|
| `api/routes/migration.py` (`export_migration` only) | After the snapshot is written, `send_task("workers.tasks.evidence.build_pack", [tenant, export_id, "handover"])`. When `MERIDIAN_EVIDENCE_REQUIRED` is true the pack is built in the request and a failure returns 503 before the file is streamed. |
| `workers/tasks/run_reconciliation.py` | After a finished reconciliation, `send_task("workers.tasks.evidence.build_pack", [tenant, export_id, "landed", reconciliation_id])`. (Shared file with lane A; see section 15 for the single owner.) |
| `api/services/readiness_certificate.py`, `api/routes/wave_certificates.py` | Sign on issue; return the signature fields. |
| `api/services/migration/snapshot.py` | `KEEP` stays 3. A snapshot that an evidence pack names is not what proves the pack (the totals are in the manifest), so pruning stays as it is. `prune` writes the pruned export ids to the audit log so a pack whose files are gone says so on verification (`files: pruned`, not a failure). |

---

## 9. Endpoints

All under `/api/v1`, all with `Depends(licensed_module())`, tenant RLS set as the sibling routes do, Pydantic response models, no stack traces. Lists are cursor paged (`limit` default 50, maximum 500).

### 9.1 Shadow load (`api/routes/shadow_load.py`, lane A)

| Method and path | Permission | Request | Response |
|---|---|---|---|
| `GET /migration/runs/{run_id}/shadow` | `view` | | `{run_id, config_basis, records, predicted_fail, predicted_provisional, not_evaluated: [{predictor, reason, table}], match: Match or null, created_at}`. 404 when the run has no shadow run |
| `GET /migration/runs/{run_id}/shadow/groups` | `view` | `module`, `predictor`, `org_unit` | `{items: [{module, predictor, family, words, target_table, target_field, field_text, org_unit, severity, basis, provisional, records, expected_message: {class, number, text, support} or null, measured_precision, samples}]}` |
| `GET /migration/runs/{run_id}/shadow/records` | `view`, object scope | `predictor` (required), `target_field`, `limit`, `after` | `{items: [{record_key, source_table, target_table, target_field, org_unit, severity, basis}], next}` |
| `POST /migration/runs/{run_id}/load-logs` | `export` | multipart: `file`, `column_map` (JSON, optional when a remembered map fits), `export_id`, `target_table` | 202 `{id, job_id}`. 400 unknown file type or unmapped key, 413 over the size limit, 409 the run has no export |
| `GET /migration/runs/{run_id}/load-logs` | `view` | | `{items: [LoadLog]}` |
| `POST /migration/load-logs/preview` | `export` | multipart: `file` | `{headers, sample_rows (5, values masked for personal headers), suggested_map, remembered: bool}` |
| `DELETE /migration/load-logs/{id}` | `export` | | 204; removes the row and its Parquet; audited |
| `POST /migration/runs/{run_id}/shadow/compare` | `analyse` | `{export_id: uuid or null}` | 202 `{job_id}`. 409 with no log and no finished reconciliation |
| `GET /migration/runs/{run_id}/shadow/matches` | `view` | | `{items: [Match]}` newest first |
| `GET /migration/shadow/predictors` | `view` | `target_system_id` | `{items: [{id, family, words, severity, scope, predicted, confirmed, precision, provisional: bool}]}` |
| `GET /migration/shadow/learned` | `view` | `target_system_id`, `status` | `{items: [{id, target_table, target_field, field_text, value, msg_class, msg_no, msg_text, support, contradicted, status, updated_at}]}` (`value` null for a personal field) |
| `POST /migration/shadow/learned/{id}/dismiss` | `manage_rules` | `{note}` | The rule; audited |

`Match`: `id`, `stage`, `scope_records`, `tp`, `fp`, `fn`, `tn`, `match_rate`, `precision`, `recall`, `successes` (`measured` or `inferred`), `by_predictor`, `by_message`, `unpredicted`, `unresolved_keys`, `held_back_predicted`, `learned: {message_maps, rules_added, rules_withdrawn}`, `created_at`.

`GET /migration/runs/{run_id}/load-simulation` (existing, `api/routes/migration.py`) keeps its shape and gains the optional fields of section 5.8.

### 9.2 Readiness forecast (`api/routes/readiness_forecast.py`, lane B)

| Method and path | Permission | Request | Response |
|---|---|---|---|
| `GET /migration/waves/{wave_id}/readiness` | `view` | `dimension=object|org_unit|process`, `module` | `{taken_on, wave: {id, name, stage, min_readiness}, deadline: {stage, date} or null, items: [{ref, label, module, records, ready, score, open_rule, open_decision, open_load, forecast: Forecast or null}], total: {...}}` (`forecast` on object rows only) |
| `GET /migration/waves/{wave_id}/readiness/history` | `view` | `module`, `days` | `{items: [{taken_on, score, open_rule, open_decision, open_load, exit_p50}]}` |
| `POST /migration/waves/{wave_id}/readiness/refresh` | `analyse` | | 202 `{job_id}` |
| `GET /migration/waves/{wave_id}/stage-plan` | `view` | | `{items: [{stage, planned_start, planned_end, posting_date, parallel_loads, note, actual_start, actual_end}]}` (actuals from `wave_stage_events`) |
| `PUT /migration/waves/{wave_id}/stage-plan/{stage}` | `manage_settings` | `{planned_start, planned_end, posting_date, parallel_loads, note}` | The row. 422 when end is not after start; audited |
| `GET /insights/readiness-forecast` | `view` | | `{waves: [{wave_id, name, stage, deadline, status, exit_p50, missing: [{module, label, status, exit_p50}]}]}` (every wave, objects that will miss or do not converge) |

`Forecast`: `status`, `exit_p50`, `exit_early`, `exit_late`, `deadline`, `deadline_stage`, `required_per_week`, `confidence`, `by_class: {rule|decision|load: {remaining, closed_per_week, arrived_per_week, net_per_week, weeks}}`, `reasons: [str]`.

### 9.3 Cutover (`api/routes/cutover.py`, lane C)

| Method and path | Permission | Request | Response |
|---|---|---|---|
| `GET /migration/waves/{wave_id}/cutover/steps` | `view` | | `{items: [Step], stages: [{stage, actual_start, actual_end, steps_timed}]}` |
| `POST /migration/waves/{wave_id}/cutover/seed` | `manage_settings` | | `{added}` |
| `POST /migration/waves/{wave_id}/cutover/steps` | `manage_settings` | `{name, kind, module, owner_label, depends_on, fixed_minutes, scales_with, in_window, seq}` | `Step`. 422 on a cycle (`{detail, cycle: [name]}`) or a foreign predecessor |
| `PATCH /migration/cutover/steps/{step_id}` | `manage_settings` | Any of the above | `Step` |
| `DELETE /migration/cutover/steps/{step_id}` | `manage_settings` | | 204 (sets `removed_at`); 409 when another step depends on it |
| `POST /migration/cutover/steps/{step_id}/timings` | `apply` | `{stage, started_at, finished_at, ok, note}` | The timing. 422 when finish is before start |
| `POST /migration/waves/{wave_id}/cutover/capture` | `analyse` | `{stage}` | 202 `{job_id}` |
| `GET /migration/waves/{wave_id}/cutover/simulation` | `view` | | The newest stored `Simulation`, or 404 |
| `POST /migration/waves/{wave_id}/cutover/simulate` | `view` (`manage_settings` when `save`) | `{overrides: {durations: {step_id: seconds}, parallel_loads: int, exclude: [step_id]}, save: bool}` | `Simulation` |
| `GET /migration/waves/{wave_id}/cutover/runbook.{fmt}` | `export` | `fmt=xlsx|pdf` | The runbook through `report_history` (kind `cutover_runbook`) |

`Step`: `id`, `seq`, `name`, `kind`, `module`, `owner_label`, `depends_on`, `auto`, `fixed_minutes`, `scales_with`, `in_window`, `timings: [{stage, started_at, finished_at, seconds, records, ok, source}]`.

`Simulation`: `id` or null, `verdict`, `window_seconds`, `duration_p50`, `duration_low`, `duration_high`, `gap_p50`, `gap_high`, `basis_stage`, `critical_path: [step_id]`, `steps: [{step_id, name, kind, module, p50, low, high, basis, confidence, start_offset, end_offset, slack, critical}]`, `preparation: [...]`, `biggest: [{step_id, name, p50, share}]`, `missing: [{step_id, name}]`, `volume`, `created_at`.

### 9.4 Evidence (`api/routes/evidence.py`, lane D)

| Method and path | Permission | Request | Response |
|---|---|---|---|
| `GET /evidence/packs` | `view` | `wave_id`, `run_id`, `limit`, `after` | `{items: [PackSummary], next}` |
| `GET /evidence/packs/{id}` | `view` | | `{...PackSummary, manifest, attachments: [{name, sha256, bytes}]}` |
| `GET /evidence/packs/{id}/download` | `export` | | `application/zip`; audited as `evidence.download` |
| `POST /evidence/packs/{id}/verify` | `view` | | `{ok, checks: [{name, ok, detail}]}` with checks `manifest_hash`, `signature`, `audit_anchor`, `ledger_head`, `attachments`, `files` |
| `POST /migration/exports/{export_id}/evidence` | `export` | `{edition}` | 202 `{job_id}`; rebuilds nothing that exists (409 with the existing id) |
| `GET /evidence/keys` | `view` | | `{items: [{id, fingerprint, algorithm, created_at, retired_at, active}]}` |
| `GET /evidence/keys/{id}/public.pem` | `view` | | `application/x-pem-file` |
| `POST /evidence/keys/rotate` | `manage_settings` | | The new key; audited as `evidence.key_rotated` |

`PackSummary`: `id`, `edition`, `run_id`, `export_id`, `wave_id`, `wave`, `stage`, `filename`, `records`, `objects`, `manifest_sha256`, `key_fingerprint`, `signature` (hex), `ledger_through_seq`, `totals_agree`, `last_verified: {at, ok} or null`, `supersedes`, `created_at`.

---

## 10. Celery tasks

All: `bind=True`, `soft_time_limit` and `time_limit`, idempotent, `workers.db.get_sync_engine()`, tenant set before any query. Beat entries in `workers/scheduler.py`. Cross-lane calls use `celery_app.send_task(<name>, args=[...])`, never an import.

| Task name | File | Runs when | Limits (soft, hard) |
|---|---|---|---|
| `workers.tasks.shadow_load.ingest_log(tenant_id, log_id)` | `workers/tasks/shadow_load.py` | `POST .../load-logs`; then sends `compare_run` | 30 min, 35 min |
| `workers.tasks.shadow_load.compare_run(tenant_id, run_id, export_id=None)` | same | After a log is parsed, after a reconciliation finishes, and `POST .../shadow/compare`; runs `learn` when the flag is on | 30 min, 35 min |
| `workers.tasks.readiness_forecast.snapshot_wave(tenant_id, wave_id)` | `workers/tasks/readiness_forecast.py` | `POST .../readiness/refresh`; sent by name at the end of `run_migration` for a run with a wave, and at the end of `compare_run` | 20 min, 25 min |
| `workers.tasks.readiness_forecast.nightly()` | same | Beat, daily 02:10 UTC. Every tenant, every wave not signed off; prunes snapshots older than 400 days | 2 h, 2 h 10 min |
| `workers.tasks.cutover.capture_stage(tenant_id, wave_id, stage)` | `workers/tasks/cutover.py` | `POST .../cutover/capture`; sent by name at the end of `run_reconciliation` and `compare_run` for the run's stage | 10 min, 12 min |
| `workers.tasks.cutover.nightly()` | same | Beat, daily 02:40 UTC. Capture the current stage of each wave that has steps, then store a simulation | 30 min, 35 min |
| `workers.tasks.evidence.build_pack(tenant_id, export_id, edition, reconciliation_id=None)` | `workers/tasks/evidence.py` | Section 8.7 | 30 min, 35 min |
| `workers.tasks.evidence.verify_nightly()` | same | Beat, daily 03:10 UTC. Verify every pack made in the last 30 days and a rotating tenth of older ones; a failure notifies the tenant's administrators | 30 min, 35 min |

The shadow prediction itself is not a task: it runs inside `run_migration`, which keeps its 30 minute limit (budget in section 12).

---

## 11. Frontend

Every user-visible string goes through `lib/v2/i18n` with English, German and Japanese entries. No new top-level route: each feature sits in the load journey where its question is asked. Fixtures in `lib/api/v2/fixtures` for every read. Tokens only; no raw colour, no middle dot.

### 11.1 API client and fixtures

`frontend/lib/api/v2/shadow-load.ts`, `readiness-forecast.ts`, `cutover.ts`, `evidence.ts` (typed wrappers for section 9), each with a fixture file and a test. Hooks added to `frontend/ui/screens/load/hooks.ts`.

### 11.2 Shadow load

**Where:** the existing "Load simulation" tab of the run page (`frontend/ui/screens/load/MigrationRun.tsx`, tab id `sim`), which today renders the Migration Cockpit style report. No new tab.

New component `frontend/ui/screens/load/ShadowLoad.tsx`, rendered at the top of that tab:

- **Summary row** (`StatTile` x4): records judged, predicted to fail, provisional, match rate of the newest comparison (or "Not compared yet").
- **Predicted errors** (`DataTable`): cause in words, field (`FieldChip`), organisational unit, records, expected message (class and number in Geist Mono, text beside it, or "Not learned yet"), measured precision, basis badge (`Live configuration`, `Standard baseline`, `Learned`). Row opens a sheet listing the records, each linking to its record page.
- **Not evaluated** (collapsed list): predictor, the table that could not be read, and what to do ("Connect the target system and sync its configuration").
- **After the mock** card: `ImportDialog` to upload a load log (preview, column mapping with the remembered map prefilled), the list of logs, and the comparison: the four counts as a two-by-two table, match rate, precision, recall, then "Failures we did not predict" grouped by message with sample records, then "What was learned" (message mappings and learned rules, each rule with a Dismiss action for people who may manage rules).

States:

| State | What is shown |
|---|---|
| Loading | `Skeleton` through the existing `Gate` |
| Error | `ErrorState` with Try again |
| Run has no shadow run (made before Wave 4, or flag off) | `EmptyState`: "This run has no load prediction. Run the analysis again to get one." with the Run again action the page already has |
| No predicted error | `EmptyState` tone good: "No record is predicted to fail." plus the count judged and the basis, so an empty list on the baseline is not read as proof |
| Baseline only | A notice above the table: "The target system is not connected. These predictions use the SAP standard and are provisional." |
| No comparison yet | The "After the mock" card shows the upload action and one line on what a log needs |
| Log parsed, keys unresolved | The count and the first keys, with "Check the key columns in the mapping" |
| Comparison with inferred successes | A line under the match rate: "Successes are inferred from the error log. Reconcile against the target for a measured rate." |

The existing report below stays; its groups gain the predictor and expected message columns.

### 11.3 Readiness forecast

**Where 1:** the wave page (`frontend/ui/screens/load/Wave.tsx`). The "Objects" card gains columns Readiness, Open (rule, decision, load as three small counts), Exit date and Status badge. A segmented control on the card switches the rows between Object, Organisational unit and Process. The "Readiness trend" card gains the exit date line: the forecast date per day from `readiness/history`, with the next stage's deadline drawn as a rule, so a date that keeps moving out is visible. Clicking a status opens `frontend/ui/screens/load/ForecastSheet.tsx`: per class remaining, closed and arrived per week, the rate needed, and the reasons in words.

**Where 2:** the waves list (`Waves.tsx`): one badge per wave, "2 objects will miss Mock 2", linking to the wave.

**Where 3:** `frontend/ui/screens/insights/Forecast.tsx`: a card "Objects that will miss the next mock" from `GET /insights/readiness-forecast`, above "Early warnings".

**Where 4:** `frontend/ui/screens/load/Plan.tsx` gains the stage plan editor (`StagePlan.tsx`): one row per stage with planned start, planned end, posting date, parallel loads, and the actual dates once the stage was entered. Native date and time inputs.

States: loading and error through `Gate`. No snapshot yet: "No readiness snapshot yet" with a Refresh action. `no_history`: the date cell reads "No throughput measured yet" with the hint "Appears after the first week of decisions". `not_converging`: badge tone bad, "More work is arriving than is being closed". `no_deadline`: dates shown, and a hint linking to the stage plan, "Plan the next mock to see who will miss it".

### 11.4 Cutover simulation

**Where:** the Go-live step (`frontend/ui/screens/load/GoLive.tsx`, route `/load/go-live`), which today holds the gate and the certificates. It becomes two `Tabs`: "Gate and certificate" (today's content) and "Cutover runbook" (`frontend/ui/screens/load/Cutover.tsx`).

- **Verdict strip:** predicted duration (P50, with low and high), the window, the gap, and the verdict badge (`Fits`, `Tight`, `Over`, `No window planned`, `Incomplete`).
- **Runbook** (`DataTable`, critical rows marked): step, object, owner, predicted duration with band, start and end offset, slack, basis (`Measured in Mock 2`, `Planned, not measured`), one column per stage with the measured duration. Row actions: edit, enter a timing, remove.
- **Timeline:** a horizontal bar per step on the window (kit `BarList` extended with an offset, or a plain token-styled SVG), critical path in the accent tone, the window end as a rule.
- **Where an hour could be won:** the three largest critical steps with their share.
- **Try a change** sheet: change parallel loads, a step's duration, or leave a step out; the result replaces the strip and timeline until closed; Save stores it.
- Export menu: runbook as workbook or PDF.

States: no steps: `EmptyState` "No runbook yet" with "Build from the load order" (seed). Steps but no timing: every duration reads "Not rehearsed" and the verdict is `Incomplete` with the missing steps listed. No window: verdict `No window planned` with a link to the stage plan. Cycle on save: the field error names the steps in the cycle.

### 11.5 Evidence pack

**Where 1:** the "Load files" tab of the run page (`MigrationRun.tsx`, tab id `files`). Each load file row gains an Evidence column: `Signed` (with the first 8 characters of the hash), `Landed and agreed`, `Landed with differences`, `Building`, `Not built`. Opening it shows `frontend/ui/screens/load/EvidenceSheet.tsx`: counts and totals per object and organisational unit (and, for `landed`, the target figures beside them with disagreements marked), decisions applied by kind, rule set and count, the ledger position, the key fingerprint, the hash and signature in Geist Mono with copy buttons, Verify now (shows each check), and Download.

**Where 2:** the "Gate and certificate" tab of Go-live: under the certificates, "Evidence for this wave": the packs of the wave's exports by stage, and the active key's fingerprint with Download public key.

**Where 3:** Admin (`frontend/ui/screens/admin`): a "Signing key" row in the existing security section: fingerprint, created, Rotate (with `Confirm`: "Packs signed before the rotation still verify with the retired key").

States: loading and error through `Gate`. No pack because the flag is off: the column is absent. Pack failed to build: `Not built` with the reason and Build now. Verification failed: `ErrorState` naming the failed check, and nothing else in the sheet is shown as trusted. Files pruned: "The load file copy is no longer kept. The pack still verifies."

### 11.6 Documentation owned by the frontend lane

`frontend/docs/guide/migration.md`, `waves.md` (shadow load, readiness forecast, stage plan, cutover runbook, evidence pack, including the stated limit of the signature); `docs/journeys/migration-wave.md`; help index rebuilt (`npm run help:index`). No new route, so the route-to-chapter test needs no new mapping.

---

## 12. Performance budget

Measured on the reference box (worker 8 GiB, concurrency 4, DuckDB limits as Wave 1). Each has a test that fails over budget.

| Operation | Size | Budget |
|---|---|---|
| Shadow sink overhead inside `run_migration` | 2,000,000 source records, 3,000,000 prediction rows | Adds at most 10% to the run's wall time and at most 300 MB peak memory (Arrow buffers flushed per 100,000 rows) |
| New predictors (number range, field status group, period, reference, learned) | 2,000,000 load records, 5,000 learned rules | 60 s in total |
| `write_predicted` | 3,000,000 rows | 20 s |
| `GET .../shadow/groups` | Any | 300 ms (reads Postgres only) |
| `GET .../shadow/records` page | 3,000,000 rows | 2 s |
| `ingest_log` | 1,000,000 lines, 150 MB CSV | 120 s, 1 GB peak |
| `compare_run` with `learn` | 2,000,000 load records, 200,000 failures, 60 mined fields | 180 s |
| `snapshot_wave` | 20 objects, 5,000,000 anchor records, 400,000 open items | 120 s |
| `GET .../readiness` | Any | 300 ms (reads the snapshot tables) |
| `cutover.schedule` | 500 steps | 50 ms |
| `POST .../cutover/simulate` | 500 steps | 500 ms |
| `build_pack` handover | 5,000,000 rows over 40 tables, 200 organisational units | 300 s, DuckDB spill allowed |
| `sign`, `verify` | One pack | 5 ms |
| `verify_pack` | One pack with two attachments of 50 MB | 5 s |
| `GET /evidence/packs/{id}` | Any | 200 ms |

`run_migration` keeps `soft_time_limit=1800`. If the sink pushes a 2,000,000 record run past 25 minutes on the reference box, the lane moves `shadow_load.record` to its own task sent at the end of the run; it does not raise the limit.

---

## 13. Acceptance tests

Postgres tests use the fixture pattern of `tests/test_post_load.py` and the round-trip migration test. Names are the files the lanes add.

### Spine

- `tests/test_migration_222_225_pg.py`: upgrade and downgrade of each migration; RLS on every new table (a second tenant reads nothing); `migration_runs.stage` is stamped from the wave on insert and left NULL without a wave; a stage change writes one `wave_stage_events` row; `evidence_packs` refuses update and delete; `signing_keys` allows only setting `retired_at`.
- `tests/test_org_units_dictionary.py`: every table and field of `org_units.yaml` exists in the dictionary.
- `tests/test_load_predictors_catalogue.py`: ids unique and append-only against the committed snapshot of ids; every `from_gap` is a gap type `engine.py` emits; every `from_rule` is an id of `s4_load_rules.yaml`; every table in `reads` exists in the dictionary.

### Lane A (shadow load)

- `tests/test_shadow_predictors.py`: number range, each of `SL-NR-EXT`, `SL-NR-NONE`, `SL-NR-FULL`, `SL-NR-INT` on a hand-built `NRIV` and group table; an `nr_object` absent from `NRIV` gives `not_evaluated` and no prediction; `SL-FS-GRP` on `T001`, `T004F`, `SKB1`; `SL-PERIOD` open, closed, and no posting date; `SL-REF` when the parent is blocked and absent from the target, and no prediction when the parent is already in the target.
- `tests/test_shadow_sink.py`: 120,000 failing records of one gap give 120,000 prediction rows while `migration_gap_findings` stays at the cap; `analyze` with `shadow=None` returns exactly what it returned before (golden comparison against `tests/test_s4_load_sim.py` fixtures).
- `tests/test_shadow_load_pg.py`: a run writes `load_shadow_runs`, grouped rows equal a count of the Parquet; a baseline run marks every config-based group provisional; the Parquet holds no column of values.
- `tests/test_load_log_ingest_pg.py`: CSV, XLSX and tab text; a formula cell is neutralised; keys `000123` and `123` resolve to the same record; an unresolved key is counted and excluded; a remembered column map is applied to a second file with the same headers; a file over the limit is refused with 413.
- `tests/test_shadow_compare_pg.py`: a constructed load with known tp, fp, fn, tn gives exactly those counts, match rate, precision and recall; with only an error log and no reconciliation `successes` is `inferred`; with a reconciliation, a `missing` record with no message is an actual failure.
- `tests/test_shadow_learn_pg.py`: 8 failures that all carry `LFB1.ZTERM = 'Z099'` with one message and no loaded record carrying it create one active learned rule; 4 failures create none; the next run predicts `SL-LRN` for a record with that value; a later load in which a record with the value loads withdraws the rule; a personal field's rule stores no `value_shown`; the message map shows the message for a predictor after confirmed failures and not when its share is under one half.
- `tests/test_shadow_precision_pg.py`: a predictor measured at 0.4 over 60 records is provisional in the next run and returns when its precision recovers.
- `tests/test_shadow_erasure_pg.py`: a subject erasure removes the subject's keys from `predicted.parquet` and every `actual` file; deleting the run removes the prefix.
- `tests/test_shadow_route_pg.py`: permissions, paging, 404 with the flag off, object scope on the records list.
- `tests/test_shadow_perf.py`: section 12 rows for the sink, predictors and compare.

### Lane B (readiness forecast)

- `tests/test_insights_readiness.py` (extended): `readiness_score` including the 99.99 rule; `forecast_status` for every row of the status table.
- `tests/test_run_prediction.py` (extended): `predict_throughput` with a steady net, with arrivals above closures (no date, `not_converging`), with one week (band from min and max), with four weeks (quartiles), with no closure.
- `tests/test_readiness_forecast_pg.py`: a record with an open critical issue, one with an open decision review, one with a blocking prediction and one with all three count once each in the object's not-ready total; a signed-off issue is ready; a provisional prediction is ready; a `KNB1` issue counts against its `KNA1` record and under the right company code; a `MARA` record with two plants appears under both plants; the process row pools its objects and names the weakest.
- Same file: ledger rows with `origin = 'carry'` or `'backfill'` are not throughput; the exit date for 400 remaining at a net of 100 per week is four weeks out; an object whose P50 is after the next mock's start less the freeze days is `will_miss`; with no future stage planned the status is `no_deadline` and dates are present.
- `tests/test_stage_plan_pg.py`: put, read, actual dates from stage events, end before start refused.
- `tests/test_readiness_snapshot_pg.py`: two snapshots on one day leave one set of rows; pruning removes rows older than 400 days.
- `tests/test_readiness_certificate_pg.py` (extended): the certificate carries readiness, forecast and shadow figures per object and a signature that verifies with the tenant's public key.
- `tests/test_readiness_forecast_route_pg.py`: shapes, permissions, the insights list returns only objects that will miss or do not converge.

### Lane C (cutover simulation)

- `tests/test_cutover_schedule.py` (pure): a chain; a diamond (critical path is the longer branch, the shorter has that slack); a tie broken by `seq`; `parallel_loads = 1` serialises four independent loads; `parallel_loads = 2` halves them; a cycle is refused with its steps named; preparation steps are kept out of the window duration.
- `tests/test_cutover_durations.py`: records-scaled step rescaled to the cutover volume; fixed step median and band; a failed rehearsal left out and counted; no rehearsal uses `fixed_minutes`; neither gives `incomplete`.
- `tests/test_cutover_capture_pg.py`: a mock1 run, export, log and reconciliation give timed steps for mock1 and none for mock2; capture twice adds nothing; a run with a NULL stage is not attributed.
- `tests/test_cutover_seed_pg.py`: a wave of customer, G/L and open items seeds steps in load plan order with the required edge as a predecessor; seeding again adds nothing and keeps a manual step.
- `tests/test_cutover_simulate_pg.py`: verdicts `fits`, `tight`, `over`, `no_window`; an override is not stored unless `save`; the three biggest critical steps and their shares.
- `tests/test_cutover_route_pg.py`: permissions, 422 and 409 cases, the runbook export is in the report history.

### Lane D (evidence pack)

- `tests/test_signing.py`: sign and verify; a changed digest, tag or signature fails; the private seed is not in any return value or log record (captured log scan); rotation keeps the old key verifying.
- `tests/test_evidence_totals.py`: `key_hash_total` and `row_hash_total` are equal for the same rows in a different order and differ when one value changes; `value_totals` per currency when the table has one `CUKY` field, ungrouped with `unit_field` null when it has two; an unparsable amount is counted and left out; a personal amount in a group of three is withheld; a decimal sum of 1,000,000 rows of 0.01 is exactly 10000.00.
- `tests/test_evidence_pack_pg.py`: a handover pack for a two-object export has counts equal to the load file, names the ledger head, the applied decisions (two approved fixes and one waived record give `applied = 3`) and the rule versions; the manifest hash is stable across two builds of the same inputs apart from `pack_id` and `built_at`; the audit row `evidence.sealed` carries the hash and the audit chain still verifies; the pack row refuses an update.
- `tests/test_evidence_landed_pg.py`: all records landed gives `totals_agree = true` and equal key hash totals; one missing record gives false with the figures on both sides; a target value padded by ALPHA conversion does not break the key hash total.
- `tests/test_evidence_verify_pg.py`: `verify_pack` passes; changing the stored manifest directly in the database (as owner, bypassing the guard) fails `manifest_hash`; changing a ledger row before the named head fails `ledger_head`; a pruned file copy reports `files: pruned` and stays ok.
- `tests/test_verify_evidence_script.py`: the script accepts a downloaded zip, rejects one with an edited manifest, and imports no application module.
- `tests/test_evidence_route_pg.py`: permissions, download is audited, rotate is audited, the PEM parses.
- `tests/test_evidence_perf.py`: section 12 rows for `build_pack` and `verify_pack`.

### Lane E (frontend)

- Component tests beside each new file (`ShadowLoad.test.tsx`, `ForecastSheet.test.tsx`, `StagePlan.test.tsx`, `Cutover.test.tsx`, `EvidenceSheet.test.tsx`) covering every state listed in section 11.
- `frontend/e2e/programme.spec.ts` on fixtures: open a run, read the predicted errors, upload a log, see the match rate; open the wave, switch to organisational units, open a forecast; open Go-live, build the runbook, try a change; open a load file's evidence and verify it.
- `npm run lint:tokens`, `node scripts/i18n-extract.mjs` (0 untranslated, 0 missing, 0 gaps), the middle dot test and the help route test stay green.

---

## 14. Back-fill and rollback

### 14.1 Back-fill

- Shadow load: none. A run made before Wave 4 has no prediction; the screen says so and offers Run again.
- Stage: `migration_runs.stage` stays NULL for old runs. `wave_stage_events` starts empty; the first row per wave is written by the migration as `(NULL -> current stage, now())` so the current stage has a start.
- Readiness: the first snapshot is taken by the nightly task or by Refresh. Throughput reads the ledger back to its first row, so a tenant with Wave 1 history has a forecast on day one.
- Evidence: no pack is made for an export older than the upgrade unless asked (`POST /migration/exports/{id}/evidence`), and then only while its snapshot copy is kept. A back-built pack carries `"built_late": true` and the real build time.

### 14.2 Rollback

| Step | Effect |
|---|---|
| Set a feature's flag to `false` | Its tasks return `disabled`, its endpoints return 404, its screens hide. Nothing else changes: no existing behaviour depends on Wave 4 data. |
| `MERIDIAN_SHADOW_LOAD=false` | `run_migration` creates no sink; `analyze` and `simulate` run exactly as before. |
| `MERIDIAN_EVIDENCE_REQUIRED=false` (the default) | An export never waits on or fails because of a pack. |
| `ALTER TABLE migration_runs DISABLE TRIGGER migration_runs_stage`; the same for the stage event trigger | Stops stage stamping without a deploy. |
| Downgrade 225, 224, 223, 222 in that order | Drops the new tables, the three `wave_certificates` columns and `migration_runs.stage`. Signed packs and the signing key are lost by the downgrade of 233: export the packs first (`GET /evidence/packs/{id}/download`). The audit rows `evidence.sealed` stay in the audit chain. |
| Storage | `migration-shadow/` objects and pack attachments under `evidence/<tenant>/` are not removed by a downgrade. `scripts/` gains no cleaner; the prefixes are removed by tenant purge as today. |

The migrations add no constraint to an existing table other than the nullable columns and two triggers, so the downgrade cannot fail on data.

---

## 15. Build lanes

One short serial step, then four backend lanes and one frontend lane in separate worktrees. File ownership is disjoint. A lane that needs a change in a file it does not own stops and reports it.

### 15.1 Step 0: spine (one agent, merges first)

Owns:

- `api/config.py`, `.env.example`
- `db/migrations/versions/222_shadow_load.py`, `223_readiness_forecast.py`, `224_cutover.py`, `225_evidence.py` (222 revises 221, the head W3 integration leaves)
- `db/schema.py` (models for the new tables and columns)
- `api/main.py` (register `shadow_load`, `readiness_forecast`, `cutover`, `evidence` routers)
- `workers/celery_app.py`, `workers/scheduler.py` (task imports and the three beat entries)
- `sap/dictionaries/migration/org_units.yaml`, `sap/dictionaries/migration/load_predictors.yaml` (ids and metadata complete; lane A fills nothing in the file later, it only implements)
- `sap/spro_tables.py` (the five added configuration tables)
- `api/routes/migration.py`: the two edits of this wave, both small and both here so no lane touches the file: the `send_task` after the export snapshot (section 8.7), and the shadow prefix in `delete_run`. Also the optional fields on `LoadSimulationOut`.
- `workers/tasks/run_reconciliation.py`: the three `send_task` calls after a finished reconciliation (store reconciliation log and compare, capture stage, build landed pack) and the `keys_out` argument passed to `reconcile`.
- Interface stubs with the exact signatures of this document and bodies that raise `NotImplementedError` (routers empty, tasks return `{"status": "disabled"}`): every new service, route and task file named in sections 5 to 10.
- `tests/test_migration_222_225_pg.py`, `tests/test_org_units_dictionary.py`, `tests/test_load_predictors_catalogue.py`
- `CLAUDE.md` (migration head and counts)

After the spine merges, the stub files belong to the lanes below.

### 15.2 Lanes

**Lane A: shadow load** (feature 1)

- `api/services/migration/shadow_predictors.py`, `shadow_store.py`, `shadow_load.py`
- `api/services/migration/engine.py`, `load_sim.py`, `load_simulation.py`, `post_load.py`
- `workers/tasks/run_migration.py`
- `api/routes/shadow_load.py`, `api/routes/staging_load.py`, `workers/tasks/shadow_load.py`
- `api/services/subject_requests.py`, `api/services/purge.py` (the shadow prefix only)
- Lane A tests of section 13

Calls out by name only: `send_task("workers.tasks.readiness_forecast.snapshot_wave", ...)`, `send_task("workers.tasks.cutover.capture_stage", ...)`.

**Lane B: readiness forecast** (feature 16)

- `api/services/insights_readiness.py`, `api/services/run_prediction.py`, `api/services/readiness_forecast.py`
- `api/services/readiness_certificate.py`, `api/routes/wave_certificates.py`, and the certificate's report template (the fingerprint and signature lines)
- `api/services/migration/cockpit.py`
- `api/routes/readiness_forecast.py`, `workers/tasks/readiness_forecast.py`
- Lane B tests of section 13

Reads lane A's `predicted.parquet` through `shadow_store.predicted_view` (spine signature); unit tests use a hand-written Parquet until lane A merges. Calls lane D's `signing.sign` through the spine signature for the certificate signature; that one test runs for real after lane D merges.

**Lane C: cutover simulation** (feature 17)

- `api/services/cutover.py`, `api/routes/cutover.py`, `workers/tasks/cutover.py`
- `api/services/pdf_reports.py` and the report template for the runbook (the new kind only)
- Lane C tests of section 13

Reads `load_logs` (lane A's table, created by the spine) and existing tables only. Depends on no other lane's code.

**Lane D: evidence pack** (feature 18)

- `api/services/signing.py`, `api/services/evidence.py`, `api/services/evidence_totals.py`
- `api/routes/evidence.py`, `workers/tasks/evidence.py`
- `api/services/migration/snapshot.py` (the audit line in `prune` only)
- `scripts/verify_evidence.py`
- Lane D tests of section 13

Reads lane A's `load_shadow_runs` and `load_shadow_matches` rows when present (null otherwise). Depends on W1 `ledger` and W2 columns through its two adapters.

**Lane E: frontend** (section 11)

- Everything under `frontend/` named in section 11
- `docs/journeys/migration-wave.md`

Builds on fixtures against the shapes of section 9 and needs no backend lane to be finished.

Four lanes run in parallel after the spine (A, B, C, D); E runs alongside them.

### 15.3 Merge order

1. Spine
2. Lane A (others read its tables and Parquet)
3. Lane D (lane B's certificate signature needs `signing`)
4. Lane B (rebased on A and D; its full test set must pass on the rebased branch)
5. Lane C (independent; any time after the spine)
6. Lane E (last, so its e2e run sees the real shapes)

Only the spine adds migrations. A lane that finds it needs a schema change reports it; the change is added as 226 after the lanes that are ready have merged.

After the last merge, on the first customer box: connect the target and sync its configuration, run one analysis (first shadow run), plan the stages of the live wave, seed its runbook, and record the signing key fingerprint outside the box.

---

## 16. Open decisions, and the choice made

| # | Question | Choices | Choice made in this specification |
|---|---|---|---|
| 1 | Where do SAP message classes and numbers come from? `T100` and `BAPIRET2` are not in `sap/dictionaries`. | (a) Learn them only from real logs; ship none. (b) Add `T100` and `BAPIRET2` to the dictionary from a live DDIC read and read message texts from the connected target. (c) Ship a hand-written table of expected message numbers per predictor. | (a) now, with (b) as a follow-on the lane may take once the dictionary entries are generated from a system. (c) is rejected: a message number typed from memory is an invented fact. Effect: the first mock shows causes in words with "Not learned yet" for the message; from the second mock the messages are there. |
| 2 | Field status per transaction, and decoding G/L field status strings (`T004F`). The tables that hold them are not in the dictionary. | (a) Leave out; rely on group-level status and learned rules. (b) Add the tables to the dictionary and the resolver. | (a). `SL-FS-GRP` checks only that the group exists for the company code's variant. (b) needs a system to generate the dictionary entries from and is its own piece of work. |
| 3 | Number range object names (`KREDITOR`, `DEBITOR`, `BU_PARTNER`, `MATERIALNR`, `RF_BELEG`) are stated from SAP knowledge. | (a) Keep them in the catalogue, verified against a connected system before merge, and `not_evaluated` at run time when absent. (b) Let the steward map each load object to its number range object. | (a), and (b) is not needed unless a customer system differs. |
| 4 | Where is the signing key held? | (a) Per tenant in Postgres, private seed encrypted with the existing key-encryption key. (b) A key file on a volume of the box. (c) A customer-provided key or HSM. (d) Countersignature by Meridian HQ. | (a). It survives backup and restore with the data, is shared by the API and workers with no new volume, and needs no new dependency. (b) adds a volume and a restore step for little gain. (c) is the right answer for a regulated customer and can be added behind `signing.sign` without changing a pack. (d) would send a hash off the box: it is only a hash, but it is still a new outbound call and needs the owner's agreement. |
| 5 | What does "anchored in the ledger" mean? | (a) The pack names the ledger head; the audit chain records the pack hash together with a ledger anchor. (b) A new row type in `decision_ledger` for packs. | (a). The decision ledger holds decisions about records, with check constraints that say so; a pack is not a decision. (a) binds the two both ways and reuses what Wave 1 built. |
| 6 | Should predicted load errors refuse the readiness certificate? | (a) Show them on the certificate, do not refuse. (b) Refuse while any non-provisional prediction is open. (c) A gate setting per wave. | (a) for this wave. Predictors have no measured precision until the first mock, and refusing a certificate on an unmeasured prediction would cost trust. (c) is the natural next step once two mocks have measured them: a fourth toggle in `wave_gates`. |
| 7 | When no reconciliation exists, are records without an error message counted as loaded? | (a) Yes, and say the successes are inferred. (b) No match rate until a reconciliation. | (a). Most first mocks have a log before anyone extracts the target. The label keeps it honest. |
| 8 | Unit of throughput. | (a) Records closed per calendar week from the ledger, net of arrivals. (b) Per working day with a tenant calendar. (c) Per steward. | (a). A calendar week already contains the weekend, so no calendar is assumed. (c) is available from the same rows later and is deliberately not shown now: it ranks people. |
| 9 | Does carried-forward work count as throughput? | Yes or no. | No. Nobody did that work in the window, and counting it would bring every date forward. |
| 10 | Cutover volume for a records-scaled step. | (a) The object's records on the newest run. (b) The median of the rehearsals. | (a). A mock is often a subset; the cutover is not. |
| 11 | Resource limits in the schedule. | (a) Only a cap on parallel loads. (b) Named resources per step (people, systems). | (a). It answers the common question (how many loads can the target take at once) with one number. |
| 12 | Are steward fix steps in the runbook? | (a) No: the runbook is the technical sequence; fix work is forecast by feature 16. (b) Yes, as estimated steps. | (a). A `fix` kind exists for a manual entry if a lead wants one. |
| 13 | Does the evidence pack keep the load file? | (a) No: it holds counts, sums and hashes; the file copy follows the existing three-copy rule. (b) Keep every load file for as long as its pack. | (a). (b) would keep personal data for years to prove something the hashes already prove. |
| 14 | Mixed currencies in value totals. | (a) Group by the table's single currency or unit field when there is exactly one; otherwise one ungrouped total marked as such. (b) Add reference fields to the dictionary and group every amount by its own currency. | (a). The dictionary JSON has no reference field per amount; (b) is a dictionary change to make first. |
| 15 | Storage of predictions. | (a) Parquet per run, Postgres for grouped counts. (b) A Postgres row per prediction. | (a). Predictions are not capped and can reach millions of rows per run; this is the Wave 1 rule for row-level sets. |
| 16 | `MigrationRun.tsx` already has ten tabs. | (a) Put shadow load in the existing simulation tab and evidence in the existing load files tab. (b) Add tabs. (c) Split the screen in this wave. | (a). The split the kit rule asks for is real work and is not this wave's. |
