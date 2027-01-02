---
title: Load layer architecture
author: NXT Jidoku
date: 2027-01-02
scope: branch feat/sap-load-complete and its docs follow-up; every path is relative to the repository root
---

# Load layer architecture

Author: NXT Jidoku.

This is the first document to read about how Meridian writes data into an SAP destination. It describes the load
contract as ten stages, the code behind each stage, the guards that stand in front of every write, and how each
destination implements the stages. Every file, function and route named here was checked against the code on this
branch. Line numbers are given where they help and can drift by a few lines as the code changes. SAP object, API and
table names appear only as the code names them, with the code's own citation; the SAP sources behind them are the
reference tags `[R1]` to `[R14]` in the source register, [gaps.md](gaps.md). Routes are under `/api/v1`.

## The load contract

```mermaid
flowchart LR
    E[1 Extract] --> C[2 Canonical]
    C --> CL[3 Clean]
    CL --> TM[4 Target map]
    TM --> R[5 Target rules]
    R --> D[6 Dry run]
    D --> A[7 Approve]
    A --> G{Shared guards}
    G -- refused --> X[Nothing sent]
    G -- passed --> D2[Dry run again at send time]
    D2 -- errors --> X
    D2 -- ok --> L[8 Load]
    L --> RC[9 Reconcile]
    RC --> U[10 Undo plan]
    U -. new approval .-> A
```

The stages exist for every destination, and one registry says how each destination meets each of them. The table
under "Destinations across the stages" shows where each stage lives per destination.

### The destination registry

`api/services/migration/destinations.py` holds one class per destination: `SuccessFactors`, `CockpitStaging`,
`BapiWriteback`, `EwmFile`, `S4HanaCloud`, `Btp`, `Ariba`, `Concur` and `Fieldglass`, registered in `REGISTRY` under
the names `successfactors`, `staging`, `bapi`, `ewm_file`, `s4hana_cloud`, `btp`, `ariba`, `concur` and `fieldglass`.
For each of the ten stages (`STAGES`) a class sets exactly one of three things:

- a method, when the stage runs in the class itself (dry run, load and reconcile of S/4HANA Cloud, BTP, Ariba,
  Concur and Fieldglass; the load of the Migration Cockpit staging tables);
- `Delegated(ref, note)`, when the stage is implemented once elsewhere, with `ref` the importable function that does
  it (the analysis run for extract and clean, a mapping pack for the canonical model, the SuccessFactors move, the
  staging and BAPI routes, the target-rules route);
