# Meridian Phase 2, Wave 3 (Process discovery): build specification

Author: NXT Meridian
Date: 2026-12-23
Branch: `feat/phase2-w3` (from the Wave 1 specification commit)
Status: ready to build after Wave 1 and Wave 2 are merged. This document is the contract for the build lanes in section 18. It contains no production code.

Wave 3 makes the process side of Meridian speak at field level and at document level. It adds one kept extraction of change documents and open documents per SAP system (the process evidence snapshot) and builds seven things on it: L6 field actions, the blast radius of a fix or merge, rules mined from fixes users make in SAP after creating a record, a field usage map, dormant record pruning, value mapping by behaviour, and exposure from open documents.

Migration numbers 220 to 225 are provisional. The spine renumbered them to 215 to 220 (215 `process_evidence_runs`, 216 field actions and usage, 217 open documents and blast, 218 dormant, 219 value behaviour, 220 fix after create), `down_revision` of 215 is `"214"` (the Wave 2 integration migration). Wherever this document says 220 to 225 read 215 to 220.

---

## 1. What was verified in the code

Every statement here was read in the worktree. Builders re-check line numbers, not facts.

| Topic | Verified fact |
|---|---|
| Change documents in discovery | `api/services/process_discovery/events.py` reads `CDHDR` (`CDHDR_COLS`, with `TCODE`) and `CDPOS` (`CDPOS_COLS`, with `FNAME` and `VALUE_NEW`, no `VALUE_OLD`) into pandas (`cd_headers`, `cd_changes`, `master_data_events`). `VALUE_NEW` is kept for five fields only (`KEEP_VALUE_NEW`). |
| Discovery extraction is thrown away | `workers/tasks/run_process_discovery.cleanup_extraction` deletes the version row and every object of a discovery extraction (`metadata.purpose`). Only `process_events` rows survive. Nothing field-level survives. |
| Discovery windows | `sap/dictionaries/process_event_windows.yaml`: `CDHDR` by `UDATE`, 24 months, monthly slices, object classes per L1. `CDPOS` is read by `OBJECTID` IN-lists grouped by `OBJECTCLAS`, with an `FNAME` filter for document classes; master data classes keep every `FNAME`. Class `MATERIAL` is not read by any L1. |
| Create documents | A create change document (`CDHDR.CHANGE_IND = 'I'`) carries key rows in `CDPOS` (`FNAME = 'KEY'`), not one row per field. Field-level rows exist for changes. The fixed values of `CDHDR.CHANGE_IND` and `CDPOS.CHNGIND` in the bundle are `U`, `I`, `E`, `D`, `J`. |
| L1 to L5 | `api/services/process_writer.py` enriches L1 to L5 with data quality status. `api/models/process_model.py`: `L5` has `tcode`, `fields: list[FieldRef]`, `sap_tables`; `L4` has `tcode`. `sap/process_definitions.py` sets `tcode` per L4 and L5. |
| Users | `USR02` is read with `BNAME`, `USTYP`, `CLASS` (`sap/extraction_plan._USR02`). No role assignment table is in the bundle. |
| Blast radius today | `sap/lineage_model.yaml` has a `blast_radius` block (vendor, customer, material and five more objects) with `table`, `join`, `where`, `doc_key`, `step`. `api/routes/lineage.py` serves `GET /lineage/blast-radius/{version_id}/{check_id}`: counts per check, read with pandas from whatever bundle holds the table, no amounts, no per-record answer, no gate. Screen: `frontend/ui/screens/object-tabs/Blast.tsx`. |
| Four eyes | Fix batches: `api/routes/remediation.approve_batch` (approver is not the creator) runs through `api/services/workflow.py` (`decide_object`, facts from `batch_facts`). `workflow.start` already appends a hard extra step, `CRITICAL_STEP`, for change requests that touch critical fields. Send: `api/routes/writeback._send_guards` (creator cannot send, approval hash must match). Direct write-back: `write_back_log.requested_by` and `approved_by` must differ. |
| Merges have no four eyes | `api/routes/merge_explain.merge_match_pair` and `bulk_merge_pairs` merge on one person's `approve` permission. |
| Fix mining | `api/services/fix_mining.py` mines `remediation_items` with `proposal_source = 'steward'` only, into `learned_rule_proposals` with `source = 'fixes'`, kinds `null` and `invalid_value`. Minimum records from `automation_settings` (`rule_mining.min_records`, default 25). Beat task `workers.tasks.fix_mining.mine_rules_from_fixes`. |
| Field lineage | `api/services/field_lineage.field_lineage` lists table, field, check table and rules per object from the registry, the dictionary and the rule packs. No usage data. Route `GET /lineage/fields`, screen `frontend/ui/screens/mdm/catalogue/LineageScreen.tsx`. |
| Value mapping | `api/services/config_pairing.compare_object` gives `exists`, `key_match`, `desc_match` (difflib on descriptions), `missing`. `propose` writes `transfer_value_mappings` rows with status `proposed` and a `stewardship_queue` item. Manual entry: `ValueMapUpsert` in `api/routes/migration.py`; a second user decides (migration 130). |
| Proven cost | `api/services/proven_cost.py`: four metrics from pandas frames, every amount a document value, per currency, items with `doc_key` and `master_key`. Stored in `proven_cost_results` by `workers.tasks.compute_proven_cost`. |
| Extraction limits | RFC table reader with paging (`sap/rfc.read_table_chunks`, `MERIDIAN_RFC_PAGE`), a 512 byte work area with wider rows read in column groups, `require_memory` before allocations, `WIDE_READ_CELLS = 1_000_000_000`, worker `mem_limit` 8g. SE16N reads above about 30,000 rows hang and are not an extraction path. |
| Internal extraction modules | `sap/extraction_plan.py` has the pattern to follow: `PROVEN_COST_MODULE` and `PROVEN_COST_DATA`, and `PROCESS_EVENTS_DATA` with its own windows file and read edges (`pe_edges`). `api/services/process_discovery._NOT_LICENSABLE` lists internal modules. |
| Erasure filter | `api/services/suppression.py` matches rows by key field column name (for example a `KUNNR` column). `CDHDR` and `CDPOS` carry `OBJECTID`, so today's filter would not hide an erased customer's change documents. |

### 1.1 SAP tables asked for, and what the bundle holds

| Table | In `sap/dictionaries` | Consequence |
|---|---|---|
| `CDHDR`, `CDPOS` | Yes (`ecc6/tables`) | Read. `CDPOS.VALUE_OLD` is in the bundle and is added to the read. |
| `EKBE` | Yes | Read. Purchase order history is the purchasing document flow. |
| `BSID`, `BSIK` | Yes | Read as the open items on ECC. On S/4HANA `s4hana_delta.yaml` marks them as replaced by a compatibility view. |
| `VBFA` | No | Not read in Wave 3. The sales document flow is derived from predecessor fields that are in the bundle (section 5.3). Open decision 1. |
| `ACDOCA` | No. Named only in `checks/config_rules.LIVE_ONLY` with six fields | No open-item field of `ACDOCA` can be cited. S/4HANA open items are read through `BSID` and `BSIK` when the system's own dictionary has them. Open decision 2. |
| `REGUH`, `REGUP` (payment run) | No | "Before a payment run" is decided from due dates of open items, not from scheduled runs (section 7.3). |
| `T162`, `T130F`, screen and field selection tables | No. `T077D`, `T077K`, `T004F` are present but hold packed status strings with no decoding table in the bundle | Field reads from field status are not derivable. Reads come from the reference model (section 9.2). Open decision 3. |
| Role assignment (`AGR_*`) | No | "Role" is `USR02.CLASS` (user group) with `USR02.USTYP`. Open decision 4. |

---

## 2. Design decisions in one page

1. **One kept extraction per system, the process evidence snapshot.** A new internal extraction module `process_evidence` reads change documents with old and new values, the purchasing and sales document tables, and open items. It is a sealed Wave 1 snapshot with `metadata.purpose = 'process_evidence'`, never analysable as a data quality run, and it is kept (the newest two per system), unlike a discovery extraction.
2. **DuckDB aggregates, Postgres keeps the answers.** Every Wave 3 feature is a set of DuckDB queries over the snapshot's Parquet (`api/services/columnar.py` of Wave 1) that writes small aggregate tables to Postgres. No table is decoded whole into pandas.
3. **Values are masked before they are stored.** `CDPOS.VALUE_OLD` and `CDPOS.VALUE_NEW` of a sensitive field never reach object storage. Change documents of the three mapped object classes get a derived key column so that the existing erasure filter covers them.
4. **L6 is a level under L5, held in a table.** The stored process model JSON does not change. L6 rows are joined to L5 by transaction code and table when a model is read.
5. **The open-document catalogue is the existing `blast_radius` block of `sap/lineage_model.yaml`,** extended with an open condition, an amount field, a currency and a date. One catalogue serves blast radius, dormancy and exposure.
6. **Totals in Postgres, documents on demand.** `open_document_totals` holds one row per master key and document kind. The document list behind a total is a bounded DuckDB read of the same snapshot.
7. **An amount is shown only when it is a stored document value with a document list behind it.** Amounts are per currency, never converted, never added across document kinds, never computed from price times quantity.
8. **Risky changes get a second approver through the workflow engine that already gives fix batches their four eyes.** A hard extra step is appended, as `CRITICAL_STEP` is today. Merges, which have no four eyes today, become requests when they are risky.
9. **The gate starts in `warn`.** It computes and shows; `enforce` is switched on per deployment after two weeks of reading what it would have held.
10. **Everything mined is a proposal.** Rules, exclusions, dormant records and value mappings are proposed with their evidence; a person decides.

---

## 3. Settings

Environment (add to `api/config.py` `Settings` with `validation_alias`, and to `.env.example`):

| Variable | Default | Meaning |
|---|---|---|
| `MERIDIAN_PROCESS_EVIDENCE` | `true` | Allow process evidence runs. `false`: every Wave 3 task returns `{"status": "disabled"}` and every read says no evidence. |
| `MERIDIAN_EVIDENCE_CHANGEDOC_MONTHS` | `12` | Window of `CDHDR` by `UDATE`. |
| `MERIDIAN_EVIDENCE_DOC_MONTHS` | `24` | Window of document headers (`EKKO`, `VBAK`, `LIKP`, `VBRK`, `RBKP`, `EBAN`, `AUFK`). Open items are not windowed. |
| `MERIDIAN_EVIDENCE_VALUES` | `masked` | `masked`: keep old and new values of fields that are not sensitive. `off`: store no value (L6 and field usage still work; sections 8 and 11 lose their value evidence). |
| `MERIDIAN_EVIDENCE_MAX_CDPOS_ROWS` | `20000000` | Stop reading `CDPOS` at this many rows and mark the table `partial`. |
| `MERIDIAN_EVIDENCE_KEEP` | `2` | Evidence snapshots kept per system. |
| `MERIDIAN_BLAST_GATE` | `warn` | `off`, `warn` (compute and show) or `enforce` (hold risky changes for a second approver). |
| `MERIDIAN_BLAST_MAX_AGE_DAYS` | `7` | Evidence older than this is stale: the assessment is `unknown`. |

Tenant settings (add to `api/services/automation_settings.DEFAULTS`, edited where `rule_mining` is edited today):

| Key | Default | Meaning |
|---|---|---|
| `process_evidence.schedule` | `off` | `off` or `weekly`. |
| `process_evidence.fix_after_create_days` | `14` | N of section 8. |
| `process_evidence.dormant_months` | `24` | No activity for this long makes a record a dormancy candidate. |
| `process_evidence.usage_min_months` | `12` | Evidence window needed before a field is proposed for exclusion. |
| `blast.payment_window_days` | `14` | An open payable due within this many days counts as close to payment. |
| `blast.min_users` | `3` | A user group with fewer users is shown as "small group". |

Sections 8 and 9 use `rule_mining.min_records` as it stands.

---

## 4. Data model

All tables: `tenant_id uuid NOT NULL REFERENCES tenants(id)`, `ENABLE` and `FORCE ROW LEVEL SECURITY`, policy `<table>_rls USING (tenant_id = current_setting('app.tenant_id')::uuid)`. Every migration has a working `downgrade` (`tests/test_migration_round_trip_pg.py`). No table holds a user name. `evidence_run_id` always references `process_evidence_runs(id) ON DELETE CASCADE`, so removing a run removes its aggregates.

### 4.1 Migration 220: `process_evidence_runs`

| Column | Type | Notes |
|---|---|---|
| `id` | uuid pk | |
| `tenant_id`, `system_id` | uuid NOT NULL | |
| `version_id` | uuid NULL | The snapshot. `UNIQUE (tenant_id, version_id)` |
| `status` | text NOT NULL | `CHECK IN ('queued','extracting','building','done','partial','failed')` |
| `changedoc_from`, `doc_from`, `evidence_date` | date | Window starts and the day the data was read |
| `values_mode` | text NOT NULL | `masked` or `off` |
| `coverage` | jsonb NOT NULL DEFAULT '{}' | Per table: `{status, rows, reason, from}`; status is `ok`, `partial`, `not_read`, `not_in_dictionary` or `not_licensed` |
| `stages` | jsonb NOT NULL DEFAULT '{}' | Per build stage: `{status, rows, seconds, error}` |
| `manifest_sha256` | text NULL | From the Wave 1 manifest |
| `error` | text NULL | A fixed sentence, never exception text |
| `requested_by` | uuid NULL | |
| `requested_by_label` | text NULL | |
| `created_at`, `started_at`, `finished_at` | timestamptz | |

Index `(tenant_id, system_id, finished_at DESC)`. The current run of a system is its newest row with status `done` or `partial`.

### 4.2 Migration 221: field actions and usage

**`field_actions`** (L6)

| Column | Type | Notes |
|---|---|---|
| `tenant_id`, `system_id`, `evidence_run_id` | uuid | |
| `objectclas` | text | `CDHDR.OBJECTCLAS` |
| `tcode` | text | `CDHDR.TCODE`, `''` when blank |
| `table_name`, `field` | text | `CDPOS.TABNAME`, `CDPOS.FNAME`. `field = 'KEY'` for a create or delete of the row |
| `action` | text | `CHECK IN ('create','change','delete')` |
| `role_class` | text | `USR02.CLASS`, `''` when blank, `(small group)` under `blast.min_users`, `(unknown)` when `USR02` was not read |
| `user_type` | text | `USR02.USTYP`, `''` when unknown |
| `event_count` | bigint | `CDPOS` rows |
| `object_count` | bigint | Distinct `OBJECTID` |
| `user_count` | integer | Distinct users, the number only |
| `first_at`, `last_at` | date | From `CDHDR.UDATE` |
| `l5_id`, `l4_id` | text NULL | Section 6.3 |
| `in_dictionary` | boolean | The field is in the system's dictionary |

Primary key `(evidence_run_id, objectclas, tcode, table_name, field, action, role_class, user_type)`. Indexes `(tenant_id, system_id, table_name, field)`, `(tenant_id, system_id, tcode)`, `(tenant_id, system_id, l5_id)`.

**`field_usage`** (one row per field of the tables the product extracts for the system)

`tenant_id`, `system_id`, `evidence_run_id`, `module`, `table_name`, `field` (primary key `(evidence_run_id, table_name, field)`), `write_events bigint`, `write_objects bigint`, `write_steps integer` (distinct `tcode`), `read_steps integer`, `writers jsonb` (top ten `{tcode, l5_id, events, last_at}`), `readers text[]` (L5 ids), `first_write_at date`, `last_write_at date`, `total_rows bigint NULL`, `filled_rows bigint NULL`, `distinct_values integer NULL`, `filled_recent bigint NULL`, `recent_rows bigint NULL`, `master_version_id uuid NULL`, `rule_count integer`, `state text CHECK IN ('used','written_not_read','filled_never_changed','unused','unknown')`.

**`field_exclusion_proposals`**

`id`, `tenant_id`, `system_id`, `module`, `table_name`, `field`, `reason text CHECK IN ('never_filled','never_changed_one_value','not_in_any_step')`, `evidence jsonb` (counts and dates only), `evidence_run_id`, `fingerprint text` (`UNIQUE (tenant_id, system_id, fingerprint)`), `status text CHECK IN ('pending','approved','rejected','withdrawn')`, `owner_user_id uuid NULL`, `decided_by uuid NULL`, `decided_by_label text NULL`, `decided_at timestamptz NULL`, `decision_note text NULL`, `created_at`, `updated_at`.

### 4.3 Migration 222: open documents, blast, merge requests

**`open_document_totals`**

| Column | Type | Notes |
|---|---|---|
| `tenant_id`, `system_id`, `evidence_run_id` | uuid | |
| `object` | text | Object id of `sap/lineage_model.yaml` (`vendor`, `customer`, `material`) |
| `kind` | text | Catalogue entry id (section 5.4) |
| `object_id` | text | Value of the object's first join field (`LIFNR`, `KUNNR`, `MATNR`) |
| `org_key` | text NOT NULL DEFAULT '' | The remaining join fields as `FIELD=value|FIELD=value`, in catalogue order |
| `doc_count` | bigint | Distinct documents |
| `row_count` | bigint | Rows |
| `by_currency` | jsonb NULL | `{currency: amount}`. NULL when the kind has no amount field |
| `oldest_date`, `newest_date`, `next_due_date` | date NULL | |
| `flags` | jsonb NOT NULL DEFAULT '{}' | Counts such as `payment_blocked`, `due_in_window`, `special_gl` |
| `sample_docs` | text[] | Up to five document keys |

Primary key `(evidence_run_id, object, kind, object_id, org_key)`. Index `(tenant_id, system_id, object, object_id)`.

**`blast_assessments`**

`id`, `tenant_id`, `system_id`, `subject_kind text CHECK IN ('fix_batch','merge','writeback_request','golden_writeback','dormant','record')`, `subject_id text`, `content_sha256 text` (the hash of what was assessed: `items_sha256` of a batch, `fixes_sha256` of a write-back, the merge payload hash), `evidence_run_id uuid NULL`, `evidence_date date NULL`, `records integer`, `kinds jsonb` (per kind `{status, records, documents, by_currency}`), `risks jsonb` (list of `{code, level, records, documents, by_currency, sample}`), `level text CHECK IN ('none','info','second_approver','unknown')`, `gate text` (the gate mode when computed), `computed_at`, `computed_by uuid NULL`. `UNIQUE (tenant_id, subject_kind, subject_id, content_sha256)`.

**`merge_requests`** (a risky merge waiting for its second person)

`id`, `tenant_id`, `match_score_id uuid`, `domain text`, `survivor_key text`, `merged_key text`, `overrides jsonb`, `reason text`, `payload_sha256 text`, `assessment_id uuid REFERENCES blast_assessments(id)`, `status text CHECK IN ('pending','approved','rejected','expired','merged','failed')`, `requested_by uuid`, `requested_by_label text`, `decided_by uuid NULL`, `decided_by_label text NULL`, `decision_note text NULL`, `created_at`, `decided_at`, `expires_at`. One open request per pair: `UNIQUE (tenant_id, match_score_id) WHERE status = 'pending'`.

Also in 222: `write_back_log.blast_assessment_id uuid NULL`, `proven_cost_results.evidence_run_id uuid NULL`, and, if the workflow tables constrain `object_kind`, the value `merge` added to that constraint (lane C reads migration 119 and its successors first).

### 4.4 Migration 223: `dormant_candidates`