- `NotApplicable(reason)`, when the stage does not exist for the destination, with the reason (for example the EWM
  load, which is the customer's own upload, and every undo SAP documents no reversal for).

The base class sets no stage, so a new destination that leaves one out fails `tests/test_destination_contract.py`,
which also imports every `Delegated` ref. `GET /runs/{run_id}/load` shows the same contract for a run's target.

Destination choice is a lookup, not a branch on `system_type`: `get(name)`, `for_system(system_type)`,
`run_destination(system_type)` (the destination a run's records load into) and `rules_for(system_type)` (the
destination whose rule source generates a system's target rules). `POST /systems/{system_id}/target-rules` and its
dry run pick the generator from `rules_for(...).rules_source` (`GENERATORS` and `CHECKS` in
`api/routes/sf_target_rules.py`). A refusal inside the registry raises `LoadRefused`, a `LiveWriteRefused` with an
HTTP status and the reason, so the same code answers in a request and in the worker.

The Migration Cockpit staging writer (`api/services/migration/staging_load.py`) is registered as the `staging`
destination. Its dry run, reconcile and test run keep their own routes; its load runs in the worker like the others
(section "ECC and S/4HANA on-premise: Migration Cockpit staging tables").

### The load ledger, approved payloads and reconciliations

Migration `264_load_contract.py` adds four tables, each with ENABLE and FORCE ROW LEVEL SECURITY:

- `load_records`: one row per record per run per destination (object, key, operation, status, HTTP code, message,
  the destination's key, a Concur provision id, the sha256 of the approved payload the record went in, the
  Fieldglass upload file and the job). No field value. It replaces `s4_load_records`, `cloud_load_records`,
  `fieldglass_uploads` and the audit-only record of a staging load. The migration copies every row of those tables
  (a Fieldglass file becomes one row carrying its record count; a staging load's audit row becomes one row per
  staging table it reached) and leaves `s4_load_records`, `cloud_load_records` and `fieldglass_uploads` as views of
  `load_records` with their old columns, for one release. The SuccessFactors move keeps `move_record_status`, read
  through the same interface (`load_ledger.records`).
- `load_payloads`: the records a dry run checked, stored under their sha256 (the `records_sha256` the approver
  approves). The approval (`decide_load_approval`) pins the payload. A read checks the body against its sha256.
- `load_reconciliations`: every reconciliation, per run and destination. `migration_runs.staging_reconcile` still
  holds the newest of any destination for the screens that read it.
- `load_jobs`: each load the worker runs, with a partial unique index that allows one queued or running job per run
  and destination.

The functions are in `api/services/migration/load_ledger.py`. One hash names a payload everywhere:
`sap.cloud_layouts.records_hash` (sha256 of the records as sorted JSON), which `sap/s4_load.py` and
`sap/fieldglass.py` now import rather than define.

### The route family

`api/routes/loads.py` serves every destination under `/runs/{run_id}/load/{destination}`:

| Method and path | Permission | What it does |
|---|---|---|
| `GET /runs/{run_id}/load` | view | the run's target, its destination and the ten stages of each destination of that system type |
| `POST .../{destination}/dry-run` | export | the target rules on the records; stores the records and the approval record |
| `POST .../{destination}/load` | apply | the request-time gate and four eyes, then a queued job (202) |
| `GET .../{destination}/jobs/{job_id}` | view | the job: queued, running, then the result or the refusal |
| `GET .../{destination}/records` | view | the per-record ledger (and the files, for Fieldglass) |
| `POST .../{destination}/reconcile` | apply | reads the approved records of the last load back and compares |
| `GET .../{destination}/reconciliations` | view | the destination's reconciliations, newest first |
| `POST .../{destination}/undo` | apply | 409 with the route that plans the undo, or 422 with why there is none |

A stage the destination delegates answers 409 naming the code that runs it; a stage that does not apply answers 422
with the reason. The old routes of `api/routes/s4_load.py`, `cloud_load.py` and `fieldglass_load.py` stay as aliases:
same paths, same request bodies, a `Deprecation: true` header and a `Link` to the new route, and `deprecated: true` in
the OpenAPI document. Their handlers call the functions of the new family. The frontend clients
(`frontend/lib/api/v2/s4load.ts`, `cloudload.ts`, `fieldglass.ts`) call the new family through
`frontend/lib/api/v2/loads.ts`.

### Loads run in the worker

`POST .../load` checks the server flag, the sandbox and the approval of exactly these records at request time, then
records a `load_jobs` row and sends `workers.tasks.run_destination_load.run_destination_load`. The task claims the
job once (queued to running; a redelivered task finds it claimed and sends nothing), reads the approved payload by
its sha256, and calls the destination's `load`, which passes the whole live-write gate again at send time
(`live_write_gate.opened`, with the run's advisory lock), writes one ledger row per record and commits. The outcome
goes on the job, in the audit log (method `TASK`) and in the job registry (`api/services/jobs.py`, kind `load`), whose
SSE stream the screens already follow. The task is not re-run when its worker is lost, since a send may already have
reached the destination; a job left queued or running past twice the task's time limit is failed with status 504 on
the next request, and its records without an answer are reconciled before anything is sent again.

### 1. Extract

- What it does: reads the source into frames. An analysis run extracts the current records of the chosen modules; a
  SuccessFactors move reads a full-history download, never the latest analysis.
- Code: `POST /migration/analyze` (`api/routes/migration.py:158`) queues `workers.tasks.run_migration.run_migration`.
  `POST /migration/runs/{run_id}/extract-target` (`api/routes/migration.py:656`) extracts the target for a later
  reconciliation. The move reads its source in `_prepare` (`workers/tasks/run_instance_move.py:92`) through
  `full_history_version`, or through a file or database profile when the plan has one. Module scope per system type is
  `MODULES_BY_SYSTEM` in `sap/extraction_plan.py`; the ABAP system types are `ABAP_SYSTEM_TYPES`
  (`sap/extraction_plan.py:57`: `ecc`, `s4hana_onprem`, `ewm`).
- Guard: module licensing (`enforce_licensed_modules`, `licensed_module()` on every migration router) and the
  permission on each route (`analyse`, `trigger_sync`). Extraction never writes to a system.

### 2. Canonical

- What it does: maps one source shape into a canonical model that names no destination.
- Code: `api/services/migration/mapping_packs.py`: `to_canonical` (line 821), `validate` (329), `apply` (1168),
  `consistency` (1194). Canonical models are `sap/dictionaries/mapping_packs/canonical_<model>.yaml` (`hr`,
  `business_partner`, `material`, `finance`, `documents`, `operations`). Tenant edits of a pack are kept in table
  `mapping_packs` (migration `244_mapping_packs.py`) and served by `api/routes/mapping_packs.py`
  (`GET`, `PUT /migration/mapping-packs/{pack_id}`, `POST .../{pack_id}/validate`).
- Guard: `mapping_packs.validate` reports an unknown source field, canonical name, target entity or property as an
  error and never drops a value; every value carries its provenance (`source:`, `default`, `derived:`, `template`).

### 3. Clean

- What it does: runs the rule engine on the extracted or canonical records and applies approved fixes.
- Code: the analysis run's rule checks (`checks/`), the remediation fix batches (`api/routes/remediation.py`), and for
  a cleansed SuccessFactors move `instance_move.cleanse` (`api/services/migration/instance_move.py:1750`), which takes
  high-confidence rule proposals, lets steward and workbook values win, and logs every changed cell
  (`GET /migration/move/runs/{run_id}/cleansing-log`).
- Guard: no value is invented and no row is dropped; a record still failing is loaded as it is and listed.

### 4. Target map

- What it does: turns canonical tables into destination-shaped rows and gives the load order.
- Code: `mapping_packs.to_target` (line 1011), `target_map` (123), `entity_order` (240),
  `offline_catalogue` (203); target maps are `sap/dictionaries/mapping_packs/targets/*.yaml`. The Migration Cockpit
  object registry and cross-object order are in `api/services/migration/move_join.py` (`OBJECTS`, `object_order`,
  `findings`, `reconcile`). SuccessFactors wave order is `SF_MOVE_STAGES` (`instance_move.py:36`), built into a plan by
  `build_move_plan` (335).
- Guard: `_check_load_order` and `_check_entity` in `mapping_packs.validate` check entities and properties against the
  destination catalogue.

### 5. Target rules

- What it does: generates rules from the destination's own catalogue (not the source's) and stores them per system.
- Code: see "Target rules store" below. Generation is `POST /systems/{system_id}/target-rules`
  (`api/routes/sf_target_rules.py:143`); Fieldglass has its own `POST /systems/{system_id}/fieldglass/target-rules`
  (`api/routes/fieldglass_load.py:228`).
- Guard: each dry run compares the stored `metadata_hash` with the current catalogue and marks the result `stale`
  when they differ.

### 6. Dry run

- What it does: runs the stored target rules (and, for ABAP staging, the staging-table validation) on the exact
  records to be sent. Nothing is sent. The dry run stores the sha256 of what it checked on the run
  (`migration_runs.staging_filled`), which is what the approver approves.
- Code, per destination: `POST /migration/move/plans/{plan_id}/preflight` (SuccessFactors, worker
  `preflight_move`, `workers/tasks/run_instance_move.py:383`) and a dry-run move run (`dry_run_findings`,
  `instance_move.py:1887`); `GET /migration/runs/{run_id}/staging` and `POST .../staging/filled`; `POST
  /writeback/batches/{batch_id}/check` (BAPI simulate); `POST /runs/{run_id}/load/{destination}/dry-run` for
  S/4HANA Cloud, BTP, Ariba, Concur and Fieldglass (the older `POST /migration/runs/{run_id}/s4-load`, `.../cloud-load`
  and `.../fieldglass/dry-run` are deprecated aliases); `POST .../ewm/file/check`. The dry run also stores the checked
  records in `load_payloads` under the sha256 the approver sees. A generic check is `POST
  /systems/{system_id}/target-rules/dry-run` (`api/routes/sf_target_rules.py:180`).
- Guard: a high-severity target rule failure sets `ok` false, and a load refuses while `ok` is false.

### 7. Approve

- What it does: a second user approves exactly what was dry-run.
- Code: `POST /migration/runs/{run_id}/load-approval` (`api/routes/migration.py:943`, table `load_approvals`,
  migrations `180_load_approvals.py` and `253_filled_workbook_approval.py`); `POST
  /migration/move/plans/{plan_id}/live-approval` (`api/routes/instance_move.py:427`, table `move_plan_approvals`,
  bound to `plan_hash`, `instance_move.py:1703`); `POST /remediation/batches/{batch_id}/approve`
  (`api/routes/remediation.py:455`) for BAPI batches; `POST /change-requests/{request_id}/decide` for BAPI creates.
- Guard: `check_load_decision` (`api/routes/migration.py:864`): the preparer never decides, one decision per run or
  per workbook, a rejection needs a comment. The send-time checks are in the next section.

### 8. Load

- What it does: sends the records, one ledger row per record (per file for Fieldglass).
- Code: per destination, below. SuccessFactors and BAPI loads run in resumable Celery workers; S/4HANA Cloud, BTP,
  Ariba, Concur, Fieldglass and the Migration Cockpit staging load (`hana_sql`, `function_module`) run in
  `workers/tasks/run_destination_load.py` (see "Loads run in the worker"). A staging test run still answers in the
  request; the `cockpit_file` hand-off writes nothing and stays a download.
- Guard: the shared guards below, applied at request time and again at send time.

### 9. Reconcile

- What it does: reads the loaded records back from the destination by key and compares field by field.
- Code: SuccessFactors `POST /migration/move/plans/{plan_id}/reconcile` (worker `reconcile_move`, logic in
  `api/services/migration/reconcile.py`: `reread`, `reconcile_records`); ABAP `GET /sap-loads/{kind}/{load_id}/reconcile`
  (`api/routes/sap_load_reconcile.py:206`, kinds `writeback`, `change_request`, `staging`) and `POST
  /migration/runs/{run_id}/staging/reconcile`; `POST .../s4-load/reconcile`, `.../cloud-load/reconcile`,
  `.../fieldglass/reconcile`, `.../ewm/reconcile`, and for the registry destinations `POST
  /runs/{run_id}/load/{destination}/reconcile`. All ABAP and cloud reconciles return the shape of
  `sap_reconcile.Plan` (`sap_reconcile.public` is the capped answer). The registry destinations compare the approved
  payload of the run's last load, read from `load_payloads`; records a caller sends are only a cross-check and are
  refused unless they hash to that payload. Each result is kept in `load_reconciliations`.
- Guard: reconcile reads only. The cloud and staging reconciles call `target_refusal(..., write=False)`, so they never
  read a PRD target or the source.

### 10. Undo

- What it does: plans the reversal from the reconciliation; an undo is never executed without a new approval.
- Code: SuccessFactors keeps before-images (`take_before_image`, `workers/tasks/run_instance_move.py:704`, table
  `move_before_images`, migration `249_move_before_images.py`; `reconcile.before_image`, `undo_plan`, `undo_steps`) and
  runs an undo as a new move run behind `POST /migration/move/reconciliations/{recon_id}/undo-approval` and `.../undo`.
  ABAP: `POST /sap-loads/{kind}/{load_id}/undo` (`api/routes/sap_load_reconcile.py:224`) writes the undo plan as a new
  draft write-back batch (proposal source `undo`), which then needs its own approval and send.
- Guard: a record that cannot be undone is listed with its reason (`Plan.stick`); for example `sap_reconcile.STAGING`
  (`sap_reconcile.py:82`), `s4_load.NO_UNDO` (`sap/s4_load.py:485`), `fieldglass.NO_UNDO` (`sap/fieldglass.py:412`).

## Guards on live writes

Each guard is one function or setting. They are not applied uniformly (see Known limits); the table shows which
write paths call each one.

| Guard | Where | SF move | Staging | BAPI batch | BAPI create | S/4 Cloud | Ariba, Concur | Fieldglass |
|---|---|---|---|---|---|---|---|---|
| Live write-back switch, off by default | `live_writeback_enabled`, env `MERIDIAN_LIVE_WRITEBACK_ENABLED` (`api/config.py:178`) | route and worker | route | route and worker | worker | route | route | route |
| Sandbox hold | `held_back` / `held_back_sync` (`api/services/sandbox.py:61,69`) | route and worker | route | route and worker | worker | route | route | route |
| Source differs from target; target flagged `migration_target` | `check_safety` (`api/services/migration/instance_move.py:1693`) | yes | yes | no | no | yes | yes | yes |
| Target is not PRD (`sap_systems.environment`) | `target_refusal` (`api/services/migration/staging_load.py:186`), which also calls `check_safety` | no | yes | no | no | yes | yes | yes |
| Four-eyes on the plan or run | `check_live_approval` (`instance_move.py:1711`) | yes, bound to `plan_hash` | yes, real load only | batch approval, approver differs from sender, `items_sha256` equals `approved_sha256` (`_send_guards`, `api/routes/writeback.py:869`) | change-request workflow | via the next row | via the next row | via the next row |
| Four-eyes on exact bytes | `check_workbook_approval` (`api/routes/migration.py:878`) on `records_sha256` or the workbook sha256 | no | filled workbook | no | no | yes | yes | yes |
| Auth preflight, one ping, never retried | `auth_preflight` (`instance_move.py:1723`) | yes | yes | no | no | yes | yes | yes |
| Dry run again at send time | per destination | approval voided if plan or pre-flight change | validate and test run every table before the first write | per-record simulate (`write_record`, `sap/bapi_writeback.py:728`) | simulate (`sap/bapi_create.py`) | `_dry` in `_load_work` | `_dry` in `_load_work` | `_dry` in `_load_work` |

Notes on the table, read from the code:

- The SuccessFactors move does not call `target_refusal`, so it has no PRD refusal; it relies on `check_safety`'s
  `migration_target` flag. Its route gate is `_require_live_gates` (`api/routes/instance_move.py:390`) and its
  send-time re-check is `_live_refusal` (`workers/tasks/run_instance_move.py:478`). It also refuses a live run when no
  before-image could be taken.
- The BAPI write-back and create paths write approved fixes to the system the fix came from, so neither calls
  `check_safety` nor a PRD check. Their send guards are the batch approval hash, the approval age
  (`APPROVAL_TTL_DAYS`), the blast gate (`api/services/blast.py`) and the per-record stale check in `write_record`,
  which skips a record whose SAP value changed since extraction.
- A staging test run (`IV_TESTRUN = 'X'`) passes every guard except four-eyes, which only a real load needs.

## Shared reconcile shape

`sap_reconcile.Plan` (`api/services/migration/sap_reconcile.py:96-122`) collects per-record rows (`record_key`,
`module`, `sent_status`, `found`, `diff_fields`, `unreadable_fields`), undo items and the keys that cannot be undone,
grouped by reason. `Plan.out(kind)` returns `{summary, records, undo: {items, not_undoable, notes}}`; `counts` (line
257) and `api/routes/sap_load_reconcile.py` `_public` cap the records for the response. It is used by
`reconcile_changes`, `reconcile_creates`, `reconcile_staging`, `reconcile_bins` and `reconcile_quants` in the same
module, and by `sap/s4_load.py` `reconcile` (489), `sap/ariba_load.py` `reconcile` (286), `sap/concur_load.py`
`reconcile` (592) and `sap/fieldglass.py` `reconcile` (416). The HTTP response model is `StagingReconcileOut`
(`api/routes/staging_load.py`). The SuccessFactors reconcile (`api/services/migration/reconcile.py`) has its own shape,
stored in `move_reconciliations`.

## Target rules store

- Table `sf_target_rules` (migration `243_sf_target_rules.py`, RLS forced), one row per system and set or table, with
  `rules`, `metadata_hash`, `params` and `gaps`. Despite the name it holds the rules of every destination type.
- `api/services/sf_target_rules_store.py`: `DELETE_SQL`, `INSERT_SQL`, `SELECT_SQL`, `rows`, `read`, `load`,
  `values_of`.
- `api/routes/sf_target_rules.py`: `GET` and `POST /systems/{system_id}/target-rules`, `POST
  .../target-rules/dry-run`, the S/4HANA Cloud service documents (`/systems/{system_id}/service-documents`, table
  `s4_service_documents`, migration `252_s4_service_documents.py`) and `GET /systems/{system_id}/s4-catalogue`. The
  generator is chosen by system type: `FILE_LAYOUTS` (`ariba`, `concur`; `LAYOUT_HASH` names the layout version),
  `s4_target_rules.is_s4_cloud` (`ODATA_TARGETS = ("s4hana_cloud", "btp")`, `sap/s4_target_rules.py:146`),
  `ddic_target_rules.is_abap`, else SuccessFactors.
- Generators: `sap/sf_target_rules.py` (`generate`, `dry_run`, `step_findings` from the cached `$metadata` and live
  values); `sap/ddic_target_rules.py` (`generate`, `scope`, `staging_tables`, `config_rows`, `values_from_config`,
  `metadata_hash` `ddic:<snapshot id>` or `ddic:bundle`); `sap/s4_target_rules.py` (`generate`, `value_lists`);
  `sap/cloud_layouts.py` (`generate`, `dry_run` over the Ariba and Concur layouts); `sap/fieldglass.py`
  (`generate`, `dry_run` over the stored connector layouts).

## Mapping packs and target maps

Packs in `sap/dictionaries/mapping_packs/` and the target map each names:

| Pack | Canonical model | Target map |
|---|---|---|
| `sf_to_sf`, `sap_hcm_infotypes`, `spreadsheet_sf_import`, `generic_hr_csv` | `hr` | `targets/successfactors.yaml` |
| `ecc_customer_vendor`, `sap_business_partner` | `business_partner` | `targets/sap_master_data.yaml` (slice M1) |
| `sap_material` | `material` | `targets/sap_material.yaml` (M2) |
| `sap_finance` | `finance` | `targets/sap_finance.yaml` (M3) |
| `sap_documents` | `documents` | `targets/sap_documents.yaml` (M4) |
| `sap_operations` | `operations` | `targets/sap_operations.yaml` (M5) |

Other target maps: `ariba_supplier.yaml` (53 lines), `sap_hcm.yaml` (230), `s4hana_cloud.yaml` (40), `btp.yaml` (13)
and `api_business_partner.yaml` (21, a written gap). The slice letters are `move_join.SLICE`
(`api/services/migration/move_join.py:124`). `move_join.OBJECTS` (line 59) holds the Migration Cockpit objects per
target map as a Python dict; the target YAMLs carry `load_order` but no object list. SuccessFactors order is code
(`SF_MOVE_STAGES`); `targets/successfactors.yaml` has no `load_order`.

## Destinations

### SuccessFactors (move plan)

- Service: `api/services/migration/instance_move.py` (pure functions; connector, store and checks passed in):
  `build_move_plan`, `dry_run_findings`, `metadata_issues`, `cleanse`, `load` (line 1989), `delta_records`,
  `check_safety`, `check_live_approval`, `auth_preflight`. Reconcile and undo: `api/services/migration/reconcile.py`.
- Routes: `api/routes/instance_move.py`, prefix `/migration/move`: `POST /plans`, `POST /plans/{plan_id}/preflight`,
  `GET|POST /plans/{plan_id}/live-approval`, `POST /plans/{plan_id}/runs`, `POST /plans/{plan_id}/delta`,
  `POST /runs/{run_id}/stop|resume|retry-failed`, `GET /runs/{run_id}/errors`, `POST /plans/{plan_id}/reconcile`,
  `GET /reconciliations/{recon_id}[/records]`, `GET|POST /reconciliations/{recon_id}/undo-approval`,
  `POST /reconciliations/{recon_id}/undo`, templates and import files.
- Worker: `workers/tasks/run_instance_move.py` (`run_move`, `preflight_move`, `reconcile_move`). Runs are resumable;
  batches are checkpointed.
- Ledger: `move_record_status` (migration `185_instance_move.py`), with `move_runs`, `move_checkpoints`,
  `move_reconciliations`, `move_before_images`.

### ECC and S/4HANA on-premise: Migration Cockpit staging tables

- Three staging paths (slice C8; `docs/sap/staging-load.md`). `cockpit_file`, the default: the approved filled
  workbook written into the project's own Cockpit template file, which the customer uploads in the Cockpit; Meridian
  writes nothing to SAP, and the hand-off passes the live-write gate's `check_handoff` (four eyes on the workbook's
  bytes, bound to the target). `hana_sql`: parameterised INSERTs into the remote SAP HANA staging schema
  (`api/services/migration/staging_hana.py`, `HanaSqlWriter`), one transaction per load, with the defaults KBA
  3588725 asks of a direct write; for S/4HANA on premise and for S/4HANA Cloud Public Edition, whose SAP HANA Cloud
  staging schema the Cockpit reaches through SAP_COM_0678. `function_module`: the legacy customer function module
  (`FunctionModuleWriter`, `MERIDIAN_STAGING_LOAD_FUNCTION`, empty by default), not certifiable, registered with state
  `customer` and refused by the clean-core policies `released` and `classic`.
- Service: `api/services/migration/staging_load.py`: `discover` reads `/1LT/DS_MAPPING` and the staging tables' fields
  over RFC (`staging_hana.HanaStaging.staging_tables` reads the same from the SAP HANA schema); `validate` is the dry
  run per transport (`tab512`, `sql`, `file`); `rows_sha256` names the rows a load sends. The module docstring states
  the legacy module's interface (`IV_TABNAME`, optional `IV_TESTRUN`, `IT_DATA`, `ET_RETURN`) and the SAP sources.
- Routes: `api/routes/staging_load.py`, prefix `/migration`: `GET /runs/{run_id}/staging/paths`,
  `GET /runs/{run_id}/staging`, `POST .../staging/load`, `POST .../staging/filled`, `POST .../staging/filled/load`,
  `POST .../staging/template`, `POST .../staging/template/cockpit-file`, `POST .../staging/target-rules`,
  `POST|GET .../staging/reconcile`, `GET .../staging/move-order`; the target's staging schema:
  `GET|PUT|DELETE /systems/{id}/staging-database` (the PUT asks for a step-up: it sets the credentials Meridian
  writes to SAP with, and voids earlier approvals). The dry run keeps what it checked as the load's payload in
  `load_payloads` under the sha256 the approver approves (`_keep_payload`): the rows' document
  (`staging_load.rows_doc`, whose sha256 is `rows_sha256`) or the filled workbook's bytes. A real load is `POST
  /runs/{run_id}/load/staging/load` with that sha256 as `records_sha256` and the path; the old `POST .../staging/load`
  and `.../staging/filled/load` with `testrun` false queue the same job (202, `Location` of the job). The request
  checks the path, the server flag, the sandbox and four eyes on exactly that payload (`start`, then
  `loads.start_load`), and `_enqueue` refuses a payload that is not the run's last dry run or that Meridian does not
  hold. The worker (`CockpitStaging.load_job`, then `send_job`) reads the payload by its sha256, and `_work` runs
  validation, a test run of every table, then the write inside `live_write_gate.opened` with the run's lock, the
  approval read again and the rows' hash computed again on what it sends. On `hana_sql` a failed table rolls every
  table back; the function module cannot take back tables already written. The job ends `completed` when every table
  was written, else `stopped` with the report; a refusal ends it `refused` with its status.
- Meridian fills staging tables only. The Cockpit's own steps stay the customer's.
- Ledger: `load_records`, one row per staging table reached (the writer reports per table), with the path, the
  payload's sha256 and the job (`_ledger`, read back by `_loaded`); the job in `load_jobs`; an `audit_log` row
  (`action = 'staging_load'`) at the request and one (method `TASK`) with each table's result from the worker; the
  reconciliation on `migration_runs.staging_reconcile`.

### ECC and S/4HANA on-premise: BAPI write-back and create

- Change: `sap/bapi_writeback.py` (`OBJECTS`, `plan_field`, `verify_params`, `read_current`, `resolve_vendor`,
  `write_record`): plan, verify the interface on the connected system, simulate, apply, then
  `BAPI_TRANSACTION_COMMIT` or `BAPI_TRANSACTION_ROLLBACK`. BAPIs named there include `BAPI_MATERIAL_SAVEDATA`,
  `BAPI_BUPA_CENTRAL_CHANGE`, `BAPI_BUPA_ADDRESS_CHANGE`, `BAPI_BUPA_BANKDETAIL_CHANGE`, `BAPI_CUSTOMER_CHANGEFROMDATA1`.
- Create: `sap/bapi_create.py` (`plan_create`, `create`): `BAPI_MATERIAL_GETINTNUMBER`, `BAPI_MATERIAL_SAVEDATA`,
  `BAPI_BUPA_CREATE_FROM_DATA`, `BAPI_BUPA_ROLE_ADD`, `BAPI_BUPA_ADDRESS_ADD` (lines 56-61).
- Routes: `api/routes/writeback.py`: `POST /writeback`, `POST /writeback/approve/{approval_id}`,
  `POST /writeback/batches/{batch_id}/check`, `POST .../send`, `GET .../run[/records]`, `POST .../run/resume|cancel|
  retry-failed`. Creates do not go through this file: they are change requests (`api/routes/change_requests.py`,
  `api/services/change_requests.py` `run_in_sap`, worker `workers/tasks/change_requests.py` with a per-request
  advisory lock).
- Worker: `workers/tasks/run_batch_writeback.py`. Ledger: `writeback_runs`, `writeback_run_records`, and the
  `change_requests` rows.

### S/4HANA Cloud (OData)

- Destination module: `sap/s4_load.py`: `dry_run` (162), `records_hash` (196), `load` (413), `reconcile` (489),
  `NO_TEST_RUN`, `NO_UNDO`. Create or update is decided per record by a key read; updates carry the read's ETag;
  one `$batch` per 100 records, change sets of one record by default. SAP documents no test-run mode for these
  APIs ([R10]), so the dry run is Meridian's target rules with the target's value lists.
- Registry: `S4HanaCloud` and its subclass `Btp` (`dry_run`, `load`, `reconcile`); the destination is `btp` when the
  run's target system type is `btp`.
- Routes: `/runs/{run_id}/load/{s4hana_cloud|btp}/...`; `api/routes/s4_load.py` keeps `POST
  /migration/runs/{run_id}/s4-load/template` and `.../template/read`, and the deprecated aliases `POST .../s4-load`,
  `.../s4-load/load`, `GET .../s4-load/records` and `POST .../s4-load/reconcile`.
- Ledger: `load_records` with destination `s4hana_cloud` or `btp` (the view `s4_load_records` shows them with the
  old columns).

### Ariba and Concur

- Destination modules: `sap/ariba_load.py` (`generate`, `plan`, `package`, `load`, `read_status`, `reconcile`; the
  API load sends only `SupplierQualification` and `PreferredSupplier` rows, `API_OBJECTS`, line 158; the other
  objects go out as import files) and `sap/concur_load.py` (`generate`, `dry_run`, `employee_file`, `load_users`,
  `load_list_items`, `load`, `reconcile`; `API_OBJECTS` and `FILE_OBJECTS`, lines 265-266). Shared layout rules and
  hash: `sap/cloud_layouts.py` (`generate`, `dry_run`, `records_hash`, `csv_text`). Sources: [R12], [R13].
- Registry: `Ariba` and `Concur` (`dry_run`, `load`, `reconcile`, `files`, `api_records`); the run's target system
  type picks the destination through `run_destination`. The Concur route claim is made after every gate check and
  before the send, as before.
- Routes: `/runs/{run_id}/load/{ariba|concur}/...`; `api/routes/cloud_load.py` keeps `POST .../cloud-load/files`,
  `.../template` and `.../template/read`, and the deprecated aliases for the dry run, load, records and reconcile.
- Ledger: `load_records` with destination `ariba` or `concur` (the view `cloud_load_records`), and
  `concur_user_routes`.

### Fieldglass

- Destination module: `sap/fieldglass.py`: connector layouts from `sap/dictionaries/fieldglass_connectors.yaml`,
  `generate`, `dry_run`, `records_hash`, `write_file`, `upload_refusal`, `upload` (393), `reconcile` (416),
  `FieldglassConnector`. An upload answer means the file was received; per-record results stay in Fieldglass. SAP
  documents no validate mode for these connectors ([R14]).
- Registry: `Fieldglass` (`dry_run`, `load`, `reconcile`); its target rules stay on the Fieldglass route.
- Routes: `/runs/{run_id}/load/fieldglass/...`; `api/routes/fieldglass_load.py` keeps `GET|PUT
  /systems/{system_id}/fieldglass/connectors[/{obj}]`, `POST /systems/{system_id}/fieldglass/target-rules`, `POST
  .../fieldglass/file` and `.../file/read`, and the deprecated aliases `.../dry-run`, `.../upload`, `GET .../uploads`
  and `POST .../reconcile`.
- Ledger: `load_records` with destination `fieldglass`, one row per record with the sha256 of the file it went in
  (the view `fieldglass_uploads` groups them per file). Rows copied from before migration 264 are one per file.

### EWM

- Routes: `api/routes/ewm_load.py`: `GET /migration/ewm/objects`, `POST /migration/runs/{run_id}/ewm/file-template`,
  `.../ewm/file/check` (dry run), `.../ewm/file` (the upload file, only when the check has no error),
  `.../ewm/reconcile` (bins and quants read back through `sap_reconcile.reconcile_bins` and `reconcile_quants`).
  Service: `api/services/migration/ewm_load.py`. Sources: [R11].
- Meridian writes nothing to EWM: the customer uploads the file in SAP's own upload. The EWM objects that the
  Migration Cockpit carries go through the staging routes above. There is no approval and no ledger for the file.

## Destinations across the stages

| Destination | Target rules | Target map | Dry run | Approval | Load runs in | Ledger | Reconcile | Undo |
|---|---|---|---|---|---|---|---|---|
| SuccessFactors | `sap/sf_target_rules.py` | `targets/successfactors.yaml`, `SF_MOVE_STAGES` | `/move/plans/{id}/preflight`, dry-run move run | `live-approval` on `plan_hash` | Celery, checkpoints | `move_record_status` | `/move/plans/{id}/reconcile` | before-images, undo run with own approval |
| Staging (ECC, S/4 on-prem) | `sap/ddic_target_rules.py` | `targets/sap_*.yaml`, `move_join` | `GET /runs/{id}/staging`, `/staging/filled` | `load-approval`, run or workbook sha256 | Celery job (test run in the request) | `load_records` per table, `load_jobs`, `audit_log`, `staging_reconcile` | `/staging/reconcile`, `/sap-loads/staging/{id}/reconcile` | not undoable (`sap_reconcile.STAGING`) |
| BAPI write-back | none (field fixes) | `bapi_writeback.OBJECTS` | `/writeback/batches/{id}/check` | batch approval, items hash | Celery | `writeback_run_records` | `/sap-loads/writeback/{id}/reconcile` | draft undo batch |
| BAPI create | none | `bapi_create` | simulate in the worker | change-request workflow | Celery | `change_requests` | `/sap-loads/change_request/{id}/reconcile` | draft undo batch (deletion or archiving flag) |
| S/4HANA Cloud, BTP | `sap/s4_target_rules.py` | `targets/s4hana_cloud.yaml`, `btp.yaml` | `/runs/{id}/load/{s4hana_cloud,btp}/dry-run` | `load-approval` on `records_sha256` | Celery job | `load_records` | `/runs/{id}/load/{dest}/reconcile` | none, listed as `NO_UNDO` |
| Ariba, Concur | `sap/cloud_layouts.py` | `targets/ariba_supplier.yaml`; Concur none | `/runs/{id}/load/{ariba,concur}/dry-run` | as S/4HANA Cloud | Celery job | `load_records` | `/runs/{id}/load/{dest}/reconcile` | none, with the reason in the registry |
| Fieldglass | `sap/fieldglass.py` | none | `/runs/{id}/load/fieldglass/dry-run` | as S/4HANA Cloud | Celery job | `load_records` (per record, with the file) | `/runs/{id}/load/fieldglass/reconcile` | none, listed as `NO_UNDO` |
| EWM | `sap/ddic_target_rules.py` | none | `/runs/{id}/ewm/file/check` | none (file only) | customer upload | none | `/ewm/reconcile` | none |

## Known limits

- **The staging ledger is per table.** The Migration Cockpit staging load writes one `load_records` row per staging
  table, not per record, because the writer reports per table; that ledger write never fails a load that already
  ran. A staging test run still answers in the request (it writes nothing that stays). A dry run made before this
  change kept no payload: its load is refused until the dry run is run again and approved.
- **Loads before migration 264 have no stored payload.** Their reconcile takes the caller's records once, only when
  they hash to a payload a second user approved on the run, and keeps them from then on.
- **The old table names are views for one release.** `s4_load_records`, `cloud_load_records` and
  `fieldglass_uploads` read `load_records`; they take no writes. The next release drops them.
- **The SuccessFactors and BAPI ledgers stay their own.** `move_record_status` (read through the same interface),
  `writeback_run_records` and `change_requests` keep their rows; the destinations that write them keep their routes.
- **Guards are not uniform.** The PRD refusal (`target_refusal`) is not applied to the SuccessFactors move or to the
  BAPI paths. The guard functions live in three modules (`instance_move.py`, `staging_load.py`,
  `api/routes/migration.py`).
- **Live write paths are off by default.** `MERIDIAN_LIVE_WRITEBACK_ENABLED` defaults to false and
  `MERIDIAN_STAGING_LOAD_FUNCTION` to empty (`api/config.py`); the default staging path writes nothing to SAP. The repository states live-system runs only for
  BAPI write-back, and only in the negative: `docs/admin-training/meridian-administrator-training.md:700` and
  `docs/diligence/architecture.md` (section 2) say live write-back has not yet been run against a live SAP system, and
  [gaps.md](gaps.md) says that "Addressed" does not mean a path has run against a live SAP system. No file in the
  repository states that the staging, S/4HANA Cloud, Ariba, Concur, Fieldglass or SuccessFactors write paths have
  been run against a live system; this document makes no such claim.
- **No test-run mode at the destination** for S/4HANA Cloud OData ([R10]), EWM uploads ([R11]) or Fieldglass
  connectors ([R14]); the dry run there is Meridian's own rules, not SAP's simulation.

## Tests for the load path

`tests/test_s4_load.py`, `test_cloud_load.py`, `test_fieldglass.py`, `test_ewm_load.py`, `test_staging_load.py`,
`test_move_join.py`, `test_sap_load_reconcile.py`, `test_load_plan.py`, `test_mapping_packs.py`,
`test_sf_target_rules.py`, `test_ddic_target_rules.py`, `test_bapi_writeback.py`, `test_bapi_create.py` and the
`test_instance_move_*.py` files (live gates, safety, preflight, reconcile, loader); `test_destination_contract.py`
(every destination meets or declares each of the ten stages, the registry lookups, one hash) and
`test_load_ledger_pg.py` (one active job per run and destination, a job sent once, the payload refused when altered,
reconciliations kept per destination, the old names as views, the worker on a real ledger). Many route tests need
`MERIDIAN_TEST_DB_URL` and skip without it.