`id`, `tenant_id`, `system_id`, `evidence_run_id`, `object text`, `level text CHECK IN ('record','extension','config_value')`, `table_name text` (the table of the record or extension; the configuration field's table for a value), `object_id text`, `org_key text DEFAULT ''`, `created_on date NULL`, `last_activity_at date NULL`, `last_activity_kind text NULL`, `open_documents bigint`, `blockers jsonb` (per kind `{documents, by_currency}`), `not_checked text[]` (kinds with no evidence), `flagged boolean` (the source already carries a deletion or block flag), `eligible boolean`, `status text CHECK IN ('candidate','proposed','approved','rejected','superseded')`, `fingerprint text` (`UNIQUE (tenant_id, system_id, fingerprint)`), `owner_user_id`, `decided_by`, `decided_by_label`, `decided_at`, `decision_note`, `batch_id uuid NULL`, `created_at`, `updated_at`. Index `(tenant_id, system_id, object, level, status, eligible)`.

### 4.5 Migration 224: value behaviour

**`value_behaviour_profiles`**: `tenant_id`, `system_id`, `evidence_run_id`, `field text` (`TABLE.FIELD`), `value text`, `documents bigint`, `share numeric(7,6)`, `partners bigint`, `first_at date`, `last_at date`, `features jsonb` (section 11.2), primary key `(evidence_run_id, field, value)`.

`transfer_value_mappings` gains `match_basis text NULL CHECK IN ('key','name','behaviour','manual')` and `evidence jsonb NULL`.

### 4.6 Migration 225: `fix_after_create_patterns`

`tenant_id`, `system_id`, `evidence_run_id`, `objectclas`, `table_name`, `field`, `pattern text CHECK IN ('blank_then_filled','value_corrected')`, `value_old text NULL`, `value_new text NULL` (NULL when masked, switched off, or shared by fewer than `min_records` records), `value_key text` (sha256 of old and new, for the key), `records bigint`, `created_in_window bigint`, `left_unfixed bigint NULL`, `median_days numeric`, `same_user_share numeric`, `by_role jsonb` (`{role_class: records}`), `tcode_create text NULL`, `tcode_change text NULL` (the most frequent of each), `sample_keys text[]` (up to five), `proposal_id uuid NULL`. Primary key `(evidence_run_id, table_name, field, pattern, value_key)`.

If `learned_rule_proposals.source` has a check constraint at head, 225 adds `source_fixes` to it.

---

## 5. Feature A: the process evidence snapshot

### 5.1 What is read

A new internal module in `sap/extraction_plan.py`, `EVIDENCE_MODULE = "process_evidence"` with `EVIDENCE_DATA`, registered in `sap/extraction_registry.py` like `proven_cost`, and added to `_NOT_LICENSABLE`. Every field below was checked against `sap/dictionaries/ecc6/tables` or, for the S/4HANA status fields, `s4hana_delta.yaml`. The existing dictionary check drops a field the connected system does not have and marks the table `partial`.

| Family | Table | Fields | Read how |
|---|---|---|---|
| Change documents | `CDHDR` | `OBJECTCLAS`, `OBJECTID`, `CHANGENR`, `USERNAME`, `UDATE`, `UTIME`, `TCODE`, `CHANGE_IND` | Root, by `UDATE`, monthly slices, `MERIDIAN_EVIDENCE_CHANGEDOC_MONTHS`. Object classes: the three of `sap.change_documents.CLASS_TABLES` plus the classes already named in `process_event_windows.yaml` |
| | `CDPOS` | `OBJECTCLAS`, `OBJECTID`, `CHANGENR`, `TABNAME`, `TABKEY`, `FNAME`, `CHNGIND`, `VALUE_NEW`, `VALUE_OLD` | Via `CDHDR`, IN-lists on `OBJECTID` grouped by `OBJECTCLAS`. No `FNAME` filter |
| | `USR02` | `BNAME`, `USTYP`, `CLASS` | Whole, configuration read |
| Payables, receivables | `BSIK` | `BUKRS`, `LIFNR`, `UMSKZ`, `GJAHR`, `BELNR`, `BUZEI`, `BUDAT`, `BLART`, `WAERS`, `SHKZG`, `DMBTR`, `WRBTR`, `ZFBDT`, `ZTERM`, `ZBD1T`, `ZBD2T`, `ZBD3T`, `ZLSCH`, `ZLSPR`, `HBKID`, `BVTYP`, `EBELN`, `EBELP` | Whole table, paged. It holds open items only |
| | `BSID` | `BUKRS`, `KUNNR`, `UMSKZ`, `GJAHR`, `BELNR`, `BUZEI`, `BUDAT`, `BLART`, `WAERS`, `SHKZG`, `DMBTR`, `WRBTR`, `ZFBDT`, `ZTERM`, `ZBD1T`, `ZBD2T`, `ZBD3T`, `ZLSCH`, `ZLSPR`, `MANSP` | Whole table, paged |
| Purchasing | `EKKO` | `EBELN`, `BUKRS`, `BSTYP`, `BSART`, `LIFNR`, `EKORG`, `WAERS`, `LOEKZ`, `BEDAT`, `AEDAT` | Root, by `AEDAT`, monthly slices, `MERIDIAN_EVIDENCE_DOC_MONTHS` |
| | `EKPO` | `EBELN`, `EBELP`, `LOEKZ`, `ELIKZ`, `EREKZ`, `MATNR`, `WERKS`, `MENGE`, `NETWR`, `BANFN`, `BNFPO` | Via `EKKO` |
| | `EKET` | `EBELN`, `EBELP`, `ETENR`, `EINDT`, `MENGE`, `WEMNG` | Via `EKPO` |
| | `EKBE` | `EBELN`, `EBELP`, `ZEKKN`, `VGABE`, `GJAHR`, `BELNR`, `BUZEI`, `BEWTP`, `BWART`, `BUDAT`, `MENGE`, `DMBTR`, `WRBTR`, `WAERS`, `SHKZG` | Via `EKPO` |
| | `EBAN` | `BANFN`, `BNFPO`, `MATNR`, `WERKS`, `LOEKZ`, `EBAKZ`, `STATU`, `ERDAT`, `LIFNR`, `FLIEF` | Root, by `ERDAT` |
| | `RBKP` | `BELNR`, `GJAHR`, `BUKRS`, `LIFNR`, `RMWWR`, `WAERS`, `RBSTAT`, `ZLSPR`, `BUDAT`, `CPUDT` | Root, by `CPUDT` |
| Sales | `VBAK` | `VBELN`, `KUNNR`, `AUART`, `VKORG`, `VTWEG`, `SPART`, `NETWR`, `WAERK`, `ERDAT` | Root, by `ERDAT` |
| | `VBAP` | `VBELN`, `POSNR`, `MATNR`, `WERKS`, `PSTYV`, `NETWR`, `WAERK`, `ABGRU`, `VGBEL`, `VGPOS` | Via `VBAK` |
| | `VBUK` (ECC only) | `VBELN`, `GBSTK`, `LFSTK`, `FKSTK`, `ABSTK`, `WBSTK` | Via `VBAK` |
| | `VBUP` (ECC only) | `VBELN`, `POSNR`, `GBSTA`, `LFSTA`, `FKSTA`, `ABSTA` | Via `VBAP` |
| | `LIKP` | `VBELN`, `KUNNR`, `KUNAG`, `LFART`, `ERDAT`, `WADAT_IST` | Root, by `ERDAT` |
| | `LIPS` | `VBELN`, `POSNR`, `MATNR`, `WERKS`, `LFIMG`, `VGBEL`, `VGPOS` | Via `LIKP` |
| | `VBRK` | `VBELN`, `KUNAG`, `KUNRG`, `FKART`, `FKDAT`, `ERDAT`, `NETWR`, `WAERK`, `RFBSK`, `FKSTO`, `BUKRS`, `BELNR`, `GJAHR` | Root, by `ERDAT` |
| | `VBRP` | `VBELN`, `POSNR`, `MATNR`, `NETWR`, `AUBEL`, `AUPOS`, `VGBEL`, `VGPOS` | Via `VBRK` |
| Production, stock | `AUFK` | `AUFNR`, `AUTYP`, `AUART`, `WERKS`, `LOEKZ`, `IDAT2`, `ERDAT` | Root, by `ERDAT`, `AUTYP = '10'` as in `process_event_windows.yaml` |
| | `AFKO` | `AUFNR`, `PLNBEZ`, `GAMNG` | Via `AUFK` |
| | `MARD` | `MATNR`, `WERKS`, `LGORT`, `LABST`, `INSME`, `SPEME` | Whole, paged |
| | `MBEW` | `MATNR`, `BWKEY`, `LBKUM`, `SALK3` | Whole, paged |

On S/4HANA the status fields are read from `VBAK` (`GBSTK`, `LFSTK`, `FKSTK`, `ABSTK`) and `VBAP` (`GBSTA`, `LFSTA`, `FKSTA`, `ABSTA`), as `s4hana_delta.yaml` `fields_moved` defines, and `VBUK` and `VBUP` are not read.

Windows and read edges live in two new files read only for this module, in the format of the process-event files: `sap/dictionaries/evidence_windows.yaml` and `sap/dictionaries/evidence_joins.yaml`. They are never merged into `joins.yaml` or `extraction_windows.yaml`. Edges already in `joins.yaml` are not repeated. `tests/checks/test_joins_valid.py` is extended to check every field of both files.

Licence: a family is read only when the tenant holds one of its home modules (payables `accounts_payable`; receivables `accounts_receivable`; purchasing `mm_purchasing`; sales `sd_sales_orders`; production `production_planning`; stock `material_master`; change documents of a class when the tenant holds a module that extracts one of the class's tables). A family that is not read has coverage `not_licensed`.

### 5.2 Limits

- The only path is the RFC table reader with paging. No bridge or SE16N read is added. Every root read is a bounded slice; every item read is a key IN-list.
- `CDPOS` with both value fields is wider than the 512 byte work area, so the reader splits it into column groups and joins on the key (`sap/rfc.py`). Lane A measures the cost on the test system and, if the two-group read more than doubles the wall time, reads the value fields only for the classes of `CLASS_TABLES`.
- Tables are stored page by page (`run_extraction._store_pages`); `require_memory` guards each store. No evidence table is held whole in the worker.
- `CDPOS` stops at `MERIDIAN_EVIDENCE_MAX_CDPOS_ROWS` with coverage `partial` and the date reached. `BSIK`, `BSID`, `MARD` and `MBEW` have no date filter; a table whose row count times column count exceeds `WIDE_READ_CELLS` is refused with coverage `not_read` and the reason.
- A run takes the per-system lock of process discovery (`dispatch.take_lock`), so it never runs beside a discovery or another extraction of the same system.
- Documents created before the document window are not read. Every answer that depends on them says so with the window start (`process_evidence_runs.doc_from`).

### 5.3 What is changed before storing

In `workers/tasks/run_extraction.py`, for this module only, before the suppression filter and the upload:

1. **Derived key column.** `CDHDR` and `CDPOS` rows of a class in `CLASS_TABLES` get one extra column that Meridian adds, named after the class key field of `CLASS_TABLES` (`MATNR`, `KUNNR` or `LIFNR`, prefixed with the table name like every stored column) and holding the stripped `OBJECTID`. It is not a field of `CDHDR` or `CDPOS` in SAP and is never requested from SAP. The existing suppression filter and erasure scan then match these rows by column name with no change to their code. A test proves it.
2. **Value masking.** `CDPOS.VALUE_OLD` and `CDPOS.VALUE_NEW` are replaced by `checks.base.MASKED` when `checks.profiling.is_sensitive(TABNAME, FNAME, data element)` is true, and always when `MERIDIAN_EVIDENCE_VALUES = off`. Masking happens on each page, so a sensitive value is never written.

`CDHDR.USERNAME` is stored in the snapshot (it is needed to resolve the user group) and nowhere else. No aggregate table, API response, notification or log line carries a user name.

### 5.4 Document flow and the open-document catalogue

**Document flow** is a set of edges derived in DuckDB from the snapshot, defined once in `api/services/process_evidence/docflow.py` and not materialised:

| Edge | From | To | Fields |
|---|---|---|---|
| Requisition to order | `EBAN` item | `EKPO` item | `EKPO.BANFN`, `EKPO.BNFPO` |
| Order to goods receipt or invoice receipt | `EKPO` item | `EKBE` row | `EKBE.EBELN`, `EKBE.EBELP`; `EKBE.VGABE` `1` is a goods receipt and `2` an invoice receipt (bundle fixed values) |
| Order to open payable | `EKPO` item | `BSIK` item | `BSIK.EBELN`, `BSIK.EBELP` |
| Sales item to delivery item | `VBAP` | `LIPS` | `LIPS.VGBEL`, `LIPS.VGPOS` |
| Delivery item to billing item | `LIPS` | `VBRP` | `VBRP.VGBEL`, `VBRP.VGPOS` |
| Sales item to billing item | `VBAP` | `VBRP` | `VBRP.AUBEL`, `VBRP.AUPOS` |
| Billing document to open receivable | `VBRK` | `BSID` item | `VBRK.BUKRS`, `VBRK.BELNR`, `VBRK.GJAHR` |

**Catalogue.** Each `blast_radius` entry of `sap/lineage_model.yaml` gains optional keys: `id`, `open` (conditions on the entry's table or on a `header` table joined by key), `amount`, `sign`, `currency`, `date`, `systems` (ECC or S/4HANA variant), `blocks_prune`. Entries without the new keys keep working for the existing route. The Wave 3 entries:

| `id` | Object | Table | Open when | Amount, currency | Date |
|---|---|---|---|---|---|
| `ap_open_item` | vendor | `BSIK` | every row | `WRBTR` signed by `SHKZG` (`H` positive), `WAERS` | `BUDAT`; due date `ZFBDT` plus `ZBD3T`, else `ZBD2T`, else `ZBD1T` days |
| `ar_open_item` | customer | `BSID` | every row | `WRBTR` signed by `SHKZG` (`S` positive), `WAERS` | `BUDAT`; due date as above |
| `po_open_item` | vendor, material | `EKPO` with header `EKKO` | `EKPO.LOEKZ` blank, `EKPO.ELIKZ` blank, `EKKO.LOEKZ` blank, `EKKO.BSTYP = 'F'` | `EKPO.NETWR`, `EKKO.WAERS` | `EKKO.BEDAT` |
| `pr_open_item` | material | `EBAN` | `LOEKZ` blank, `EBAKZ` blank | none (count only) | `ERDAT` |
| `invoice_in_process` | vendor | `RBKP` | `RBSTAT` not `2` (deleted) and not `5` (posted) | `RMWWR`, `WAERS` | `BUDAT` |
| `so_open_item` | customer, material | `VBAP` with header `VBAK` | `ABGRU` blank and item overall status not `C`: `VBUP.GBSTA` on ECC, `VBAP.GBSTA` on S/4HANA | `VBAP.NETWR`, `VBAP.WAERK` | `VBAK.ERDAT` |
| `delivery_open` | customer, material | `LIKP`, `LIPS` | `LIKP.WADAT_IST` initial | none | `LIKP.ERDAT` |
| `billing_not_posted` | customer | `VBRK` | `RFBSK` not `C` and `FKSTO` blank | `NETWR`, `WAERK` | `FKDAT` |
| `prod_order_open` | material | `AUFK` with `AFKO` | `AUFK.LOEKZ` blank and `AUFK.IDAT2` initial; material is `AFKO.PLNBEZ` | none | `AUFK.ERDAT` |
| `stock` | material | `MARD` | `LABST`, `INSME` or `SPEME` above zero | none (quantity, count only) | none |
| `stock_value` | material | `MBEW` | `LBKUM` above zero | `SALK3`; currency through `T001K` and `T001.WAERS` when both were extracted for the system, otherwise count only | none |

The existing entries for information records, source lists, bills of material and routings (`EINA`, `EORD`, `MAST`, `MAPL`) get `blocks_prune: true` and stay count only.

A test loads the catalogue and fails on any table or field that the dictionary does not hold.

### 5.5 Service package `api/services/process_evidence/`

```python
# __init__.py
EVIDENCE_MODULE = "process_evidence"
PURPOSE = "process_evidence"
STAGES: tuple[tuple[str, str], ...]          # (stage name, "module:function"), run in order by the build task

def start(session, tenant_id: str, system_id: str, actor, *, chain) -> dict       # run row, lock, extraction then build
def current(session, tenant_id: str, system_id: str) -> dict | None                # newest done or partial run
def coverage(session, tenant_id: str, run_id: str) -> dict[str, dict]
def is_stale(run: dict | None, max_age_days: int) -> bool
def views(con, session, run: dict, tables: list[str]) -> dict[str, str]            # table -> DuckDB view, absent when not read
def master_view(con, session, tenant_id: str, system_id: str, table: str,
                columns: list[str]) -> tuple[str, str] | None                      # newest sealed data quality snapshot holding the table: (view, version_id)
def tabkey_split(table: str, tabkey: str, dictionary) -> dict[str, str] | None     # CDPOS.TABKEY by DDIC key lengths, None when they do not add up
def prune(session, tenant_id: str, system_id: str, keep: int) -> int               # purge older evidence versions (purge.purge_version)

# docflow.py
def edges_sql(views: dict[str, str]) -> str | None                                 # UNION ALL of the edges whose tables were read
def chain(con, views: dict[str, str], doc_type: str, doc_key: str, limit: int = 50) -> list[dict]
```

A build stage has the signature `build(con, session, run: dict) -> dict` (counts), deletes its own rows of the run first, and never raises for a table that was not read: it records `skipped` with the reason.

---

## 6. Feature B: L6 field actions

### 6.1 What L6 is

Under an L5 activity, one L6 row is "this transaction wrote this table field": the action, how often, on how many records, by how many users of which user groups, and when last. Source: `CDHDR` joined to `CDPOS` on `OBJECTCLAS`, `OBJECTID`, `CHANGENR`.

| `CDPOS.CHNGIND` | `CDPOS.FNAME` | L6 action |
|---|---|---|
| `I` | `KEY` | `create` of a row of `TABNAME` (field `KEY`) |
| `U` | a field | `change` of the field |
| `J` | a field | `change` (single-field insert: the field was filled) |
| `E` | a field | `change` (single-field delete: the field was cleared) |
| `D` | `KEY` | `delete` of a row |

A create is at table grain because SAP does not log one row per field for a create. The screen says so in one line; it does not pretend to know which fields a create filled.

### 6.2 Build (`api/services/process_discovery/field_actions.py`)

```python
def build(con, session, run: dict) -> dict                      # stage "field_actions"
def resolve_l5(doc: "ProcessModelDocument", tcode: str, table: str) -> tuple[str | None, str | None]   # (l5_id, l4_id)
def for_l5(session, tenant_id: str, system_id: str, l5_id: str, limit: int = 200) -> list[dict]
def for_field(session, tenant_id: str, system_id: str, table: str, field: str) -> list[dict]
def outside_model(session, tenant_id: str, system_id: str, limit: int, after: str | None) -> dict       # rows with no L5
```

One DuckDB aggregation over the `CDHDR`, `CDPOS` and `USR02` views, grouped by the primary key columns of `field_actions`, written to Postgres in batches of 5,000 through Arrow batches. User groups with fewer than `blast.min_users` distinct users in the run are folded into `(small group)` in a second pass. `events.py` gains `VALUE_OLD` in a new constant `CDPOS_VALUE_COLS` and keeps `CDPOS_COLS` as it is, so the discovery builders do not change.

### 6.3 Placing L6 under L5

`resolve_l5` uses the tenant's base process document (`run_process_discovery.base_document`):

1. L5 activities whose `tcode` equals `CDHDR.TCODE` and whose `sap_tables` holds `TABNAME`: the first by `order`.
2. Otherwise an L4 whose `tcode` equals it: `l4_id` is set, `l5_id` is NULL, and the row shows under the L4 as "other fields written here".
3. Otherwise both are NULL: the write happened in a transaction outside the process model. These rows are the list "Written outside the modelled process" (`outside_model`).

### 6.4 `process_writer.py` to L6

`_enrich_l5_activity` takes an optional `field_actions: dict[str, list[dict]]` (L5 id to rows) and adds to each activity `l6`: one entry per distinct `TABLE.FIELD` of the activity's `fields` and of its field actions, each with `field`, `source` (`reference`, `change_document` or `both`), `action`, `events`, `records`, `users`, `roles` (list of `{role_class, user_type, events}`), `first_at`, `last_at`, and the field's `dq_status` from the existing `_enrich_l5`. `generate_process_document` loads the rows of the system's current evidence run once and passes them down. With no evidence run the key is present and empty, and the document carries `l6_evidence: null`.

---

## 7. Feature 2: blast radius and the second approver

### 7.1 Totals (`api/services/blast.py`, stage `open_documents`)

```python
def build(con, session, run: dict) -> dict                                   # fills open_document_totals from the catalogue
def catalogue(system_type: str) -> list[dict]                                # the entries of 5.4 valid for the system type
def for_record(session, tenant_id: str, system_id: str, module: str, record_key: str) -> dict
def documents(session, tenant_id: str, system_id: str, object: str, object_id: str, kind: str, *,
              org_key: str = "", limit: int = 50, after: str | None = None) -> dict
def assess(session, tenant_id: str, subject_kind: str, subject_id: str, changes: list[dict], *,
           content_sha256: str, actor=None) -> dict                          # writes and returns a blast_assessments row
def latest(session, tenant_id: str, subject_kind: str, subject_id: str) -> dict | None
def needs_second_approver(assessment: dict | None, gate: str) -> bool
def facts(assessment: dict | None) -> dict                                   # workflow facts: blast_level, blast_codes, open_documents
```

`build` runs one DuckDB aggregation per catalogue entry, grouped by the entry's join fields, and writes `open_document_totals`. `by_currency` is the sum of the entry's amount field per currency value; a row with a blank currency is counted and its amount left out. `changes` passed to `assess` is a list of `{module, record_key, field, old_value, new_value}` for fixes, or `{module, record_key, role: 'survivor'|'merged'}` for a merge.

`documents` is a bounded DuckDB read in the API process (256 MB, one thread, `LIMIT` at most 200, filter on the join fields pushed into the scan). Each row: document key, item, date, amount, currency, status fields, and `follow_on` (the count of flow edges from `docflow`). When the snapshot was purged the answer is HTTP 410 and no total is shown for it either.

### 7.2 What an assessment says

For every record touched: the open documents per kind (count, per-currency amounts, oldest date), from `open_document_totals`, matched on `object_id` and, when the record key holds them, the organisational fields. An assessment of a large batch is one SQL join between the batch's items and the totals; it does not read Parquet.

`level`:

| Level | Meaning |
|---|---|
| `none` | No touched record has an open document |
| `info` | Open documents exist; no risk rule fired |
| `second_approver` | A risk rule fired |
| `unknown` | No evidence run for the system, the run is stale, or a kind a risk rule needs has coverage other than `ok` |

### 7.3 Risk rules

Defined as data in `blast.RISKS` and validated against the dictionary by a test. Field lists are complete as given; nothing is matched by pattern.

| Code | Fires when | Level |
|---|---|---|
| `merge_open_documents` | A merge whose merged (non-surviving) record has `ap_open_item`, `ar_open_item`, `po_open_item`, `so_open_item`, `invoice_in_process` or `billing_not_posted` | `second_approver` |
| `bank_change_before_payment` | A fix changes `LFBK.BANKS`, `LFBK.BANKL`, `LFBK.BANKN`, `LFBK.BKONT`, `LFBK.BVTYP`, `LFBK.KOINH`, `LFB1.ZWELS`, `LFB1.ZAHLS`, `LFB1.HBKID`, `LFB1.LNRZB` or `LFA1.LNRZA`, and the vendor has `ap_open_item` rows with `ZLSPR` blank and a due date within `blast.payment_window_days` (or already past) | `second_approver` |
| `customer_bank_change_open_items` | A fix changes `KNBK.BANKS`, `KNBK.BANKL`, `KNBK.BANKN`, `KNBK.BKONT`, `KNBK.BVTYP`, `KNBK.KOINH`, `KNB1.ZWELS` or `KNB1.KNRZB`, and the customer has `ar_open_item` rows | `second_approver` |
| `block_with_open_documents` | A fix sets `LFA1.LOEVM`, `LFA1.SPERR`, `LFA1.SPERM`, `LFB1.LOEVM`, `LFB1.SPERR`, `LFM1.LOEVM`, `LFM1.SPERM`, `KNA1.LOEVM`, `KNA1.SPERR`, `KNA1.AUFSD`, `KNB1.LOEVM`, `KNB1.SPERR`, `KNVV.LOEVM`, `KNVV.AUFSD`, `MARA.LVORM`, `MARA.MSTAE`, `MARC.LVORM` or `MARC.MMSTA` to a non-blank value on a record with any open document | `second_approver` |
| `reconciliation_account_open_items` | A fix changes `LFB1.AKONT` or `KNB1.AKONT` on a record with open items | `second_approver` |
| `base_unit_open_documents` | A fix changes `MARA.MEINS` on a material with `po_open_item`, `so_open_item`, `prod_order_open` or `stock` | `second_approver` |
| `payment_terms_open_items` | A fix changes `LFB1.ZTERM` or `KNB1.ZTERM` on a record with open items | `info` |

The scheduled payment run itself cannot be read (section 1.1), so "before a payment run" is "an unblocked open payable is due within the payment window".

In `enforce` mode an `unknown` assessment is treated as `second_approver` for a merge and for a fix that touches a field of any rule above, because the absence of open documents cannot be shown. For other fixes `unknown` is `info`. Open decision 6.

### 7.4 Where the gate acts

| Path | File | Change |
|---|---|---|
| Fix batch approval | `api/routes/remediation.py`, `api/services/workflow.py` | `batch_facts` calls `blast.assess` (subject `fix_batch`, `content_sha256 = items_sha256`) and adds `blast.facts(...)`. `workflow.start`, for kind `fix_batch` with `blast_level = 'second_approver'` under `enforce`, appends a hard step `BLAST_STEP` ("Open document approval") after the definition's steps, exactly as `CRITICAL_STEP` is appended, and writes the event `blast_step_added`. The step is decided by a holder of `approve` who is neither the requester nor the approver of an earlier step, whatever the definition's `distinct_approvers` says. `workflow.FACTS` documents the three new facts, so a tenant can also write its own conditions on them. |
| Send to SAP | `api/routes/writeback._send_guards` | Under `enforce`: the latest assessment of the batch must have `content_sha256` equal to `approved_sha256`. If the evidence is newer than the assessment, it is computed again; when it is now `second_approver` and the batch's workflow instance has no approved blast step, the send is refused with 409 "Open documents were found after this batch was approved. Send it back and approve it again." |
| Direct write-back | `api/routes/writeback.create_writeback`, `approve_writeback`, the request list and detail | The assessment is computed at submit and stored (`write_back_log.blast_assessment_id`); `RequestDetail` and `PendingApproval` carry `blast`. The second user is the second approver, as today. Under `enforce`, an `unknown` or `second_approver` assessment needs `confirm_open_documents: true` in the approval body, otherwise 409 with the counts. |
| Golden record write-back | `api/routes/golden_writeback.py` | Same as direct write-back, on its own submit and approve. |
| Pair merge | `api/routes/merge_explain.merge_match_pair` | A commit (not `dry_run`) is assessed first. `dry_run` returns the assessment in a new response field `blast`. Under `enforce` with `second_approver`: no merge happens; a `merge_requests` row is written, a workflow instance of kind `merge` is started (default definition: one four-eyes step), and the response is 202 `{pending_approval: true, request_id}`. When the instance is approved by another person, the merge runs with the frozen payload after `payload_sha256` is checked and the assessment is computed again; a failure sets `failed` with the reason. |
| Bulk merge, automatic merge | `api/routes/merge_explain.bulk_merge_pairs`, the match rule executor | Pairs that need a second approver are not merged; they are counted as `held_for_approval` in the response. An automatic path never merges a pair whose assessment is `second_approver` or, under `enforce`, `unknown`. |
| Automatic fix batches | `cleansing_mode.apply_mode` batches | Unchanged path: they are fix batches and get the blast step like any other. |

`workflow.OBJECT_KINDS` gains `merge`; `ensure_default` seeds its default definition; `link_of('merge', id)` returns `/mdm/match/{match_score_id}`.

Under `warn` every path computes, stores and returns the assessment and changes nothing else. Each held or would-be-held case writes an audit row (`blast.held` or `blast.would_hold`) with counts and codes, never a value.

---

## 8. Feature 4: fix-after-create mining

### 8.1 What is mined

A record is created in SAP and a field of it is changed within N days (`process_evidence.fix_after_create_days`). When the same correction repeats over many records it is a rule the creating step should have enforced.

Stage `fix_after_create` (`api/services/fix_mining.py`):

1. Creates: `CDHDR` rows with `CHANGE_IND = 'I'`, per `OBJECTCLAS` and `OBJECTID`, the earliest.
2. Fixes: `CDPOS` rows with `CHNGIND = 'U'` of the same object whose `CDHDR` time is after the create and at most N days later, in a different `CHANGENR`. Per object, table key and field, the first such change.
3. Patterns, grouped by `TABNAME`, `FNAME`, old value, new value: `blank_then_filled` (old value blank) and `value_corrected` (old value not blank). Written to `fix_after_create_patterns` with the record count, the median days, the share fixed by the creating user, the count by the fixing user's group, the most frequent creating and changing transaction, and up to five sample keys.
4. `created_in_window` is the number of objects of the class created in the window. `left_unfixed` is the number of those whose field still holds the old value in the newest sealed data quality snapshot of the table (`process_evidence.master_view`, key from `tabkey_split` or the class key field); NULL when no such snapshot exists or the key cannot be split.

A masked value or a value in fewer than `min_records` records is stored as NULL and its group is counted under one row per field and pattern.

### 8.2 From pattern to candidate rule

```python
def build_patterns(con, session, run: dict) -> dict                       # stage "fix_after_create"
def source_candidates(patterns: list[dict], min_records: int, owners: dict[str, str], dictionary) -> list[dict]
def store(session, tenant_id: str, candidates: list[dict], source: str) -> dict   # shared by mine() and mine_source()
def mine_source(session, tenant_id: str, system_id: str, min_records: int | None = None) -> dict
```

`mine` keeps its behaviour; its insert moves into `store` so both sources write proposals the same way.

A pattern becomes a candidate when: the field is `TABLE.FIELD` in the dictionary, the table has an owning object (`field_lineage.table_owners`), the field is not sensitive, and `records >= min_records`.

| Pattern | Condition | Proposal |
|---|---|---|
| `blank_then_filled`, one new value in at least 90% of the field's fills | | kind `null`, `fix_mining.body_of('null', field, None, value)` with the value as `fix_value` |
| `blank_then_filled`, no dominant value | | kind `null`, the same body without `fix_value`; message "{field} is left blank at creation and filled afterwards" |
| `value_corrected`, one old value to one new value | | kind `invalid_value`, `body_of('invalid_value', field, old, new)` |

Proposals are written with `source = 'source_fixes'`, the fingerprint `fix_mining.fingerprint` prefixed by the source, `support_rows = records`, and evidence: `records`, `created_in_window`, `left_unfixed`, `median_days`, `days_window`, `by_role`, `same_user_share`, `tcode_create`, `tcode_change`, `sample_keys`, `evidence_run_id`, `snapshot_version_id`, `first_at`, `last_at`. `confidence = records / (records + left_unfixed)` when `left_unfixed` is known, otherwise NULL. They are `pending`; a person approves them in the existing review (`api/routes/learned_rules.py`).

### 8.3 Feeding the Wave 2 precision gate

Assumption W2-1 is checked against the merged Wave 2 code (`api/services/rule_precision.py`, `rule_tuning.py`, `rule_promotion.py`, `learned_rule_review.py`) and is wrong in one respect, so nothing needs wiring in Wave 3. Wave 2 measures the precision of rules that are already live, from steward verdicts on findings (`rule_precision.measure`, `rule_tuning.evaluate`, keyed by `check_id`). It has no entry point that takes a `learned_rule_proposals` row, and nothing in Wave 2 reads or writes `learned_rule_proposals` or calls `fix_mining`. A proposal is judged only by the existing review (`learned_rule_review.review`, `lift`) and a person. Wave 3 therefore writes candidates in the shape `fix_mining.mine` writes today, with `source = 'source_fixes'` and the snapshot id in `evidence`, and keeps `fix_mining.store` as the single place where a pre-approval precision call would go if Wave 2 later adds one. `confidence` from section 8.2 is the candidate's prior. Once an approved proposal becomes a live rule it enters Wave 2 precision tracking like any other rule, with no Wave 3 code.

---

## 9. Feature 11: field usage map

### 9.1 What it answers

For each field the product extracts: which steps write it, which steps read it, how often, when last, how full it is, and whether it can be left out. Stage `field_usage` (`api/services/field_usage.py`), after `field_actions`.

```python
def build(con, session, run: dict) -> dict
def usage(session, tenant_id: str, system_id: str, module: str, *, state: str | None = None,
          limit: int = 200, after: str | None = None) -> dict
def field(session, tenant_id: str, system_id: str, table: str, name: str) -> dict | None
def propose_exclusions(session, tenant_id: str, system_id: str) -> dict
def decide_exclusion(session, tenant_id: str, ids: list[str], decision: str, note: str, actor) -> dict
def excluded(session, tenant_id: str, system_id: str) -> set[str]            # approved TABLE.FIELD
```

`api/services/field_lineage.field_lineage` gains an optional argument `usage: dict[str, dict] | None` (`TABLE.FIELD` to a `field_usage` row); when given, each field row carries `usage` (`state`, `write_events`, `write_steps`, `read_steps`, `last_write_at`, `fill_rate`, `excluded`). `GET /lineage/fields` passes it when the system has an evidence run, so the existing screen gets the data with no new call.

### 9.2 Sources

| Column | Source |
|---|---|
| Writes | `field_actions` with action `change`, per table and field |
| Reads | L5 activities of the base process document whose `fields` name the field and whose transaction does not write it in the evidence; and rules that read the field (`field_lineage._rule_index`). Evidence type `reference_model`. Field status configuration is not decoded (section 1.1) |
| Fill | `total_rows`, `filled_rows`, `distinct_values` from one DuckDB scan of the table in the newest sealed data quality snapshot (`master_view`). `filled_recent` and `recent_rows` for records created in the evidence window, for tables with a creation date in the bundle: `MARA.ERSDA`, `KNA1.ERDAT`, `LFA1.ERDAT` |

`state`:

| State | Rule |
|---|---|
| `used` | Written in the window, or filled and read by a step or a rule |
| `written_not_read` | Written in the window, no reading step, no rule |
| `filled_never_changed` | Filled, no write in the window |
| `unused` | Not filled in any row and no write in the window |
| `unknown` | No fill data or change documents not read for the table's class |

### 9.3 Exclusion proposals and sign-off

`propose_exclusions` runs only when the evidence window is at least `process_evidence.usage_min_months` and the table's change document coverage is `ok`. Key fields and fields with a rule of authority `sap_hard_constraint` are never proposed.

| Reason | Condition |
|---|---|
| `never_filled` | State `unused` |
| `never_changed_one_value` | State `filled_never_changed`, `distinct_values = 1`, and no L5 names the field |
| `not_in_any_step` | No write, no reading step, no rule, and filled in under 1% of rows |

The owner is resolved as the workflow engine resolves a data owner (`workflow.resolve` with rule `data_owner` and the field's module). `decide_exclusion` needs the `approve` permission and that the actor is the resolved owner or, when none is set, any holder of `approve`; a note is required to approve. Approval is recorded and returned by `excluded`. In Wave 3 an approved exclusion is shown on the field lineage and usage screens and returned by the API; it does not switch a rule off and does not change a load. Open decision 7.

---

## 10. Feature 12: dormant records and variant pruning

Stage `dormant` (`api/services/pruning.py`), after `open_documents`.

```python
def build(con, session, run: dict) -> dict
def candidates(session, tenant_id: str, system_id: str, *, object: str | None, level: str | None,
               eligible: bool | None, status: str | None, limit: int, after: str | None) -> dict
def propose(session, tenant_id: str, ids: list[str], actor) -> dict
def decide(session, tenant_id: str, ids: list[str], decision: str, note: str, actor) -> dict
def draft_batch(session, tenant_id: str, ids: list[str], actor) -> dict       # a draft fix batch that sets the deletion flag
def scoped_out(session, tenant_id: str, system_id: str, object: str) -> set[tuple[str, str]]   # approved (object_id, org_key)
```

### 10.1 Levels

| Level | Unit | Tables |
|---|---|---|
| `record` | A vendor, customer or material | `LFA1`, `KNA1`, `MARA` |
| `extension` | An organisational extension of a record | `LFB1` (company code), `LFM1` (purchasing organisation), `KNB1`, `KNVV` (sales area), `MARC` (plant) |
| `config_value` | A configuration value that discovery already classifies as dormant (`process_variants.classification = 'dormant'`) | The value's own field, for the document type fields the evidence holds: `VBAK.AUART`, `EKKO.BSART`, `LIKP.LFART`, `VBRK.FKART` |

### 10.2 Last activity and eligibility

`last_activity_at` is the latest of, where read: the newest change document of the object (`CDHDR.UDATE`), the newest purchase order (`EKKO.BEDAT`), sales document (`VBAK.ERDAT`), delivery (`LIKP.ERDAT`), billing document (`VBRK.FKDAT`), invoice (`RBKP.BUDAT`), open item (`BSIK.BUDAT`, `BSID.BUDAT`) and purchase order history row (`EKBE.BUDAT`) that names the record at the level's organisational key. `created_on` comes from the record's creation date where the bundle has one (`MARA.ERSDA`, `KNA1.ERDAT`, `LFA1.ERDAT`), read from the newest sealed data quality snapshot.

`eligible` is true only when all hold:

1. No activity for `process_evidence.dormant_months`, and the record is older than that.
2. `open_document_totals` has no row for the record at this level, for any kind, and no catalogue entry with `blocks_prune` matches.
3. Every kind the object needs has coverage `ok`. Otherwise `eligible` is false and `not_checked` lists the kinds.
4. For a `record`: every one of its extensions is eligible.
5. For a `config_value`: no open document of section 5.4 carries the value.

Goods movements are not read in Wave 3 (open decision 8). A material candidate therefore always lists `goods_movements` in `not_checked` and the screen says "Goods movements were not checked. Stock is zero and no order, requisition or production order is open."; with that one kind missing a material may still be eligible, because stock, orders and production orders are checked.

### 10.3 Sign-off and effect

`propose` moves candidates to `proposed` and notifies the owner. `decide` (permission `approve`, process owner as in 9.3, note required) re-checks rule 2 against the current evidence run at the moment of approval and refuses a candidate that gained an open document, with the count. An approved candidate is returned by `scoped_out`. Nothing is written to SAP.

`draft_batch` is a separate, explicit action: it creates a draft fix batch (`proposal_source = 'dormant'`) that sets the record's deletion flag (`LFA1.LOEVM`, `LFB1.LOEVM`, `LFM1.LOEVM`, `KNA1.LOEVM`, `KNB1.LOEVM`, `KNVV.LOEVM`, `MARA.LVORM`, `MARC.LVORM`). That batch goes through the normal approval, where rule `block_with_open_documents` of section 7.3 checks open documents once more.

---

## 11. Feature 13: value mapping by behaviour

### 11.1 What changes

Today two codes are paired when their keys match or their descriptions look alike. Wave 3 adds a third basis: the two codes behave the same. It also flags the opposite, a pair whose names match and whose behaviour does not.

Two kinds of behaviour, each used when it exists:

1. **Configured behaviour.** The attributes of the two configuration rows, already loaded as `ConfigItem.values`. Similarity is the share of comparable attributes with equal normalised values, over attributes present on both sides, leaving out the key fields, the description fields (`config_pairing.DESC_FIELDS`) and the client. It needs no transactions, so it works against an empty target and against the baseline target.
2. **Observed behaviour.** A profile per value from the evidence snapshot of each system (stage `value_behaviour`). It is used only when both systems have an evidence run.

### 11.2 Profiles (`api/services/value_behaviour.py`)

```python
FIELDS: tuple[dict, ...]            # the profiled fields; validated against the dictionary by a test
def build(con, session, run: dict) -> dict                                  # stage "value_behaviour"
def configured_similarity(a: dict, b: dict, skip: set[str]) -> tuple[float, int]      # (score, attributes compared)
def observed_similarity(a: dict, b: dict) -> tuple[float, list[dict]]                 # (score, per-feature detail)
def compare(session, tenant_id: str, source_id: str, field: str | None = None) -> dict
def propose(session, tenant_id: str, source_id: str, min_score: float = 0.85) -> dict
```

Profiled fields in Wave 3: `VBAK.AUART`, `EKKO.BSART`, `LIKP.LFART`, `VBRK.FKART`, `BSIK.BLART`, `BSID.BLART`, `BSIK.ZLSCH`, `BSIK.ZTERM`, `BSID.ZTERM`, `VBAP.PSTYV`.

`features` per value: `share` of the field's documents; `partners` (distinct `LIFNR` or `KUNNR`); the amount quartile bucket of the document amount where the table has one; the sorted share distribution (top five shares, labels dropped) of each context field (`VBAK`: `VKORG`, `VTWEG`, `SPART`; `EKKO`: `EKORG`, `BUKRS`; `VBRK`: `BUKRS`; `BSIK` and `BSID`: `BUKRS`); and follow-on rates from the document flow (share of sales items delivered, share billed, share of purchase items with a goods receipt, with an invoice receipt). Context labels are dropped because organisational codes differ between systems; when a confirmed value map exists for the context field the labels are mapped and kept.

`observed_similarity` is the mean of the per-feature similarities: one minus the absolute difference for rates and shares, one minus the total variation distance for distributions. A value with fewer than `rule_mining.min_records` documents has no observed profile.

### 11.3 In `config_pairing.py`

`compare_object` gains the status `behaviour_match`, placed after `key_match` and before `desc_match` in `STATUSES`: a source item with no key match whose best target by behaviour scores at least 0.85 with at least five attributes compared, and whose runner-up is at least 0.10 lower. `MatchRow` gains `basis` (`key`, `name`, `behaviour`), `behaviour_score`, `behaviour_detail` and `conflict`. `conflict` is true on a `key_match` or `desc_match` row whose behaviour score is under 0.5 with at least five attributes compared: same name, different behaviour.

`propose` writes behaviour matches like the others, with `match_basis = 'behaviour'` and `evidence` (scores, the attributes that agree and differ by name, the feature detail, both evidence run ids; no record value). A `conflict` row is not proposed; it gets a steward queue item of the existing type with the recommendation "Same name, different behaviour: check before mapping". The decision stays with the existing maker and checker of `transfer_value_mappings`. Manual `ValueMapUpsert` is unchanged and its rows get `match_basis = 'manual'` by the column default set in the route's insert (lane D adds the one literal to the insert in `config_pairing.propose` only; `api/routes/migration.py` is not edited, so manual rows keep NULL, read as manual).

---

## 12. Feature 19: exposure from open documents

### 12.1 Rule

No amount is shown unless it is the stored value of documents that can be listed. That holds as follows:

- An exposure amount is the sum of one amount field of one catalogue kind (section 5.4), per currency. Kinds without an amount field give counts only.
- No currency conversion, no total across currencies, no total across kinds (an order and the receivable of its invoice are the same money).
- Every figure is returned with its document count, its kind, its evidence run and date, and a document list endpoint. If the evidence snapshot was purged, the figure is returned as `amount: null` with `reason: 'evidence_purged'`.
- Exposure is labelled as what it is: "open items of vendors with failing records", not a loss.

### 12.2 Computation (`api/services/proven_cost.py`)

```python
EXPOSURE_METRICS: dict[str, str]     # metric -> catalogue kind
def exposure(session, tenant_id: str, version_id: str, system_id: str) -> list[MetricRow]
def exposure_items(con, session, run: dict, metric: str, failing: "pa.Table", limit: int = 1000) -> list[CostItem]
```

| Metric | Kind | Master records |
|---|---|---|
| `exposure_open_payables` | `ap_open_item` | Vendors with a failing record in the run |
| `exposure_open_receivables` | `ar_open_item` | Customers |
| `exposure_open_purchase_orders` | `po_open_item` | Vendors and materials |
| `exposure_open_sales_orders` | `so_open_item` | Customers and materials |
| `exposure_invoices_in_process` | `invoice_in_process` | Vendors |
| `exposure_billing_not_posted` | `billing_not_posted` | Customers |

`exposure` joins `finding_records` of the run (the object id taken from `record_key` with the object's key field) to `open_document_totals` of the system's current evidence run in Postgres: `amount` and `by_currency` are sums over distinct master records, `documents` the document count, `check_ids` the checks whose failing records matched. `exposure_items` reads up to 1,000 documents by amount with DuckDB, for the items list, in the worker. `workers/tasks/compute_proven_cost.py` calls both after `compute` and writes the rows to `proven_cost_results` with `evidence_run_id`. A metric whose kind has coverage other than `ok` is not written. The four existing metrics are untouched.

---

## 13. Endpoints

All under `/api/v1`, `Depends(licensed_module())`, tenant RLS set as sibling routes do, Pydantic response models, cursor paging (`limit` default 50, maximum 500), no stack traces. `system_id` endpoints use `require_permission(..., scope=scope_from_path)`.

### 13.1 Process evidence (`api/routes/process_evidence.py`, lane A)

| Method and path | Permission | Request | Response |
|---|---|---|---|
| `POST /systems/{system_id}/process-evidence/runs` | `run_process_discovery` | | 202 `{run_id, job_id}`. 409 when the system lock is held, 422 for a system type other than ECC or S/4HANA on premise |
| `GET /systems/{system_id}/process-evidence/runs` | `view` | `limit` | `{items: [Run]}` newest first |
| `GET /process-evidence/runs/{run_id}` | `view` | | `Run` with `coverage` and `stages` |
| `GET /systems/{system_id}/process-evidence/current` | `view` | | `{run: Run or null, stale: bool, age_days}` |
| `GET /process-evidence/runs/{run_id}/flow` | `view` | `doc_type`, `doc_key` | `{items: [{from, to, type, date}]}`, at most 50 |

`Run`: `id`, `system_id`, `version_id`, `status`, `changedoc_from`, `doc_from`, `evidence_date`, `values_mode`, `coverage`, `stages`, `manifest_sha256`, `error`, `requested_by_label`, `created_at`, `finished_at`.

### 13.2 Field actions and usage (`api/routes/field_usage.py`, lane B)

| Method and path | Permission | Request | Response |
|---|---|---|---|
| `GET /systems/{system_id}/field-actions` | `view` | one of `l5_id`, `tcode`, `table` with optional `field`; `outside_model: bool`; `limit`, `after` | `{evidence: {run_id, date, from} or null, items: [FieldAction], next}` |
| `GET /systems/{system_id}/field-usage` | `view` | `module`, `state`, `limit`, `after` | `{evidence, items: [FieldUsage], next, counts: {state: n}}` |
| `GET /systems/{system_id}/field-usage/{table}/{field}` | `view` | | `FieldUsage` with `writers`, `readers`, `actions: [FieldAction]`, `exclusion` |
| `GET /systems/{system_id}/field-exclusions` | `view` | `status` (default `pending`), `module` | `{items: [Exclusion]}` |
| `POST /systems/{system_id}/field-exclusions/propose` | `analyse` | | `{proposed, refreshed, skipped_reason}` |
| `POST /field-exclusions/decide` | `approve` | `{ids: [uuid] (1 to 200), decision: 'approve'|'reject', note}` | `{updated, skipped: [{id, reason}]}` |
| `GET /systems/{system_id}/fix-after-create` | `view` | `table`, `limit`, `after` | `{evidence, items: [Pattern], next}` |
| `POST /systems/{system_id}/fix-after-create/mine` | `manage_rules` | `{min_records: int or null}` | `{source, patterns, proposed, refreshed, proposal_ids}` |

`FieldAction`: `tcode`, `table`, `field`, `action`, `l5_id`, `l4_id`, `events`, `records`, `users`, `roles`, `first_at`, `last_at`, `in_dictionary`. No user name in any response.

### 13.3 Blast radius (`api/routes/blast.py`, lane C)

| Method and path | Permission | Request | Response |
|---|---|---|---|
| `GET /blast/records/{module}/{record_key:path}` | `view`, object scope | `system_id` | `{evidence, level, kinds: [{kind, label, status, documents, by_currency, oldest_date, next_due_date, flags}], not_checked: [kind]}` |
| `GET /blast/documents` | `view` | `system_id`, `object`, `object_id`, `kind`, `org_key`, `limit` (max 200), `after` | `{evidence, items: [Document], next}`. 410 when the snapshot was purged |
| `POST /blast/assess` | `view` | `{subject_kind, subject_id}` | `Assessment`. Large batches (over 2,000 records) return 202 `{job_id}` |
| `GET /blast/assessments/{subject_kind}/{subject_id}` | `view` | | The latest `Assessment` or 404 |
| `GET /merge-requests` | `view` | `status` (default `pending`) | `{items: [MergeRequest]}` |
| `POST /merge-requests/{id}/approve` | `approve` | `{note}` | `{status, event_id}`. 403 for the requester, 409 when the payload or the open documents changed |
| `POST /merge-requests/{id}/reject` | `approve` | `{reason}` | `{status}` |

`Assessment`: `id`, `subject_kind`, `subject_id`, `level`, `gate`, `second_approver_required`, `records`, `kinds`, `risks: [{code, level, records, documents, by_currency, sample}]`, `evidence`, `computed_at`.

Changed responses of existing endpoints: `POST /match-scores/{id}/merge` (`blast`, and 202 with `pending_approval`), `POST /match-scores/bulk-merge` (`held_for_approval`), the write-back request list and detail (`blast`), and the workflow view of a batch (the blast step).

### 13.4 Pruning and value behaviour (lane D)

`api/routes/pruning.py`:

| Method and path | Permission | Request | Response |
|---|---|---|---|
| `GET /systems/{system_id}/dormant` | `view` | `object`, `level`, `eligible`, `status`, `limit`, `after` | `{evidence, items: [Candidate], next, counts}` |
| `POST /dormant/propose` | `analyse` | `{ids}` (1 to 500) | `{proposed, skipped}` |
| `POST /dormant/decide` | `approve` | `{ids, decision: 'approve'|'reject', note}` | `{updated, skipped: [{id, reason}]}` |
| `POST /dormant/draft-batch` | `analyse` | `{ids}` (approved candidates, 1 to 500) | `{batch_id, items}` |

`api/routes/value_behaviour.py`:

| Method and path | Permission | Request | Response |
|---|---|---|---|
| `GET /value-behaviour/{system_id}` | `view` | `field` | `{target, observed: bool, items: [{field, source_value, target_value, basis, behaviour_score, attributes_compared, conflict, detail}]}` |
| `POST /value-behaviour/{system_id}/propose` | `analyse` | `{min_score: 0.85}` | `{proposed, skipped, conflicts}` |

`GET /config-pairing/compare/{system_id}` returns the new status and row fields through the existing route with no route change.

### 13.5 Exposure (`api/routes/exposure.py`, lane C)

| Method and path | Permission | Request | Response |
|---|---|---|---|
| `GET /insights/exposure` | `view` | `version_id` | `{evidence, rows: [{metric, kind, documents, by_currency, amount, currency, check_ids, reason}]}` |
| `GET /insights/exposure/{metric}/documents` | `view` | `version_id`, `limit`, `after` | `{items: [{doc_key, master_key, amount, currency, date, check_ids}], next}` |

---

## 14. Celery tasks

All: `bind=True`, `soft_time_limit` and `time_limit`, idempotent, `workers.db.get_sync_engine()`, tenant set before any query, `{"status": "disabled"}` at once when `MERIDIAN_PROCESS_EVIDENCE` is false. Cross-lane calls use `celery_app.send_task` by name.

| Task | File | Runs when | Limits (soft, hard) |
|---|---|---|---|
| `workers.tasks.process_evidence.build_evidence(tenant_id, system_id, run_id, version_id, token)` | `workers/tasks/process_evidence.py` | Chained after `run_extraction` by `process_evidence.start`. Seals nothing itself (Wave 1 seals the version). Runs `STAGES` in order, each in a savepoint with one DuckDB connection per stage; a failed stage is recorded and the rest still run. Releases the system lock in a `finally`. Final status `done`, or `partial` when a table or a stage is not `ok` | 2 h, 2 h 5 min |
| `workers.tasks.process_evidence.abort(tenant_id, system_id, run_id, token)` | same | `link_error` of the chain | 5 min, 6 min |
| `workers.tasks.process_evidence.schedule_tick()` | same | Beat, Sunday 02:00 UTC. Starts a run for each ABAP system of a tenant with `process_evidence.schedule = 'weekly'` whose lock is free | 10 min, 12 min |
| `workers.tasks.process_evidence.prune_evidence()` | same | Beat, daily 03:30 UTC. Keeps `MERIDIAN_EVIDENCE_KEEP` per system | 30 min, 35 min |
| `workers.tasks.blast.assess(tenant_id, subject_kind, subject_id)` | `workers/tasks/blast.py` | `POST /blast/assess` for a large batch | 10 min, 12 min |
| `workers.tasks.blast.expire_merge_requests()` | same | Beat, hourly | 5 min, 6 min |
| `workers.tasks.fix_mining.mine_rules_from_fixes` (existing) | `workers/tasks/fix_mining.py` | Unchanged schedule. After `mine`, calls `mine_source` for each system with a current evidence run | unchanged |

Stage order: `field_actions`, `field_usage`, `open_documents`, `fix_after_create`, `dormant`, `value_behaviour`. `compute_proven_cost` is not a stage; it reads the current evidence run when a data quality run finishes.

---

## 15. Frontend

No new route. Every feature sits on an existing screen and in an existing journey. Strings go through `t`, `tn` or `lc` with English, German and Japanese entries; no middle dot; tokens only; states built with `Skeleton`, `EmptyState`, `ErrorState` from `@/ui/kit`. Every view that depends on evidence shows one shared line, built once in `frontend/ui/kit` usage by a new small component `frontend/ui/screens/mdm/catalogue/EvidenceLine.tsx`: "From SAP data read on {date}. Documents created before {date} were not read." with the tone `warn` when stale, and, with no run, the empty state of that view.

API clients (new): `frontend/lib/api/v2/process-evidence.ts`, `field-usage.ts`, `blast.ts`, `pruning.ts`, `value-behaviour.ts`, `exposure.ts`, each with a fixture file under `frontend/lib/api/v2/fixtures/` registered in `fixtures/index.ts`.

| # | Feature | Where (existing file) | What is added |
|---|---|---|---|
| 1 | Evidence run | `frontend/ui/screens/mdm/catalogue/DiscoveryHealth.tsx` (route `/mdm/processes`) | A card "Field and document evidence": last read, window, coverage per table family, the action "Read now" (job hairline while running). Loading: `Skeleton lines={3} label="Loading the evidence"`. Empty: heading "No field and document evidence yet", body "Read it once to see who changes which field, and which open documents a change would touch.", action "Read now". Error: heading "The evidence could not be loaded", retry "Try again". |
| 2 | L6 | `frontend/ui/screens/mdm/catalogue/ProcessesScreen.tsx` and `frontend/ui/screens/object-tabs/Processes.tsx` | Expanding an L5 shows a table from a new `frontend/ui/screens/mdm/catalogue/FieldActions.tsx`: field, what happens (Created, Changed, Deleted), transaction, times, records, user groups, last time. One line under a create row: "SAP logs a creation per record, not per field." A link "Written outside the modelled process ({n})" opens the same table for rows with no L5. Loading: `Skeleton lines={4} label="Loading field actions"`. Empty: heading "No field change was logged for this step", body "Change documents of the last {n} months hold no change made in this step." Error with retry. |
| 3 | Blast radius on approval | `frontend/ui/screens/work/Approvals.tsx`, next to `ApproveImpact.tsx` | New `frontend/ui/screens/work/OpenDocuments.tsx`: "Open documents these changes touch", one row per kind with documents and amounts per currency, expandable to the document list. A risk shows as a sentence, for example "12 open payables of 3 vendors are due within 14 days and their bank details change." When a second approver is needed: a banner "A second person must approve this because of open documents" and the extra step in the existing trail. In `warn` mode: "This would need a second approver once the gate is on." Level `unknown`: "Open documents could not be checked: {reason}." Loading: `Skeleton lines={2} label="Checking open documents"`. Empty: "No open document is touched." Error with retry. |
| 4 | Blast radius on send | `frontend/ui/screens/work/BatchSend.tsx` | The 409 sentences of section 7.4 shown in the existing refusal area, with the action "Send back". |
| 5 | Blast radius on a record | `frontend/ui/screens/work/RecordDetail.tsx` | A chip "Open documents: {n}" opening a sheet (`open-documents` in `frontend/ui/sheets.ts`, body in `frontend/ui/screens/work/sheets.tsx`) with the same component. Hidden at zero. |
| 6 | Blast radius on a check | `frontend/ui/screens/object-tabs/Blast.tsx` | Two columns added from the totals: open documents and amounts per currency. |
| 7 | Merges | `frontend/ui/screens/work/Dedup.tsx`, `frontend/ui/screens/mdm/ClusterCompare.tsx` | Before a merge the dry run shows the open documents of the record that will be merged away. A held merge shows "Sent for approval: a second person must approve this merge" and the request state. `frontend/ui/screens/work/Approvals.tsx` lists merge requests in a section "Merges waiting for approval" with approve and reject. Empty: "No merge is waiting for approval." |
| 8 | Fix-after-create rules | `frontend/ui/screens/rules/LearnedReview.tsx` | A source chip "From fixes made in SAP after creation" and an evidence block: "{n} of {m} records created in the last {k} months had this field changed within {d} days", the old and new value when stored, median days, who fixes it by user group, the creating and changing transaction, and "{x} records still hold the old value". Existing states are kept. |
| 9 | Field usage | `frontend/ui/screens/mdm/catalogue/LineageScreen.tsx` (route `/mdm/lineage`) and `frontend/ui/screens/object-tabs/Lineage.tsx` | A view "Field usage" in a new `frontend/ui/screens/mdm/catalogue/FieldUsage.tsx`: `DataTable` with field, state, written by (steps), read by (steps), times written, last written, filled, rules; filter chips by state and "Proposed for exclusion". A row opens the field's actions. Proposals show the reason and evidence with "Approve exclusion" (asks for a note) and "Keep the field". Loading: `Skeleton lines={6} label="Loading field usage"`. Empty: heading "No field usage yet", body "Field usage needs the field and document evidence of this system." with a link to card 1. Error with retry. |
| 10 | Dormant records | `frontend/ui/screens/work/CleaningPlan.tsx` (route `/work`) | A card "Dormant records": counts by object, "{n} can be left out, {m} are blocked by open documents". It opens a sheet (`dormant-records` in `frontend/ui/sheets.ts`) built in a new `frontend/ui/screens/work/Dormant.tsx`: table with record, level, last activity, open documents, not checked; bulk "Propose to leave out", and for the owner "Approve" (note) and "Keep"; on approved rows "Draft a batch that sets the deletion flag". Loading: `Skeleton lines={5} label="Loading dormant records"`. Empty: heading "No dormant record found", body "A record shows here when nothing has happened on it for {n} months and no document is open." Error with retry. |
| 11 | Value mapping by behaviour | `frontend/ui/screens/load/Pair.tsx` (route `/load/compare/[pair]`) and `frontend/ui/screens/load/Maps.tsx` | Status "Behaves the same" with the score, and a warning chip "Same name, different behaviour". A row opens a sheet with the attributes that agree and differ and, when observed, the feature comparison. Origin label "Behaviour" in `Maps.tsx` next to the existing origins. Existing states are kept; an extra line when the target has no observed behaviour: "Compared by configuration only: the target has no transactions yet." |
| 12 | Exposure | `frontend/ui/screens/insights/InsightsScreen.tsx` (the "Proven cost" view) and `frontend/ui/screens/object-tabs/Impact.tsx` | New `frontend/ui/screens/insights/Exposure.tsx`: a card "Open documents on records with errors", one row per metric with documents and amounts per currency, each opening its document list. Caption: "Every amount is the stored value of the documents listed. Amounts are not converted or added together." Loading: `Skeleton lines={3} label="Loading open documents"`. Empty: heading "No open document on a record with errors", or with no evidence "Open documents have not been read for this system." Error with retry. |

Documentation owned by the frontend lane: sections added to `frontend/docs/guide/processes.md`, `lineage.md`, `approvals.md`, `rules.md`, `migration.md` and `work.md`; steps added to `docs/journeys/find-fix-approve-send.md` (open documents and the second approver), `docs/journeys/migration-wave.md` (field usage, dormant records, value mapping) and `docs/journeys/monthly-governance.md` (exclusion and dormancy sign-off), so each feature sits in a journey. Run `npm run help:index`. Playwright: extend `frontend/e2e/journeys-work.spec.ts` on fixtures with a batch that needs a second approver.

---

## 16. Performance budget

| Item | Budget | How it is held |
|---|---|---|
| RFC reads | No call asks for more than one page; no read without a slice, a key IN-list or paging | `evidence_windows.yaml`; test asserts every planned read of the module has `slices`, `via` or paging |
| Evidence extraction memory | Peak worker resident growth under 1.5 GiB while storing 10 million `CDPOS` rows in pages | Page-wise store and masking; test with synthetic pages and `resource.getrusage` |
| Masking | At most 10% added wall time on storing `CDPOS` | Vectorised per page |
| Build | All six stages in at most 15 minutes for 20 million `CDPOS` rows, 2 million `CDHDR` rows, 5 million open items and 10 million document items, with the Wave 1 DuckDB limits (`MERIDIAN_DUCKDB_MEMORY_MB`, spill to disk) | Perf test, marker `perf`, at one tenth scale with a budget of 90 seconds |
| `field_actions` size | At most 500,000 rows per run; above it, user groups are folded per transaction and field and the run notes it | Asserted in the build |
| `open_document_totals` size | One row per master key, organisational key and kind; expected under 3 million rows per run | Index in 4.3 |
| Blast assessment | 5,000 records in at most 2 seconds; one record in at most 100 ms | One SQL join on `(tenant_id, system_id, object, object_id)` |
| Document list | p95 under 800 ms for 50 rows from a 5 million row table | Filter pushed into the Arrow scan; 256 MB cap in the API process |
| Exposure | At most 30 seconds for 400,000 failing records | Postgres join; item read bounded to 1,000 per metric |
| Existing budgets | `tests/checks/test_perf_400k.py` unchanged; batch approval adds at most 2 seconds | No check-engine change in Wave 3 |
| API lists | p95 under 300 ms at 500,000 `field_actions` rows | Indexes in 4.2 |
| Storage | Evidence snapshots: two per system. A 12 month change document window is about 1 GiB of Parquet per 20 million `CDPOS` rows | `prune_evidence` |

---

## 17. Rollback

| Level | Action | Effect |
|---|---|---|
| Gate | `MERIDIAN_BLAST_GATE=off`; restart api and worker | No assessment is computed, no step is appended, merges behave as before. Pending merge requests stay and can still be approved or rejected; nothing new is held. |
| Feature | `MERIDIAN_PROCESS_EVIDENCE=false` | No run starts. Reads return no evidence, the screens show their empty states, L6 is empty, exposure rows are not written. Tables stay. |
| Values | `MERIDIAN_EVIDENCE_VALUES=off` | The next run stores no old or new value. Stored snapshots are removed by `prune_evidence` as new ones arrive, or at once by purging the evidence versions. |
| Proposals | Reject or withdraw | Mined rules, exclusions, dormant candidates and value mappings are proposals; an approved rule is switched off where every learned rule is. |
| A held batch | Switching the gate off does not remove a blast step from a workflow instance that already has it; send the batch back and submit it again. | |
| Schema | `alembic downgrade` to the revision before 220 | Drops 225 to 220 in reverse. `transfer_value_mappings.match_basis` and `evidence`, `write_back_log.blast_assessment_id` and `proven_cost_results.evidence_run_id` are dropped; exposure rows (`metric LIKE 'exposure_%'`) are deleted by the downgrade of 222. Evidence versions are purged first with `process_evidence.prune(keep=0)`. |

No Wave 3 step writes to SAP. The only path to SAP remains an approved fix batch or write-back request.

---

## 18. Acceptance tests

Postgres tests end in `_pg.py`. Each lane's tests live in its own files.

### Spine

| Test | Asserts |
|---|---|
| `tests/test_migration_220_225_pg.py::test_tables_have_forced_rls` | Every new table has forced RLS and a second tenant reads no row |
| `::test_run_delete_cascades` | Deleting a `process_evidence_runs` row removes its rows in every aggregate table |
| `::test_no_user_name_column` | No Wave 3 table has a column whose name holds `user_name` or `username` |
| `tests/test_migration_round_trip_pg.py` (existing) | Upgrade and downgrade leave the schema as before |

### Lane A

| Test | Asserts |
|---|---|
| `tests/test_evidence_plan.py::test_every_field_is_in_the_dictionary` | Every table and field of `EVIDENCE_DATA`, `evidence_windows.yaml` and `evidence_joins.yaml` resolves in the ECC dictionary, and the S/4HANA plan reads status fields from `VBAK` and `VBAP` and neither `VBUK` nor `VBUP` |
| `::test_no_unbounded_read` | Every planned table has slices, a `via` parent or paging; `VBFA` and `ACDOCA` are in no plan |
| `::test_licence_gates_families` | A tenant without `accounts_payable` gets `BSIK` as `not_licensed` |
| `::test_cdpos_row_cap_marks_partial` | The read stops at the cap with coverage `partial` and the date reached |
| `tests/test_evidence_store_pg.py::test_sensitive_values_are_never_stored` | The stored `CDPOS` object holds the mask for a sensitive `FNAME` and the value for another; with values `off` it holds the mask everywhere |
| `::test_erasure_hides_change_documents` | After an erasure of a customer, the `CDHDR` and `CDPOS` rows of that `OBJECTID` are not returned by a read, through the derived key column |
| `::test_evidence_version_is_not_analysable` | The version has the purpose, is not listed as a data quality run, and has a sealed manifest |
| `::test_build_runs_stages_and_survives_one_failure` | A stage that raises is recorded as failed, the others finish, the run is `partial`, the lock is released |
| `::test_prune_keeps_two` | Three runs leave two versions and their aggregates |
| `tests/test_docflow.py::test_edges_from_predecessor_fields` | A requisition, order, receipt, invoice chain and an order, delivery, billing, receivable chain give exactly the edges of section 5.4; a missing table drops only its edges |
| `tests/test_process_evidence_route_pg.py` | Shapes of 13.1; 409 while locked; tenant isolation |

### Lane B

| Test | Asserts |
|---|---|
| `tests/test_field_actions.py::test_change_indicators_map_to_actions` | `I`, `U`, `J`, `E`, `D` give the actions of section 6.1; a create has field `KEY` |
| `::test_counts_roles_and_last_date` | Two users of one group changing one field of three records with one transaction give one row with the right events, records, users and last date |
| `::test_small_group_is_folded` | A group with two users shows as `(small group)` |
| `::test_resolve_l5_by_tcode_and_table` | The three cases of section 6.3 |
| `::test_no_user_name_leaves_the_build` | No written row or API response holds a `USERNAME` value of the fixture |
| `tests/test_process_writer_l6.py::test_l5_gets_l6_with_dq_status` | An L5 carries `l6` entries merging reference fields and change documents, with `source` and `dq_status`; with no evidence `l6` is empty and `l6_evidence` is null |
| `tests/test_fix_after_create.py::test_blank_then_filled_within_window` | A create and a fill three days later counts; a fill after N days does not; a change in the creating document does not |
| `::test_value_corrected_pattern_and_roles` | Old and new value, median days, same-user share and the count by group |
| `::test_left_unfixed_from_master_snapshot` | Objects still holding the old value are counted; with no snapshot the count is NULL and confidence is NULL |
| `::test_masked_or_rare_values_are_not_stored` | A sensitive field and a value under the minimum are stored without values |
| `tests/test_fix_mining_source_pg.py::test_candidates_become_pending_proposals` | The three proposal shapes of section 8.2 with `source = 'source_fixes'` and the evidence keys; a decided proposal is left alone; `mine` still gives its old result |
| `tests/test_field_usage_pg.py::test_states` | Each of the five states from a fixture |
| `::test_exclusion_needs_window_and_coverage` | No proposal with a short window or partial change documents; none for a key field or a hard-constraint field |
| `::test_exclusion_sign_off_by_owner_with_note` | 403 for a non-owner when an owner is set, 400 without a note, `excluded` returns the field after approval |
| `::test_field_lineage_carries_usage` | `GET /lineage/fields` rows carry `usage` when evidence exists and are unchanged when not |
| `tests/test_field_usage_route_pg.py` | Shapes of 13.2; tenant isolation |

### Lane C

| Test | Asserts |
|---|---|
| `tests/test_blast_catalogue.py::test_catalogue_fields_are_in_the_dictionary` | Every table and field of the extended `blast_radius` block and of `blast.RISKS` resolves; the existing route's entries still load |
| `tests/test_blast_totals.py::test_open_conditions_per_kind` | One fixture row open and one closed per kind of section 5.4; only the open one is counted; ECC reads `VBUP.GBSTA`, S/4HANA `VBAP.GBSTA` |
| `::test_amounts_per_currency_signed_never_summed` | Two currencies give two entries; `SHKZG` sets the sign; a blank currency is counted without amount |
| `::test_due_date_uses_the_last_filled_days_field` | `ZBD3T`, then `ZBD2T`, then `ZBD1T` |
| `tests/test_blast_assess_pg.py::test_vendor_merge_with_open_payables_needs_second_approver` | Level `second_approver`, code `merge_open_documents`, counts and amounts |
| `::test_bank_change_before_payment` | Fires with an unblocked item due in the window; not with every item payment-blocked; not with items due later |
| `::test_block_flag_with_open_order`, `::test_payment_terms_is_info_only` | |
| `::test_no_evidence_or_stale_is_unknown` | And `unknown` needs a second approver only under `enforce` for a merge or a listed field |
| `tests/test_blast_gate_pg.py::test_enforce_appends_step_and_needs_a_third_person` | A risky batch gets the blast step; the requester and the first approver are both refused on it; a third user approves and the batch is approved |
| `::test_warn_changes_nothing_but_records` | Batch approved by one approver; an audit row `blast.would_hold` |
| `::test_send_refused_when_open_documents_appear_after_approval` | 409 with the sentence |
| `::test_risky_merge_becomes_a_request` | 202, no merge event, a pending request; approval by another user merges with the frozen payload; approval by the requester is 403; a changed payload is 409 |
| `::test_bulk_and_automatic_merge_skip_risky_pairs` | Counted as `held_for_approval`, not merged |
| `::test_direct_writeback_carries_assessment` | The request detail has `blast`; under `enforce` approval without the confirmation is 409 |
| `tests/test_blast_documents.py::test_list_is_bounded_and_matches_total` | The paged list sums to the total; limit above 200 is refused; a purged snapshot is 410 |
| `tests/test_exposure_pg.py::test_every_amount_has_documents` | For every exposure row, the amount per currency equals the sum of the listed documents |
| `::test_no_amount_for_count_only_kinds_or_missing_coverage` | No row for a kind without coverage; no amount where the kind has no amount field |
| `::test_purged_evidence_hides_the_amount` | `amount: null`, reason `evidence_purged` |
| `::test_existing_metrics_unchanged` | The four metrics of `proven_cost.compute` give the same rows as before |
| `tests/test_blast_perf_pg.py::test_5000_records_within_budget` (perf) | Section 16 |
| `tests/test_blast_route_pg.py`, `tests/test_exposure_route_pg.py` | Shapes of 13.3 and 13.5; tenant isolation |

### Lane D

| Test | Asserts |
|---|---|
| `tests/test_pruning_pg.py::test_record_with_open_document_is_not_eligible` | Blockers list the kind and count |
| `::test_inactive_record_without_documents_is_eligible` | With all coverage `ok` |
| `::test_missing_coverage_blocks_and_is_named` | `eligible` false and `not_checked` filled; a material with only `goods_movements` not checked can be eligible |
| `::test_record_needs_all_extensions_eligible` | |
| `::test_dormant_config_value_with_open_document_is_blocked` | |
| `::test_approval_rechecks_open_documents` | A candidate that gained an open document is refused with the count |
| `::test_draft_batch_sets_only_deletion_flags` | Items hold the flag fields of section 10.3 and nothing else; the batch is a draft |
| `tests/test_value_behaviour.py::test_configured_similarity_ignores_key_and_description` | |
| `::test_observed_similarity_per_feature` | Equal profiles score 1; one differing rate lowers the mean by its share |
| `::test_fields_are_in_the_dictionary` | `FIELDS` and their context fields resolve |
| `tests/test_config_pairing_behaviour_pg.py::test_behaviour_match_needs_margin_and_attributes` | No match under five attributes or with a close runner-up |
| `::test_same_name_different_behaviour_is_a_conflict_not_a_proposal` | A queue item, no proposed mapping |
| `::test_existing_statuses_unchanged_without_behaviour` | Rows that matched by key or description before still do |
| `tests/test_pruning_route_pg.py`, `tests/test_value_behaviour_route_pg.py` | Shapes of 13.4; tenant isolation |

### Lane E

| Test | Asserts |
|---|---|
| `frontend/ui/screens/mdm/catalogue/FieldActions.test.tsx`, `FieldUsage.test.tsx` | Loading, empty, error and filled states; the create line; the exclusion note prompt |
| `frontend/ui/screens/work/OpenDocuments.test.tsx` | Each level; the `warn` sentence; amounts per currency never added; the `unknown` reason |
| `frontend/ui/screens/work/Dormant.test.tsx`, `frontend/ui/screens/insights/Exposure.test.tsx` | States; blocked rows; the caption |
| `Approvals.test.tsx`, `BatchSend.test.tsx`, `Dedup.test.tsx`, `LearnedReview.test.tsx`, `Pair.test.tsx`, `Maps.test.tsx`, `Blast.test.tsx`, `DiscoveryHealth.test.tsx` (extended) | The additions of section 15 |
| `frontend/lib/api/v2/fixtures/fixtures.test.ts` (existing) | New fixtures registered |
| Existing gates | `npm run lint:tokens`, `node scripts/i18n-extract.mjs`, the middle dot test, `lib/v2/help.test.ts` |
| `frontend/e2e/journeys-work.spec.ts` (extended) | On fixtures: a batch shows open documents, needs a second approver, and is approved by another user |

---

## 19. Build lanes

One short serial step, then five lanes in separate worktrees. File ownership is disjoint. A lane that needs a change in a file it does not own stops and reports it.

### 19.1 Step 0: spine (one agent, merges first)

Owns:

- `db/migrations/versions/220_process_evidence_runs.py` to `225_fix_after_create_patterns.py` (provisional numbers; each `down_revision` the one before), `db/schema.py`
- `api/config.py`, `.env.example`, `api/services/automation_settings.py`
- `api/main.py` (six routers), `workers/celery_app.py`, `workers/scheduler.py` (three beat entries)
- Stubs with the exact signatures of this document and `NotImplementedError` bodies (routers empty, tasks return `{"status": "disabled"}`): `api/services/process_evidence/__init__.py` (with `STAGES` complete), `api/services/process_evidence/docflow.py`, `api/services/process_discovery/field_actions.py`, `api/services/field_usage.py`, `api/services/blast.py`, `api/services/pruning.py`, `api/services/value_behaviour.py`, `api/routes/process_evidence.py`, `api/routes/field_usage.py`, `api/routes/blast.py`, `api/routes/exposure.py`, `api/routes/pruning.py`, `api/routes/value_behaviour.py`, `workers/tasks/process_evidence.py`, `workers/tasks/blast.py`
- `tests/test_migration_220_225_pg.py`
- `CLAUDE.md` (migration head and counts)
- Confirms assumption W2-1 against the merged Wave 2 code and records the entry point, or its absence, in the pull request

### 19.2 Lanes

**Lane A: evidence extraction and run** (section 5)

- `sap/extraction_plan.py`, `sap/extraction_registry.py`, `sap/dictionaries/evidence_windows.yaml`, `sap/dictionaries/evidence_joins.yaml`
- `workers/tasks/run_extraction.py` (the store hook of 5.3 only)
- `api/services/process_evidence/__init__.py`, `api/services/process_evidence/docflow.py`
- `workers/tasks/process_evidence.py`, `api/routes/process_evidence.py`
- `api/services/process_discovery/__init__.py` (`_NOT_LICENSABLE`)
- `api/services/subject_requests.py`, `api/services/purge.py`, `api/routes/retention.py` (the new tables keyed by a record, and the evidence versions)
- `tests/checks/test_joins_valid.py` (extension), `tests/test_evidence_plan.py`, `tests/test_evidence_store_pg.py`, `tests/test_docflow.py`, `tests/test_process_evidence_route_pg.py`

**Lane B: change document intelligence** (sections 6, 8, 9)

- `api/services/process_discovery/field_actions.py`, `api/services/process_discovery/events.py`
- `api/services/process_writer.py`, `api/routes/business_process.py`
- `api/services/fix_mining.py`, `workers/tasks/fix_mining.py`
- `api/services/field_usage.py`, `api/services/field_lineage.py`, `api/routes/lineage.py` (the `/fields` handler only), `api/routes/field_usage.py`
- The tests listed for lane B

**Lane C: open documents, the gate, exposure** (sections 7, 12)

- `sap/lineage_model.yaml` (the `blast_radius` block), `api/services/lineage.py` (loading the new keys only)
- `api/services/blast.py`, `api/routes/blast.py`, `workers/tasks/blast.py`
- `api/services/workflow.py`, `api/routes/remediation.py` (`batch_facts`), `api/routes/writeback.py`, `api/routes/golden_writeback.py`, `api/routes/merge_explain.py`, and the match rule executor's automatic merge path
- `api/services/proven_cost.py`, `workers/tasks/compute_proven_cost.py`, `api/routes/exposure.py`
- The tests listed for lane C

**Lane D: pruning and value behaviour** (sections 10, 11)

- `api/services/pruning.py`, `api/routes/pruning.py`
- `api/services/value_behaviour.py`, `api/routes/value_behaviour.py`, `api/services/config_pairing.py`
- The tests listed for lane D

Lane D reads `open_document_totals` and calls `blast.catalogue` through the spine's signatures; while lane C is in flight it tests against rows it inserts itself.

**Lane E: frontend** (section 15)

- Everything under `frontend/` named in section 15, and the three journey files under `docs/journeys/`

Builds on fixtures against the response shapes of section 13.

Two files have two readers but one owner: `api/routes/lineage.py` belongs to lane B (lane C does not touch the existing blast route; its new endpoints are in `api/routes/blast.py`), and `api/services/lineage.py` belongs to lane C (lane B does not need it).

### 19.3 Merge order

1. Spine
2. Lane A
3. Lane C (rebased on A)
4. Lane B and lane D, in either order (each rebased on A; D also on C)
5. Lane E, last, so its end-to-end run sees the real response shapes

No lane adds a migration. A schema change found during a lane is reported and added by the integrator after 225.

After the last merge, on the first customer system: run one evidence read out of hours, read the coverage, keep `MERIDIAN_BLAST_GATE=warn` for two weeks and review the `blast.would_hold` audit rows, then switch to `enforce`.

---

## 20. Open decisions, and the choice made

| # | Question | Choices | Choice made in this specification |
|---|---|---|---|
| 1 | `VBFA` is not in the dictionary bundle | (a) Derive the sales flow from predecessor fields in the bundle. (b) Add `VBFA` to the bundle with `scripts/build_ddic_bundle.py VBFA` (a developer-time fetch) and read it. | (a). The flow needed for open documents and follow-on rates is covered by `LIPS`, `VBRP`, `VBRK` and `EKBE`. (b) is a small follow-up once the owner approves the bundle addition; `docflow.edges_sql` then gains one more source and nothing else changes. |
| 2 | S/4HANA open items: `ACDOCA` open-item view or the compatibility views | (a) `BSID` and `BSIK` when the connected system's dictionary has them. (b) `ACDOCA` with open-item fields confirmed against a live S/4HANA dictionary. | (a). No open-item field of `ACDOCA` is in the bundle, so none is cited. Lane A must confirm on a live S/4HANA system that the table reader returns `BSID` and `BSIK` (the process-event planner treats dictionary category `VIEW` as a gap; the evidence planner must accept these two). If the read is refused, coverage is `not_read`, no payable or receivable amount is shown, and (b) becomes the next step with the field list taken from that system's dictionary. |
| 3 | Field reads from field status and screen configuration | (a) Reads from the reference model and the rules only. (b) Decode `T077D`, `T077K`, `T004F` status strings. | (a). The bundle has no table that maps a status string position to a field. |
| 4 | What "role" means | (a) User group and user type from `USR02`. (b) Role assignments. | (a). No role assignment table is in the bundle. |
| 5 | Gate default | `off`, `warn`, `enforce` | `warn`, then `enforce` after review, for the reason Wave 1 starts carry-forward in shadow: it holds real work. |
| 6 | Open documents cannot be checked (no evidence, stale, table not read) | (a) Treat as needing a second approver for merges and listed fields. (b) Treat as information only. | (a) under `enforce`. A gate that passes when it is blind is not a gate. |
| 7 | Effect of an approved field exclusion | (a) Record and show it. (b) Also switch off rules that read only that field. (c) Also drop the field from load mappings. | (a). (b) and (c) change check and load results and belong with the waves that own them; `field_usage.excluded` is the interface they will call. |
| 8 | Goods movements for material dormancy | (a) Not read; stock, orders and production orders are checked and the gap is stated. (b) Read `MSEG` or `MATDOC` movement dates. | (a). Movement tables are the largest in the system and one date per material does not justify the read in this wave. |
| 9 | Effect of an approved dormant record | (a) Scope it out, write nothing. (b) Set the deletion flag in SAP. | (a) by default; (b) only as an explicit draft batch that goes through the normal approval. |
| 10 | Window for documents | 24 or 60 months | 24, the window the data quality extraction already uses. An open document created earlier is not seen, and every answer states the window start. Raising `MERIDIAN_EVIDENCE_DOC_MONTHS` is a setting, at the cost of extraction time. |
| 11 | Old and new values of change documents | (a) Store them masked for sensitive fields. (b) Store none. | (a). Without values, fix-after-create can say that a field is changed but not to what. (b) is one setting. |
| 12 | Evidence schedule | `off`, `weekly` | `off` until the first read has been watched on the customer's system; then `weekly`. |
| 13 | Where a risky merge waits | (a) The workflow engine, as a new object kind. (b) A table of its own with its own approve route only. | (a). It gives merges the delegation, escalation and notification that fix batches already have. `merge_requests` holds only the frozen payload. |
| 14 | Wave 2 precision gate interface | Unknown at design time | Assumption W2-1 in section 8.3: one call site, `fix_mining.store`. The spine confirms it. |
