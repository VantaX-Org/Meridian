# Meridian Phase 2, Wave 1 (Foundation): build specification

Author: NXT Meridian
Date: 2026-12-23
Branch: `feat/phase2-w1` (from `origin/main`, migration head 195)
Status: ready to build. This document is the contract for the build lanes in section 16. It contains no production code.

Wave 1 delivers the base that every later Phase 2 feature stands on: snapshots that can be proven unchanged, a columnar engine to read them, one ledger of every steward decision, and three features built on those (carry-forward, source edit guard, replay).

---

## 1. What was verified in the code, and what differs from the survey

Every statement here was read in the worktree. Builders should not re-derive them, but must re-check line numbers.

| Topic | Verified fact |
|---|---|
| Staging layout | `workers/tasks/run_extraction.py` writes one object per table to `staging/<tenant>/<version>/<quoted TABLE>.parquet` (`workers/dataset.parquet_name`), all columns `string[pyarrow]`, column names `TABLE.FIELD`. Uploads are one flat object `staging/<tenant>/<file_id>.parquet`. |
| Delta extraction | A delta run writes a complete merged table under its own new version prefix. It does not rewrite the baseline. Survey correction: the baseline is not mutated by the delta merge. |
| Who rewrites a stored object | Only `api/services/subject_requests.scan_extracts(rewrite=True)` (subject erasure) rewrites a staged object in place. `api/services/purge.py` and `api/routes/retention.py` delete whole prefixes. A resumed extraction re-uploads a table before the version row exists. |
| Erasure overlay already exists | `api/services/suppression.py` (migration 138): erased keys are kept as HMAC digests in `subject_suppressions` and filtered at write (`storage.upload_file`, `run_extraction.store`) and at read (`workers/dataset._read`). This is the tombstone overlay; Wave 1 reuses it. |
| Deltas | `api/services/delta_extraction.py` compares row hashes held in `record_hashes` and stores counts only in `extraction_changes` (migration 111). Tables over `HASH_ROW_LIMIT` (2,000,000 rows) are not compared. |
| Change documents | `api/services/connectivity_manager._delta_keys` reads `CDHDR` with `OBJECTCLAS`, `OBJECTID`, `CHANGENR` only. `sap/change_documents.CLASS_TABLES` maps three object classes (MATERIAL, DEBI, KRED). |
| Columnar | No DuckDB or Polars in `requirements.txt`. `checks/frames.ParquetTable` holds compressed bytes and decodes columns through pyarrow into pandas. Lock file pins pandas 3.0.6, pyarrow 26.0.0, Python 3.12. |
| Decisions | Ten modules insert into `record_issue_events`; nine update `record_issues`. Sign-offs are `status = 'accepted'` with `resolution` `accepted_risk` or `false_positive`. Fix values are `remediation_items` in a batch that a second person approves (`api/routes/remediation.approve_batch`). |
| Finding values | `finding_records.field_values` holds the rule's column values with sensitive columns masked (`checks/base.failing_values`). An input hash therefore cannot be computed from stored values; it must be computed in the check engine from the unmasked frame. |
| Result constructors | Only two places build a `CheckResult` with failing record keys: `checks/base.py` (about line 354) and `checks/ddic_conformance.py` (about line 176). |
| Rule versions | `checks/runner.logic_hash(rule)` is stored per finding as `details.rule_hash`. `workers/tasks/run_checks.rule_set_fingerprint` identifies the whole rule set and is stored as `analysis_versions.metadata.rule_set`. Neither stores rule content. |
| History | `api/routes/record_history.py` serves `/work/records/{module}/{record_key}/history` and `/objects/{module}/as-of?run=`. Stored report files are in `api/services/report_history.py` (a service; the survey called it a route), table `report_files` (migration 089, has `sha256`). |
| Audit chain | Migration 175: per-tenant `chain_seq`, `prev_hash`, `row_hash`, `payload_hash` built by a `BEFORE INSERT` trigger, head in `audit_chain_head`, guard trigger refuses update and delete except under `app.audit_purge` and `app.subject_erasure`. |
| Worker memory | `docker-compose.yml`: worker `mem_limit` `${MERIDIAN_WORKER_MEM_LIMIT:-8g}`, `--concurrency=4`. `sap/rfc.require_memory` refuses an allocation before it is made. `MERIDIAN_CHECKS_SLOTS` (default 1) bounds concurrent check runs. |
| Perf check | `tests/checks/test_perf_400k.py`, `BUDGET_SECONDS = 60`, workflow `.github/workflows/perf-400k.yml`. |
| Migrations round-trip | `tests/test_migration_round_trip_pg.py` runs upgrade and downgrade. Every Wave 1 migration needs a working `downgrade`. |

---

## 2. Design decisions in one page

1. **A snapshot is an extraction version plus a sealed manifest.** No bytes move. The manifest lists every object with its sha256, row count and schema hash, and is write-once in Postgres.
2. **Erasure is an overlay first.** The existing suppression filter hides erased rows at every read from the moment of the request, so sealed digests stay valid. Physical removal remains, as a separate audited step that appends a new object generation to the manifest (section 4.4).
3. **Row-level delta sets are Parquet objects, not Postgres rows.** They sit next to the snapshot and are listed in its manifest.
4. **DuckDB reads Parquet through pyarrow's S3 filesystem.** No DuckDB extension is installed or downloaded, so nothing reaches the network. DuckDB is used where snapshot Parquet is scanned or joined. The check engine stays on pandas in Wave 1.
5. **The ledger is filled by database triggers,** not by the ten Python writers. A deferred constraint trigger on `record_issue_events` and one on `remediation_batches` append ledger rows at commit. No writer can forget.
6. **The ledger has its own hash chain,** built like the audit chain, and is anchored into `audit_log` by `ledger.anchor` rows.
7. **The input hash is computed where the rule runs,** over the unmasked judged values, and stored only as a keyed hash.
8. **Carry-forward and the source edit guard feed one review queue** (`decision_reviews`), shown in one place.
9. **Replay never writes to `findings` or `record_issues`.** It writes a canonical artefact to object storage and a row in `replay_runs`.
10. **A historical rule version means historical rule content run by the current engine.** The engine build is recorded, and a replay across engine builds is not promised to be byte-identical.

---

## 3. Settings and feature flags

Add to `api/config.py` (`Settings`, with `validation_alias` like `live_writeback_enabled`) and to `.env.example`. Workers read the same environment variables.

| Variable | Default | Meaning |
|---|---|---|
| `MERIDIAN_SNAPSHOT_MANIFEST` | `true` | Seal a manifest when an extraction registers its version. |
| `MERIDIAN_SNAPSHOT_ERASURE_COMPACT_DAYS` | `0` | Days after an erasure before affected objects are physically rewritten. `0` rewrites inside the erasure request (today's behaviour). `-1` never rewrites (pure overlay). |
| `MERIDIAN_SNAPSHOT_VERIFY_GB_PER_NIGHT` | `50` | Byte budget of the nightly digest verification. `0` turns it off. |
| `MERIDIAN_DUCKDB_MEMORY_MB` | `0` | DuckDB `memory_limit`. `0` means automatic: the smaller of 1024 MB and one eighth of the container memory limit. |
| `MERIDIAN_DUCKDB_THREADS` | `2` | DuckDB `threads`. |
| `MERIDIAN_DUCKDB_TEMP_DIR` | `/var/tmp/meridian-duckdb` | Spill directory. Must be on disk, never on a tmpfs. |
| `MERIDIAN_DUCKDB_TEMP_MAX_GB` | `20` | DuckDB `max_temp_directory_size`. |
| `MERIDIAN_LEDGER_INPUT_HASH` | `true` | Compute input digests in the check engine. |
| `MERIDIAN_LEDGER_CARRY_FORWARD` | `shadow` | `off`, `shadow` (compute and report, change nothing) or `on`. |
| `MERIDIAN_SOURCE_GUARD` | `true` | Run the source edit guard after each delta extraction. |
| `MERIDIAN_SOURCE_GUARD_NOTIFY` | `true` | Send the inbox notification for new source edit reviews. |
| `MERIDIAN_REPLAY` | `true` | Allow replays and capture run input bundles. |

Ledger capture has no flag. It is always on once migration 200 is applied; the rollback switch is `ALTER TABLE ... DISABLE TRIGGER` (section 13).

---

## 4. Feature A: immutable snapshot manifest

### 4.1 Tables (migration 196)

All three tables: `tenant_id uuid NOT NULL REFERENCES tenants(id)`, `ENABLE` and `FORCE ROW LEVEL SECURITY`, policy `<table>_rls USING (tenant_id = current_setting('app.tenant_id')::uuid)`, the same helper as migration 111.

**`snapshot_manifests`** (one row per version, written once)

| Column | Type | Notes |
|---|---|---|
| `id` | uuid pk | `gen_random_uuid()` |
| `tenant_id` | uuid | |
| `version_id` | uuid NOT NULL | No foreign key: the manifest outlives a purged version. `UNIQUE (tenant_id, version_id)` |
| `system_id` | text NULL | `analysis_versions.metadata.system_id`; NULL for an upload |
| `system_type` | text NULL | `sap_systems.system_type` |
| `source_label` | text NULL | The system's display name at seal time |
| `baseline_version_id` | uuid NULL | The delta baseline |
| `extraction_mode` | text NOT NULL | `CHECK IN ('full','delta','upload')` |
| `prefix` | text NOT NULL | `staging/<tenant>/<version>/` or the flat object name |
| `table_count` | integer NOT NULL | |
| `row_count` | bigint NOT NULL | |
| `bytes` | bigint NOT NULL | |
| `manifest_sha256` | text NOT NULL | Section 4.3 |
| `sealed_by` | text NOT NULL | `CHECK IN ('extraction','backfill')` |
| `engine_version` | text NULL | Contents of `/app/VERSION` when present |
| `sealed_at` | timestamptz NOT NULL | `DEFAULT now()` |

**`snapshot_objects`** (one row per stored object generation, written once)

| Column | Type | Notes |
|---|---|---|
| `id` | uuid pk | |
| `tenant_id` | uuid | |
| `manifest_id` | uuid NOT NULL | `REFERENCES snapshot_manifests(id)` |
| `kind` | text NOT NULL | `CHECK IN ('table','delta','changedocs')` |
| `table_name` | text NOT NULL | SAP table or entity set; `CDHDR` for `changedocs` |
| `object_key` | text NOT NULL | Full object name in the uploads bucket |
| `generation` | integer NOT NULL DEFAULT 1 | 1 at seal; higher after an erasure rewrite |
| `row_count` | bigint NOT NULL | |
| `bytes` | bigint NOT NULL | |
| `sha256` | text NOT NULL | Of the stored bytes |
| `schema_hash` | text NOT NULL | Section 4.3 |
| `supersedes` | uuid NULL | The previous generation's row |
| `reason` | text NULL | `CHECK (reason IS NULL OR reason = 'erasure')` |
| `created_at` | timestamptz NOT NULL | |

`UNIQUE (manifest_id, kind, table_name, generation)`. Index `ix_snapshot_objects_manifest (tenant_id, manifest_id)`.

**`snapshot_events`** (append-only history of a sealed snapshot)

| Column | Type | Notes |
|---|---|---|
| `id` | uuid pk | |
| `tenant_id` | uuid | |
| `manifest_id` | uuid NOT NULL | |
| `event` | text NOT NULL | `CHECK IN ('tombstone','compacted','verified','verify_failed','purged')` |
| `table_name` | text NULL | |
| `detail` | jsonb NOT NULL DEFAULT '{}' | Counts and digests only, never a record key or value |
| `actor_label` | text NULL | |
| `created_at` | timestamptz NOT NULL | |

Index `ix_snapshot_events_manifest (tenant_id, manifest_id, created_at)`.

**Write-once guard.** One function `snapshot_write_once()` and a `BEFORE UPDATE OR DELETE` row trigger plus a `BEFORE TRUNCATE` statement trigger on each of the three tables. It raises `'<table> is write-once (<op> refused)'`, except a `DELETE` in a transaction that set `app.snapshot_purge = 'on'` (tenant purge only, `api/routes/retention._purge_tenant`).

### 4.2 Delta sets and change documents

Stored outside the version prefix so that no reader lists them as tables:

- `staging/<tenant>/_delta/<version>/<quoted TABLE>.parquet`, kind `delta`
- `staging/<tenant>/_delta/<version>/CDHDR.parquet`, kind `changedocs`

They stay under `staging/<tenant>/`, so the suppression filter and the erasure scan cover them without change.

Delta set schema (all strings): one column per DDIC key field of the table (bare field name), then `record_key` (the `FIELD=value|FIELD=value` string of `checks.base.record_keys`), `op` (`I`, `U` or `D`), `hash_before`, `hash_after` (the 16-hex row hashes of `record_hashes`). A table is written only when the comparison ran (`compare` true and the table is at or under `HASH_ROW_LIMIT`); a table with no changed key writes no object. For a deleted key the key columns are parsed back from `record_key`.

Change document schema: `OBJECTCLAS`, `OBJECTID`, `CHANGENR`, `USERNAME`, `UDATE`, `UTIME`, `TCODE`, `CHANGE_IND`. `_delta_keys` requests only those of these fields that `dictionary.table("CDHDR")` holds, and keeps its fallback when the table is missing or unreadable. `sap/change_documents.CDHDR_FIELDS` gains `UTIME`.

### 4.3 Digests

- Object `sha256`: over the exact bytes handed to `storage.upload_file`, computed in `run_extraction.store` and `_store_pages` from the buffer already in memory. A resumed table (`staged_tables`) is hashed from the bytes read back for its profile.
- `schema_hash`: sha256 of the lines `<column name>\t<arrow type>` in file order, joined by `\n`, UTF-8.
- `manifest_sha256`: sha256 over the generation 1 objects, sorted by `(kind, table_name)`, each as the line `kind\0table_name\0sha256\0row_count\0schema_hash\n`. Same construction as `api/services/migration/snapshot.digest`.

### 4.4 Erasure and purge

- **Erasure request.** `subject_requests.erase` writes the suppression rows as today. From that commit every read through `workers/dataset._read` and `snapshot_store` hides the rows. For each sealed snapshot holding rows of the subject, append `snapshot_events (event = 'tombstone', table_name, detail = {"rows": n, "request_id": ...})`.
- **Physical removal.** `snapshot_store.compact(session, tenant_id, manifest_id, table)` rewrites the object without the suppressed rows under the same object key, then appends a `snapshot_objects` row with `generation + 1`, the new `sha256`, `row_count` and `bytes`, `supersedes` and `reason = 'erasure'`, and a `snapshot_events` row `compacted`. With `MERIDIAN_SNAPSHOT_ERASURE_COMPACT_DAYS = 0` this runs inside the erasure request, in place of today's in-place rewrite, with the same size limits and the same `complete` reporting. With a positive value the nightly task does it. With `-1` it never runs.
- **Reading.** The current generation of a table is the highest `generation`. A table with a `tombstone` event newer than its current generation has pending tombstones: `snapshot_store` then hands readers a filtered temporary copy (`suppression.filter_parquet`), never the raw object.
- **Purge of a version** (`purge.purge_version`): add the `_delta/<version>/` prefix to `_storage_targets`, and append `snapshot_events (event = 'purged')`. The manifest and its object rows stay as evidence. A purged snapshot cannot be replayed (HTTP 410).
- **Tenant purge** (`retention._purge_tenant`): set `app.snapshot_purge = 'on'`, delete the three tables' rows.

### 4.5 Detection of a changed object

The object store in use (Garage or MinIO) is not assumed to have object lock. Immutability is enforced by code path (only `snapshot_store.compact` rewrites a sealed object) and detected by `verify`: recompute each current generation's sha256 from the stored bytes, streamed in 8 MiB parts, and compare. A mismatch appends `verify_failed`, writes an audit row `snapshot.verify_failed` and notifies tenant admins.

### 4.6 Service module `api/services/snapshot_store.py`

```python
@dataclass(frozen=True)
class SealedObject:
    kind: str            # 'table' | 'delta' | 'changedocs'
    table: str
    object_key: str
    row_count: int
    bytes: int
    sha256: str
    schema_hash: str

def schema_hash(schema: "pa.Schema") -> str
def manifest_digest(objects: Iterable[SealedObject]) -> str
def describe(table: str, kind: str, object_key: str, data: bytes) -> SealedObject
def delta_prefix(tenant_id: str, version_id: str) -> str
def seal(session, tenant_id: str, version_id: str, objects: list[SealedObject], *, system_id: str | None,
         extraction_mode: str, baseline_version_id: str | None, sealed_by: str = "extraction") -> str   # manifest id; idempotent
def manifest(session, tenant_id: str, version_id: str) -> dict | None      # header, current objects, events
def current_objects(session, tenant_id: str, version_id: str, kind: str = "table") -> dict[str, dict]
def pending_tombstones(session, tenant_id: str, version_id: str) -> set[str]   # table names
def record_tombstones(session, tenant_id: str, files: dict[str, int], request_id: str) -> int
def compact(session, tenant_id: str, manifest_id: str, table: str) -> dict
def verify(session, tenant_id: str, version_id: str, *, byte_budget: int | None = None) -> dict
def mark_purged(session, tenant_id: str, version_id: str, actor_label: str | None) -> None
def backfill(session, tenant_id: str, version_id: str) -> str | None       # seal an existing version from its objects
```

`seal` is called from `run_extraction._extract` right after the `analysis_versions` insert commits, in the same session, when `MERIDIAN_SNAPSHOT_MANIFEST` is true. A failure to seal fails the job step with a clear message and leaves the version usable; it is logged and retried by the nightly back-fill. Changes to `api/services/delta_extraction.py`: add `diff_keys(previous: dict[str, str], current: pd.Series) -> pd.DataFrame` (columns `record_key`, `op`, `hash_before`, `hash_after`) and have `track_table` return it alongside the counts; `diff` stays for its callers.

---

## 5. Feature B: columnar engine

### 5.1 Dependency and pin

Add `duckdb>=1.4,<1.5` to `requirements.txt` and regenerate `requirements.lock` with `scripts/lock-requirements.sh`. Add the row to `THIRD_PARTY_NOTICES.md` (MIT).

Reason for the pin: 1.4 is DuckDB's first long-term-support line, so patch releases are fixes only, and the upper bound stops a minor release from changing spill or Arrow scan behaviour under a memory-capped worker without a deliberate bump. The package index could not be reached from the design session, so the first task of the spine lane is to confirm that a 1.4.x wheel exists for Python 3.12 on linux/amd64 and passes `tests/test_columnar_engine.py` against pandas 3.0.6 and pyarrow 26.0.0. If it does not, take the newest long-term-support line that does, keep the same two-sided form, and record the choice in the pull request.

### 5.2 How it reads

No DuckDB extension is used. `httpfs` would have to be downloaded at runtime, which a customer box must never do. Instead:

```
pyarrow.fs.S3FileSystem(endpoint_override=<minio endpoint>, access_key, secret_key, scheme="http")
  -> pyarrow.dataset.dataset("<bucket>/<object key>", format="parquet", filesystem=fs)
  -> duckdb connection.register("<view>", dataset)
```

DuckDB pushes column projection and filters into the Arrow scanner and reads row groups by range, so an object is never held whole in memory. For tests and local runs `snapshot_store` returns a `pyarrow.fs.LocalFileSystem` rooted at a directory (`MERIDIAN_SNAPSHOT_FS=local:<dir>`); the code path above is otherwise identical.

### 5.3 Connection settings

One connection per task or request, in-memory database, closed in a `finally`. Applied in this order by `columnar.connect()`:

```
SET autoinstall_known_extensions = false;
SET autoload_known_extensions = false;
SET memory_limit = '<MERIDIAN_DUCKDB_MEMORY_MB>MB';
SET threads = <MERIDIAN_DUCKDB_THREADS>;
SET temp_directory = '<MERIDIAN_DUCKDB_TEMP_DIR>/<pid>';
SET max_temp_directory_size = '<MERIDIAN_DUCKDB_TEMP_MAX_GB>GB';
SET preserve_insertion_order = false;
SET lock_configuration = true;
```

Rules:

- Before connecting, call `sap.rfc.require_memory(1.5 * memory_limit_bytes, "the columnar engine")`. Arrow scan buffers are outside DuckDB's own accounting; the factor covers them.
- Results leave DuckDB as Arrow record batches (`fetch_record_batch(rows_per_batch=50_000)`) or as a Parquet or JSON Lines file written by `COPY`. Never call `.df()` or `.fetchall()` on a result that is not bounded by a `LIMIT` of at most 10,000.
- Every statement is a constant string with bound parameters. No SQL text comes from a request in Wave 1.
- The temporary directory of the process is removed when the connection closes.
- In the API process the engine is used only for bounded reads (one record across snapshots, one page of a delta set) with `memory_limit` capped at 256 MB and `threads = 1`. Anything larger runs in a worker task.

### 5.4 Service module `api/services/columnar.py`

```python
def memory_limit_mb() -> int
def connect(*, memory_mb: int | None = None, threads: int | None = None) -> ContextManager["duckdb.DuckDBPyConnection"]
def filesystem() -> "pyarrow.fs.FileSystem"
def table_view(con, session, tenant_id: str, version_id: str, table: str, *, kind: str = "table",
               columns: list[str] | None = None, view: str | None = None) -> str   # registers and returns the view name
def register_rows(con, view: str, batches: "pa.RecordBatchReader | pa.Table") -> str
def stream(con, sql: str, params: list | None = None, batch_rows: int = 50_000) -> Iterator["pa.RecordBatch"]
def copy_to(con, sql: str, params: list | None, path: str, fmt: str) -> int        # 'parquet' | 'jsonl'; rows written
def record_across(session, tenant_id: str, versions: list[str], table: str, key: dict[str, str],
                  columns: list[str]) -> list[dict]                                # one record in each snapshot, masked
def delta_page(session, tenant_id: str, version_id: str, table: str, *, op: str | None, limit: int,
               after: str | None) -> list[dict]
```

`table_view` resolves the object through `snapshot_store.current_objects`. When the table has pending tombstones it materialises the filtered copy in the temporary directory and registers that. `record_across` masks sensitive columns with `checks.profiling.is_sensitive` and `checks.base.MASKED` before returning.

Postgres keeps all metadata, the ledger, reviews and work lists. Ledger analytics in Wave 1 are plain SQL on Postgres; DuckDB is used only where snapshot Parquet is read.

---

## 6. Feature C: decision ledger

### 6.1 Tables (migration 197)

**`tenants.ledger_hash_key`** `bytea NOT NULL`, default `decode(replace(gen_random_uuid()::text || gen_random_uuid()::text, '-', ''), 'hex')` (32 random bytes, no extension needed). Existing rows are filled by the migration. It is never rotated; it is independent of `jwt_secret` so that rotating the JWT secret does not reopen every decision.

**`finding_records.input_hash`** `bytea NULL`. No new index: it is read through the primary key `(version_id, check_id, record_key)`.

**`decision_ledger`** (append-only)

| Column | Type | Notes |
|---|---|---|
| `id` | uuid pk | |
| `tenant_id` | uuid NOT NULL | |
| `ledger_seq` | bigint NOT NULL | Per tenant, set by trigger. `UNIQUE (tenant_id, ledger_seq)` |
| `prev_hash`, `row_hash`, `payload_hash` | text NOT NULL | Set by trigger, section 6.2 |
| `scope` | text NOT NULL | As `record_issues.scope` (system id, `upload`, or `sandbox:...`) |
| `module` | text NOT NULL | The object |
| `check_id` | text NOT NULL | |
| `grain` | text NULL | Table whose record was judged |
| `record_key` | text NULL | Business key string. Nulled by a subject erasure |
| `key_hash` | bytea NOT NULL | `sha256(ledger_hash_key || utf8(scope || U+001F || record_key))`, set by trigger |
| `field_set` | text[] NOT NULL DEFAULT '{}' | The judged columns, sorted |
| `input_hash` | bytea NULL | Section 7.1. NULL means unanchored |
| `snapshot_version_id` | uuid NULL | The version whose data was judged. No foreign key |
| `decision` | text NOT NULL | `CHECK IN ('accept','fix_value','reject','waive','withdraw','reopen')` |
| `origin` | text NOT NULL | `CHECK IN ('steward','approval','carry','input_changed','review','undo','backfill','anchor')` |
| `reason` | text NULL | `accepted_risk`, `false_positive`, `input_changed`, a proposal source, or free code |
| `note` | text NULL | Payload |
| `value_before`, `value_after` | text NULL | Payload. For `accept` and `fix_value`: current and new value of `field` |
| `field` | text NULL | The field a fix value applies to |
| `judged_values` | jsonb NULL | Payload. Copy of `finding_records.field_values` (already masked) |
| `rule_hash` | text NULL | `findings.details->>'rule_hash'` of the judged finding |
| `rule_set` | text NULL | `analysis_versions.metadata->>'rule_set'` |
| `actor_user_id` | uuid NULL | |
| `actor_label` | text NOT NULL | `system` for engine rows |
| `approver_user_id` | uuid NULL | |
| `approver_label` | text NULL | |
| `source_table` | text NOT NULL | `record_issue_events`, `remediation_items`, `backfill` |
| `source_id` | uuid NULL | The event id or item id |
| `issue_id`, `batch_id` | uuid NULL | No foreign keys |
| `supersedes` | uuid NULL | The previous ledger row of the same key |
| `decided_at` | timestamptz NOT NULL | |
| `created_at` | timestamptz NOT NULL DEFAULT now() | |

Indexes: `ix_decision_ledger_key (tenant_id, scope, check_id, key_hash, ledger_seq DESC)`, `ix_decision_ledger_module (tenant_id, module, decided_at)`, and for idempotency `UNIQUE (tenant_id, source_table, source_id, decision, origin) WHERE source_id IS NOT NULL`.

Meaning of `decision`:

| Value | Written when |
|---|---|
| `reject` | An issue is signed off as not an issue (`resolution = 'false_positive'`) |
| `waive` | An issue is signed off as an accepted risk (`resolution = 'accepted_risk'`) |
| `accept` | A batch is approved and the item's value was proposed by a rule or by cleaning |
| `fix_value` | A batch is approved and the item's value was entered by a steward |
| `withdraw` | A person takes a decision back (undo, manual reopen, batch sent back) |
| `reopen` | The engine reopens a decision because the judged values changed |

**`ledger_chain_head`** `(tenant_id uuid pk, last_seq bigint, last_hash text)`, RLS as `audit_chain_head`.

**`decision_current`** (projection, one row per key; rebuilt from the ledger at any time)

`tenant_id`, `scope`, `check_id`, `key_hash` (primary key of the four), `record_key`, `module`, `grain`, `ledger_id`, `ledger_seq`, `decision`, `origin`, `reason`, `input_hash`, `snapshot_version_id`, `issue_id`, `actor_user_id`, `actor_label`, `decided_at`. Index `ix_decision_current_active (tenant_id, scope, decision)`.

### 6.2 Triggers in migration 197 (structure)

Modelled line for line on migration 175.

- `ledger_payload_hash(note, value_before, value_after, judged_values)`: sha256 hex of the four as one canonical `jsonb_build_object(...)::text`.
- `ledger_row_hash(r decision_ledger)`: sha256 hex over `prev_hash` and every column except the four payload columns, `record_key`, `row_hash` and `created_at`, joined with U+001F, with `payload_hash` included. `record_key` is left out and `key_hash` is in, so an erasure that nulls `record_key` and the payload leaves the row verifiable.
- `decision_ledger_chain()` `BEFORE INSERT FOR EACH ROW`, `SECURITY DEFINER SET search_path = public`: computes `key_hash` from `tenants.ledger_hash_key`, locks the head row, sets `ledger_seq`, `prev_hash`, `payload_hash`, `row_hash`, sets `supersedes` from `decision_current` when NULL, updates the head. Genesis is 64 zeros.
- `decision_ledger_project()` `AFTER INSERT FOR EACH ROW`: upserts `decision_current`. A row with `origin = 'anchor'` updates only `input_hash`, `snapshot_version_id`, `ledger_id`, `ledger_seq`.
- `decision_ledger_guard()` `BEFORE UPDATE OR DELETE` and `BEFORE TRUNCATE`: refuses, except an `UPDATE` under `app.subject_erasure = 'on'` that sets `record_key`, `note`, `value_before`, `value_after`, `judged_values` to NULL and changes nothing else.

### 6.3 Capture triggers (migration 200, owned by the ledger lane)

Both are `CREATE CONSTRAINT TRIGGER ... AFTER ... DEFERRABLE INITIALLY DEFERRED FOR EACH ROW`. Deferred means they run at commit, when every writer's updates are final, so the order in which a writer updates the issue and inserts its event does not matter. Both functions are `SECURITY DEFINER`, never raise on missing data (a missing finding record gives a NULL `input_hash`), and skip scopes that start with `sandbox:`.

**On `record_issue_events`, `AFTER INSERT WHEN (NEW.action IN ('status','decision_reopened','decision_carried'))`.** Reads the issue row and, through `record_issues.last_seen_version`, the finding record and finding.

| Event | Ledger row |
|---|---|
| `status`, `to_value = 'accepted'`, issue resolution `false_positive` | `reject`, origin `steward` (origin `review` when the note starts with the marker `[review]` written by `decision_reviews.resolve`) |
| `status`, `to_value = 'accepted'`, issue resolution `accepted_risk` | `waive`, same origin rule |
| `status`, `from_value = 'accepted'`, `to_value <> 'accepted'`, and `decision_current` holds `reject` or `waive` | `withdraw`, origin `steward`. Origin `undo` when the event was written by `api/services/undo.py`; lane B reads what that writer puts in its event and keys on it, and keeps `steward` if nothing tells the two apart |
| `decision_reopened` | `reopen`, origin `input_changed`, `actor_label = 'system'`, `snapshot_version_id = NEW.version_id` |
| `decision_carried` | the carried decision (`reject` or `waive`), origin `carry`, `actor_label = 'system'` |
| any other `status` change | nothing |

`actor_user_id` and `actor_label` come from the event, `note` from the event, `decided_at` from the event's `created_at`, `judged_values` and `input_hash` from the finding record, `rule_hash` from the finding (`details->>'rule_hash'`), `field_set` as the sorted keys of the finding record's `field_values` (the same columns the input hash covers), `rule_set` from the version metadata.

**On `remediation_batches`, `AFTER UPDATE WHEN (OLD.status IS DISTINCT FROM NEW.status)`.**

| Transition | Ledger rows |
|---|---|
| `draft` to `approved` | One row per item of the batch with a non-blank `proposed_value`: `fix_value` when `proposal_source` is `steward` or `manual`, otherwise `accept`. `origin = 'approval'`, `reason = proposal_source`, `field`, `value_before = current_value`, `value_after = proposed_value`, actor = the batch's `created_by` and `created_by_label` (`system` when NULL), approver = `approved_by` and `approved_by_label`, `decided_at = approved_at`, `source_table = 'remediation_items'`, `source_id = item id`. The finding record is found through the item's issue (`issue_id` then `last_seen_version`), else it is NULL. |
| `approved` back to `draft` (send back, undo) | One `withdraw` row per item whose `decision_current` row is `accept` or `fix_value` from this batch. |
| any other | nothing |

Lane B must read the `remediation_batches` status constraint as it stands at head (later migrations extended it beyond the three values of migration 058) and treat only the two transitions above.

### 6.4 Anchoring into the audit chain

`ledger.anchor(session, tenant_id, actor=None)` writes one `audit_log` row through `api.services.purge.write_audit_row` with `action = 'ledger.anchor'`, `entity_type = 'decision_ledger'`, `entity_id = <last_seq>`, `after = {"through_seq", "through_hash", "rows_since_last_anchor"}`. It is called at the end of every carry-forward, when a replay pins a ledger position, and nightly. It writes nothing when no ledger row was added since the last anchor.

`ledger.verify` recomputes every row hash in the database, walks the links from genesis to the head, and checks that every anchor in `audit_log` names a `(seq, hash)` pair that exists in the ledger.

### 6.5 Service module `api/services/ledger.py`

```python
ACTIVE = ("accept", "fix_value", "reject", "waive")

def tenant_key(session, tenant_id: str) -> bytes
def keyed(key: bytes, digest: bytes) -> bytes                          # HMAC-SHA256(key, digest)
def head(session, tenant_id: str) -> dict                              # last_seq, last_hash, anchored_seq
def anchor(session, tenant_id: str, actor=None) -> int | None          # the anchored seq
def verify(session, tenant_id: str) -> dict                            # ok, rows_checked, errors[], anchors_checked, payloads_erased
def list_rows(session, tenant_id: str, *, module=None, check_id=None, record_key=None, decision=None,
              actor=None, after_seq: int | None = None, limit: int = 100) -> list[dict]
def trail(session, tenant_id: str, scope: str, module: str, record_key: str) -> list[dict]
def as_of(session, tenant_id: str, scope: str, ledger_seq: int) -> Iterator[dict]   # current decision per key at a position
def rebuild_current(session, tenant_id: str) -> int
def erase_subject(session, tenant_id: str, record_keys: list[str]) -> int           # nulls ledger payloads, deletes projections and reviews
def backfill(session, tenant_id: str) -> dict                                       # section 13.1
def export(session, tenant_id: str, fmt: str) -> Iterator[bytes]                    # 'jsonl' | 'csv', in ledger_seq order
```

---

## 7. Feature D: carry-forward

### 7.1 The input hash, exactly

Computed by a new function in `checks/base.py`, next to `failing_values`:

```python
def input_digests(failing_df: pd.DataFrame, columns: list[str]) -> tuple[list[str], list[bytes]]
```

1. **Field set.** `fields = sorted({c for c in columns if c in failing_df.columns})`, plain string order on the `TABLE.FIELD` name. `columns` is `self.columns()`, the same list `failing_values` receives: the columns the rule reads. Key columns are not added; the record's identity is in the ledger key. An empty field set returns no digests.
2. **Value normalisation,** per cell: a null of any kind (`None`, `NaN`, `pd.NA`) becomes the empty string; any other value becomes `str(value)` as `astype("string")` gives it, then Unicode NFC, then trailing U+0020 spaces removed. Nothing else: no case folding, no trimming on the left, no numeric reformatting. Null and blank are equal on purpose, as they are everywhere else in the engine (`record_keys`, `failing_values`).
3. **Message,** per row: `b"mih1"` then, for each field in order, `0x1E + utf8(field name) + 0x1F + utf8(value)`.
4. **Digest:** `sha256(message).digest()` (32 bytes). No tenant secret is available in `checks/`, so the digest is not stored anywhere.
5. **Stored hash:** in the worker, `input_hash = HMAC-SHA256(tenants.ledger_hash_key, digest)`. Only this value is written, to `finding_records.input_hash` and from there to the ledger.

The values hashed are the ones the rule evaluated, after the frame's own key and unit conversions (`checks/frames`), and before masking. Masked columns therefore take part in the hash without their values being kept.

What the hash does not cover, stated so nobody assumes otherwise: the rule's logic (kept separately as `rule_hash`), reference and configuration values the rule compared against, and other records (a duplicate rule's partner). A flat upload whose column type is inferred differently between two files can change `str(value)` and reopen a decision; that errs on the safe side.

Implementation notes for lane B: build the normalised columns once with `astype("string").fillna("")`, `.str.normalize("NFC")`, `.str.rstrip(" ")`, then zip column lists per row as `failing_values` does; hash with `hashlib`. Compute only for the rows already kept (`failing_df.head(MAX_FAILING_KEYS)`), and only when `MERIDIAN_LEDGER_INPUT_HASH` is true. Keyless records (`row:N`) get no digest.

### 7.2 Where it runs

1. `checks/base.py`: `CheckResult` gains `_input_digests: Optional[list[bytes]] = PrivateAttr(default=None)` and `_input_fields: Optional[list[str]]`, parallel to `failing_record_keys`, set where the result is built. `checks/ddic_conformance.py` sets them from its failing frame the same way.
2. `workers/tasks/run_checks.py`, in `feed()`, before `store_records`: read the tenant key once per run (`ledger.tenant_key`), replace the digests by keyed hashes on a second private attribute `_input_hashes`, drop `_input_digests`.
3. `api/services/record_issues.store_records`: the temporary table gains `input_hash text` (hex), copied from `_input_hashes`; the insert writes `decode(input_hash, 'hex')`.
4. `workers/tasks/run_checks.py`, right after `track(...)` returns without a `lifecycle` key (the newest run of the system) and before the monitor block: `ledger_carry.carry_forward(session, tenant_id, version_id, scope, mode)` inside `session.begin_nested()`, wrapped like its neighbours (`reraise_soft_limit`, log, never fail the run).

### 7.3 Algorithm (`api/services/ledger_carry.py`)

```python
def carry_forward(session, tenant_id: str, version_id: str, scope: str, mode: str) -> dict
def summary(session, tenant_id: str, version_id: str) -> dict | None
```

Skipped when `mode = 'off'`, when the scope starts with `sandbox:`, or when the run is not the newest of its scope. All steps are set-based SQL joining `decision_current` (this tenant and scope, `decision IN ACTIVE`) to `finding_records` of this version on `(check_id, record_key)`.

| Case | Condition | `on` | `shadow` |
|---|---|---|---|
| Anchor | Decision `input_hash` is NULL, the finding has one | Append a ledger row repeating the decision with `origin = 'anchor'` and the finding's `input_hash` and `judged_values`. This is trust on first use and is said so in the summary. | Counted |
| Unanchored | The finding has no `input_hash` | Nothing changes. The decision keeps today's behaviour (stays accepted while it fails). | Counted |
| Carried | Hashes equal, issue already `accepted` (or fix still approved) | Nothing is written. | Counted |
| Reapplied | Hashes equal, decision is `reject` or `waive`, issue is `open` or `in_progress` (it had been resolved and came back) | Issue set to `accepted` with the decision's resolution; event `decision_carried` (from the old status to `accepted`, `user_label = 'system'`, `version_id`). The capture trigger writes the ledger row. | Counted |
| Reopened | Hashes differ, decision is `reject` or `waive` | Issue set to `open` with the same column resets as the existing reopened sweep in `record_issues.track`, `reopened_count + 1`; event `decision_reopened` (`from_value = 'accepted'`, `to_value = 'open'`, note `The judged values changed since this was signed off`); one `decision_reviews` row, `kind = 'input_changed'`, `status = 'open'`. | A `decision_reviews` row with `status = 'shadow'`; the issue is untouched |
| Fix overtaken | Hashes differ, decision is `accept` or `fix_value`, the batch is not yet loaded | The issue is not reopened. One `decision_reviews` row with `item_id`. | A `shadow` row |
| Rule changed | Hashes equal, `rule_hash` differs | Carried. Counted separately as `rule_changed`. | Counted |

A decision whose record does not fail in this run is left alone; it is dormant and is reapplied if the record fails again with the same hash.

A review row carries the before and after: `before_values` is the ledger row's `judged_values` (decision time), `after_values` is the new finding's `field_values`, `changed_fields` is the sorted list of fields whose two values differ. Both sides are masked, so when only a masked field changed `changed_fields` is `['(masked field)']`. The review is assigned to `COALESCE(record_issues.assigned_to, decision actor)`.

After the steps: `worklist.refresh_issues` for the touched issues, one upsert into `carry_forward_runs`, `ledger.anchor`, and one inbox notification per assignee with the count (`create_notification_sync`, type `decision_review`, link `/work/queues?review=input_changed`). A notification never contains a record value.

### 7.4 Tables (migration 198)

**`decision_reviews`**

| Column | Type | Notes |
|---|---|---|
| `id` | uuid pk | |
| `tenant_id` | uuid NOT NULL | |
| `ledger_id` | uuid NOT NULL | `REFERENCES decision_ledger(id)` |
| `scope`, `module`, `check_id` | text NOT NULL | |
| `grain` | text NULL | |
| `record_key` | text NULL | |
| `key_hash` | bytea NOT NULL | |
| `kind` | text NOT NULL | `CHECK IN ('input_changed','source_edit')` |
| `status` | text NOT NULL DEFAULT 'open' | `CHECK IN ('open','shadow','confirmed','revised','dismissed','superseded')` |
| `version_id` | uuid NOT NULL | The snapshot that revealed it |
| `before_values`, `after_values` | jsonb NULL | Masked |
| `changed_fields` | text[] NOT NULL DEFAULT '{}' | |
| `timing` | text NULL | `CHECK IN ('after_decision','before_decision','unknown')`, source edits only |
| `match` | text NULL | `CHECK IN ('record','object')`, source edits only |
| `changed_by` | text NULL | `CDHDR.USERNAME` |
| `changed_tcode` | text NULL | `CDHDR.TCODE` |
| `changed_at` | timestamptz NULL | From `CDHDR.UDATE` and `CDHDR.UTIME` |
| `change_number` | text NULL | `CDHDR.CHANGENR` of the latest change |
| `change_count` | integer NULL | Change documents on the object since the decision |
| `issue_id`, `item_id` | uuid NULL | |
| `assigned_to` | uuid NULL | `REFERENCES users(id)` |
| `resolved_by` | uuid NULL | |
| `resolved_by_label`, `resolution_note` | text NULL | |
| `resolved_at` | timestamptz NULL | |
| `created_at`, `updated_at` | timestamptz NOT NULL | |

`UNIQUE (tenant_id, ledger_id) WHERE status IN ('open','shadow')`: one live review per decision. Indexes `(tenant_id, status, kind, module)` and `(tenant_id, assigned_to, status)`.

When carry-forward finds an input change on a decision that already has an open `source_edit` review, it updates that row to `kind = 'input_changed'` and fills the before and after, keeping who and when.

**`carry_forward_runs`**: `id`, `tenant_id`, `version_id` (`UNIQUE (tenant_id, version_id)`), `scope`, `mode`, `ledger_seq_at bigint`, `considered`, `carried`, `reapplied`, `reopened`, `anchored`, `unanchored`, `rule_changed` (integers), `duration_s`, `created_at`.

**`source_guard_runs`**: section 8.3.

### 7.5 Service module `api/services/decision_reviews.py`

```python
def open_review(session, tenant_id: str, ledger_id: str, kind: str, version_id: str, *, status: str = "open",
                before: dict | None = None, after: dict | None = None, changed_fields: list[str] | None = None,
                timing: str | None = None, match: str | None = None, changed_by: str | None = None,
                changed_tcode: str | None = None, changed_at: datetime | None = None, change_number: str | None = None,
                change_count: int | None = None) -> str | None        # id, or None when a live review already covers it
def list_reviews(session, tenant_id: str, *, kind=None, status="open", module=None, assignee=None,
                 limit: int = 50, after: str | None = None) -> dict
def summary(session, tenant_id: str, user_id: str | None) -> dict   # open by kind, mine, oldest
def resolve(session, tenant_id: str, ids: list[str], action: str, note: str, actor) -> dict
```

`resolve` actions:

- `confirm` (needs the `approve` permission and a note). For `input_changed`: the issue goes back to `accepted` with its previous resolution and a `status` event whose note starts with `[review]`; the capture trigger writes the new ledger row with the new `input_hash`. For `source_edit`: the review is marked `confirmed`; no ledger row.
- `revise` (needs `approve`). The decision is withdrawn: the issue is set to `open` if it is not already, with a `status` event; the trigger writes `withdraw`. The review is marked `revised`.
- `dismiss` (needs `approve`, `source_edit` only). Marked `dismissed`.

`open_review` and `list_reviews` are the only way lane C reads or writes reviews.

---

## 8. Feature E: source edit guard

### 8.1 What it answers

After each delta extraction: which standing decisions sit on a record that someone changed in the source since the decision was made, who changed it and through which transaction. It does not need the checks to run and it looks at the whole record, not only the judged fields. Carry-forward later tells whether the judged values themselves changed.

### 8.2 Algorithm (`api/services/source_guard.py`)

```python
def run(session, tenant_id: str, version_id: str) -> dict
def last_runs(session, tenant_id: str, system_id: str | None, limit: int = 20) -> list[dict]
```

1. Load the manifest. Skip with `status = 'skipped'` when the version is not a delta, has no manifest, or is a sandbox scope.
2. Decisions: `decision_current` for the scope with `decision IN ACTIVE`, as Arrow batches registered in DuckDB (`columnar.register_rows`): `ledger_id`, `check_id`, `grain`, `record_key`, `decided_at`, `snapshot_version_id`.
3. **Record match.** For each grain that has a delta set in the manifest: rebuild the decision's key from the delta set's key columns in the order of the decision's own key fields, and join on equality with `op IN ('U','D')`. This handles a rule whose key layout is a subset of the table's DDIC key. `match = 'record'`.
4. **Object match.** For each grain with a change document class (`sap.change_documents.class_of(grain)`), take the class key field's value from the decision's key and join to the change documents on `OBJECTCLAS` and `OBJECTID`. Used to name who and when for record matches, and on its own (`match = 'object'`) only for a grain whose table was not compared (over `HASH_ROW_LIMIT`).
5. **Who and when.** From the matching change documents, the latest by `UDATE`, `UTIME`: `changed_by = USERNAME`, `changed_tcode = TCODE`, `change_number = CHANGENR`, `changed_at` = `UDATE` and `UTIME` as SAP local time shifted by `metadata.sap_utc_offset_seconds` (0 when unknown), `change_count` = how many.
6. **Timing.** `after_decision` when `changed_at > decided_at`; `before_decision` when a change exists but none is after the decision (the decision was made on data that was already stale); `unknown` when no change document exists for the record.
7. `decision_reviews.open_review(..., kind='source_edit', timing, match, ...)` for each hit. A decision with a live review is skipped by the unique index.
8. One `source_guard_runs` row; one notification per assignee when `MERIDIAN_SOURCE_GUARD_NOTIFY` (type `decision_review`, link `/work/queues?review=source_edit`); audit row `source_guard.run` with counts.

The run is idempotent: running it again for the same version adds nothing.

Coverage is reported, not assumed. `source_guard_runs.tables_not_compared` lists grains with decisions whose table had no delta set and no change document class, so the screen can say that those decisions were not checked.

`CDHDR.USERNAME` is a personal identifier. It is shown only to users with the `view` permission on the object, is never put in a notification, and is removed with the review when the subject it belongs to is erased (`ledger.erase_subject` deletes reviews by key; an erasure request for an SAP user name must also clear `changed_by` where it matches, which lane B adds to `erase_subject` as a second argument `user_names`).

### 8.3 Table `source_guard_runs` (migration 198)

`id`, `tenant_id`, `version_id` (`UNIQUE (tenant_id, version_id)`), `baseline_version_id`, `scope`, `status` (`CHECK IN ('done','skipped','failed')`), `decisions_checked`, `flagged`, `flagged_named` (with a user name), `tables_compared` (integers), `tables_not_compared text[]`, `changedocs boolean`, `detail jsonb`, `duration_s`, `created_at`.

### 8.4 SAP fields cited

All are present in `sap/dictionaries/ecc6/tables/CDHDR.json`: `OBJECTCLAS`, `OBJECTID`, `CHANGENR`, `USERNAME`, `UDATE`, `UTIME`, `TCODE`, `CHANGE_IND`. No `CDPOS` field is read in Wave 1. No other SAP field is introduced. The three object classes are those already in `sap/change_documents.CLASS_TABLES`; none is added.

---

## 9. Feature F: replay

### 9.1 Scope in Wave 1

1. Re-run a rule set on a past snapshot: the rules as they were in that run, or today's rules.
2. Rebuild the work list of that run as it stood at a ledger position.
3. Prove the result: a canonical artefact with a sha256, compared with the digest recorded when the run first finished.

Not in Wave 1: regenerating a stored PDF or workbook report from a replay. Those files carry render timestamps and are not byte-stable. Wave 1 stamps every stored report file with its provenance (`manifest_sha256`, `ledger_seq`, `rule_set`) so that a later wave can rebuild it from the replay artefact.

### 9.2 Run input bundle

A run's result depends on more than the rule files. Lane B adds one call in `workers/tasks/run_checks.py`, where `rule_set` is computed (about line 823), with everything already in scope there:

```python
# api/services/replay_inputs.py
@dataclass
class RunInputs:
    modules: list[str]
    rule_set: str
    rule_files: dict[str, bytes]           # path relative to checks/rules -> content, for the run's modules
    shared_files: dict[str, bytes]         # value_lexicon.yaml, populations.yaml
    overrides: dict                        # the governance dict passed to the runner
    generated_rules: list[dict]            # fs_rules
    reference_values: dict[str, list[str]] # sorted
    config_frames: dict[str, list[dict]]   # live configuration tables the rules read
    suppressed_rules: list[str]
    suppressed_records: dict[str, list[str]]
    cost_model: dict
    as_of: str | None
    sap_utc_offset_seconds: int | None
    engine_version: str | None

def capture(session, tenant_id: str, version_id: str, inputs: RunInputs) -> str | None    # bundle sha256
def load(session, tenant_id: str, sha256: str) -> RunInputs
```

`capture` serialises the inputs as canonical JSON (sorted keys, bytes as base64), gzips with `mtime=0`, stores at `rulepacks/<tenant>/<sha256>.json.gz` in the uploads bucket, and upserts `run_input_bundles`. The same inputs give the same sha256 and are stored once. It writes `metadata.input_bundle = <sha256>` on the version. It never fails a run: an error is logged and the run continues without a bundle. Skipped when `MERIDIAN_REPLAY` is false.

### 9.3 Tables (migration 199)

**`run_input_bundles`**: `id`, `tenant_id`, `sha256 text` (`UNIQUE (tenant_id, sha256)`), `object_key`, `bytes bigint`, `rule_set`, `engine_version`, `created_at`.

**`replay_runs`**

| Column | Type | Notes |
|---|---|---|
| `id` | uuid pk | |
| `tenant_id` | uuid NOT NULL | |
| `version_id` | uuid NOT NULL | The snapshot. No foreign key |
| `kind` | text NOT NULL | `CHECK IN ('original','replay')` |
| `rules` | text NOT NULL | `CHECK IN ('as_run','current')` |
| `bundle_sha256` | text NULL | |
| `rule_set` | text NULL | |
| `engine_version` | text NULL | |
| `manifest_sha256` | text NULL | |
| `ledger_seq` | bigint NOT NULL | The pinned ledger position |
| `modules` | text[] NOT NULL | |
| `status` | text NOT NULL | `CHECK IN ('queued','running','done','failed')` |
| `result_prefix` | text NULL | `replays/<tenant>/<id>/` in the reports bucket; NULL for `original` |
| `findings_sha256`, `records_sha256`, `worklist_sha256`, `result_sha256` | text NULL | |
| `counts` | jsonb NULL | findings, failing records, work list rows by state |
| `original_id` | uuid NULL | The `original` row compared with |
| `matches_original` | boolean NULL | |
| `diff` | jsonb NULL | Counts: findings new, gone, changed; records new, gone |
| `guarantee` | jsonb NOT NULL DEFAULT '{}' | `{"byte_exact": bool, "reasons": [...]}` |
| `error` | text NULL | |
| `requested_by` | uuid NULL | |
| `requested_by_label` | text NULL | |
| `created_at`, `finished_at` | timestamptz | |

Index `(tenant_id, version_id, created_at DESC)`. `UNIQUE (tenant_id, version_id, bundle_sha256) WHERE kind = 'original'`.

**`report_files`** gains `manifest_sha256 text NULL`, `ledger_seq bigint NULL`, `rule_set text NULL`, set by `report_history.store_report_file` when the file belongs to a run.

### 9.4 The canonical artefact, and what byte for byte means

Three files, each JSON Lines, UTF-8, `\n` line ends, one object per line, keys in sorted order, no insignificant white space (`json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)`), numbers that are rates or scores written as strings with six decimal places.

| File | One line per | Fields | Line order |
|---|---|---|---|
| `findings.jsonl` | finding | `module`, `check_id`, `field`, `severity`, `dimension`, `passed`, `affected_count`, `total_count`, `pass_rate`, `rule_hash`, `error` | `module`, `check_id` |
| `records.jsonl` | failing record | `module`, `check_id`, `grain`, `record_key`, `input_hash` (hex or null) | `check_id`, `record_key` |
| `worklist.jsonl` | failing record | the `records` fields plus `state`, `decision`, `decision_seq`, `decided_at`, `actor_label`, `approver_label` | `check_id`, `record_key` |

Deliberately left out because they vary without the data varying: ids, timestamps of the run, durations, messages, sample records, cost figures, assignment and SLA state.

`state` in the work list is derived from the ledger at the pinned position: no decision gives `open`; `reject` or `waive` with an equal `input_hash` gives `accepted`; the same with a different hash gives `open_input_changed`; `accept` or `fix_value` gives `fix_approved`; `withdraw` or `reopen` gives `open`.

`result_sha256 = sha256(findings_sha256 + "\n" + records_sha256 + "\n" + worklist_sha256 + "\n")`.

**Byte for byte** means: for the same snapshot (same `manifest_sha256` and no erasure applied since), the same input bundle (`bundle_sha256`), the same ledger position and the same engine build, the three files produced by a replay are identical, byte for byte, to the three files derived from the original run, and two replays are identical to each other. `matches_original` is the comparison of `result_sha256`.

`guarantee.byte_exact` is false, with the reason listed, when any of these holds: the engine version differs from the original's; an erasure tombstone or compaction is newer than the original run (`erasure_applied`); the run has no input bundle because it predates Wave 1 (`inputs_reconstructed`); `rules = 'current'` (`current_rules`, by definition a different result). In those cases the replay still runs and reports its diff; it does not claim a match.

### 9.5 Service module `api/services/replay.py`

```python
def record_original(session, tenant_id: str, version_id: str) -> str | None
def request(session, tenant_id: str, version_id: str, *, rules: str = "as_run", ledger_seq: int | None = None,
            modules: list[str] | None = None, actor=None) -> dict          # creates the row, returns id and job id
def execute(session, tenant_id: str, replay_id: str) -> dict
def canonical_findings(rows: Iterable[dict]) -> Iterator[bytes]
def canonical_records(rows: Iterable[dict]) -> Iterator[bytes]
def worklist_state(decision: str | None, decision_hash: bytes | None, record_hash: bytes | None) -> str
def diff_page(session, tenant_id: str, replay_id: str, kind: str, change: str, limit: int, after: str | None) -> dict
def open_part(session, tenant_id: str, replay_id: str, part: str) -> Iterator[bytes]
```

`record_original` runs after every finished analysis. It reads `findings` and `finding_records` of the version from Postgres with server-side cursors, in canonical order, writes nothing to object storage, and stores the three digests, the counts, the bundle sha256, the manifest sha256 and the ledger head sequence at that moment in a `replay_runs` row of kind `original`. It also calls `ledger.anchor`.

`execute`:

1. Check the manifest is not purged (else fail with a clear message) and take a checks slot with the same advisory locks as `run_checks` (`_SLOT_KEY`, `_CHECKS_SLOTS`), so a replay and an analysis never share the worker's memory.
2. Load inputs: the bundle for `as_run` (rule files are written to a temporary directory and `checks.runner.RULES_DIR` is pointed at it for the duration, in this process only); for `current` the rules on disk and today's overrides, with reference values, configuration frames, `as_of` and offset still taken from the bundle. Without a bundle, only `current` is accepted and `as_of` comes from `run_checks.snapshot_as_of`.
3. Load the dataset with `workers.dataset.load_dataset(prefix, dictionary, modules, lazy=True)`, exactly as the analysis does.
4. Run `checks.runner.run_checks` per module with `on_result`, streaming each result's canonical lines to temporary files. Input digests are keyed with the tenant key, as in the analysis. Nothing is written to `findings`, `finding_records`, `record_issues` or `worklist`.
5. Sort and write `findings.jsonl` and `records.jsonl` with DuckDB (`columnar.copy_to`), which spills to disk under the memory limit.
6. Work list: `ledger.as_of(scope, ledger_seq)` as Arrow batches registered in DuckDB, left-joined to the records on `(check_id, record_key)`, written in order to `worklist.jsonl`.
7. Hash the three files while uploading them to `replays/<tenant>/<id>/`, compare with the original, compute the diff counts with DuckDB anti-joins against the original's records (read from Postgres as Arrow batches), fill the row.

Replays are deleted with the version by `purge_version` (lane A adds the `replays/<tenant>/` objects of the version's replay rows to `_storage_targets`, and the rows themselves to the purge).

---

## 10. Endpoints

All under `/api/v1`, all with `Depends(licensed_module())`, tenant RLS set as the sibling routes do, Pydantic response models, no stack traces. Lists are cursor paged (`limit` default 50, maximum 500; `after` is the last row's cursor).

### 10.1 Snapshots (`api/routes/snapshots.py`, lane A)

| Method and path | Permission | Request | Response |
|---|---|---|---|
| `GET /snapshots/{version_id}/manifest` | `view` | | `{version_id, manifest_sha256, sealed_at, sealed_by, extraction_mode, system_id, baseline_version_id, table_count, row_count, bytes, purged: bool, objects: [{kind, table, generation, row_count, bytes, sha256, schema_hash, reason}], events: [{event, table, detail, at}], pending_tombstones: [table], last_verified: {at, ok} or null}`. 404 when the version has no manifest |
| `POST /snapshots/{version_id}/verify` | `admin` | | 202 `{job_id}` |
| `GET /snapshots/{version_id}/delta` | `view` | | `{tables: [{table, inserted, updated, deleted, has_keys: bool}]}` (counts from `extraction_changes`, `has_keys` from the manifest) |
| `GET /snapshots/{version_id}/delta/{table}` | `view` | `op`, `limit`, `after` | `{items: [{record_key, op}], next}` |

### 10.2 Ledger (`api/routes/ledger.py`, lane B)

| Method and path | Permission | Request | Response |
|---|---|---|---|
| `GET /ledger` | `view` | `module`, `check_id`, `record_key`, `decision`, `actor`, `after_seq`, `limit` | `{items: [LedgerRow], next_seq}` |
| `GET /ledger/records/{module}/{record_key:path}` | `view`, object scope | `scope` optional | `{items: [LedgerRow]}` oldest first |
| `GET /ledger/head` | `view` | | `{last_seq, last_hash, anchored_seq, anchored_at}` |
| `GET /ledger/verify` | `admin` | | `{ok, rows_checked, anchors_checked, payloads_erased, errors: [str]}` |
| `GET /ledger/carry-forward/{version_id}` | `view` | | `{mode, considered, carried, reapplied, reopened, anchored, unanchored, rule_changed, ledger_seq_at}` or 404 |
| `POST /ledger/backfill` | `admin` | | 202 `{job_id}` |
| `GET /ledger/export` | `admin` | `format=jsonl|csv` | A streamed file; audited as `ledger.export` |

`LedgerRow`: `seq`, `decision`, `origin`, `reason`, `module`, `check_id`, `grain`, `record_key`, `field_set`, `field`, `value_before`, `value_after`, `note`, `anchored: bool`, `snapshot_version_id`, `rule_hash`, `actor_label`, `approver_label`, `decided_at`, `row_hash`. Hashes of input values are never returned.

### 10.3 Decision reviews (`api/routes/decision_reviews.py`, lane B)

| Method and path | Permission | Request | Response |
|---|---|---|---|
| `GET /decision-reviews` | `view` | `kind`, `status` (default `open`), `module`, `mine: bool`, `limit`, `after` | `{items: [Review], next, total}` |
| `GET /decision-reviews/summary` | `view` | | `{open: {input_changed, source_edit}, mine, shadow, oldest_at}` |
| `POST /decision-reviews/resolve` | `approve` | `{ids: [uuid] (1 to 500), action: 'confirm'|'revise'|'dismiss', note: str}` | `{updated, skipped: [{id, reason}]}`. 400 when the note is blank for `confirm`; 409 parts are reported in `skipped` |

`Review`: `id`, `kind`, `status`, `module`, `check_id`, `rule_message`, `grain`, `record_key`, `decision`, `decided_at`, `decided_by`, `before_values`, `after_values`, `changed_fields`, `timing`, `match`, `changed_by`, `changed_tcode`, `changed_at`, `change_count`, `version_id`, `issue_id`, `created_at`.

### 10.4 Source guard (`api/routes/source_guard.py`, lane C)

| Method and path | Permission | Request | Response |
|---|---|---|---|
| `GET /source-guard/runs` | `view` | `system_id`, `limit` | `{items: [{version_id, baseline_version_id, status, decisions_checked, flagged, flagged_named, tables_compared, tables_not_compared, changedocs, created_at}]}` |
| `POST /source-guard/run` | `admin` | `{version_id}` | 202 `{job_id}` |

### 10.5 Replays (`api/routes/replays.py`, lane C)

| Method and path | Permission | Request | Response |
|---|---|---|---|
| `POST /replays` | `analyse` | `{version_id, rules: 'as_run'|'current' = 'as_run', ledger_seq: int or null, modules: [str] or null}`; a null `ledger_seq` means the position recorded with the original run | 202 `{id, job_id}`. 404 unknown version, 409 no manifest or no original and `rules = 'as_run'`, 410 purged |
| `GET /replays` | `view` | `version_id` | `{items: [Replay]}` newest first |
| `GET /replays/{id}` | `view` | | `Replay` |
| `GET /replays/{id}/diff` | `view` | `kind=findings|records`, `change=new|gone|changed`, `limit`, `after` | `{items, next}` |
| `GET /replays/{id}/download` | `view` | `part=findings|records|worklist` | The canonical file, `application/x-ndjson` |

`Replay`: `id`, `version_id`, `kind`, `rules`, `status`, `ledger_seq`, `modules`, `rule_set`, `engine_version`, `manifest_sha256`, `result_sha256`, `findings_sha256`, `records_sha256`, `worklist_sha256`, `counts`, `matches_original`, `diff`, `guarantee`, `error`, `requested_by_label`, `created_at`, `finished_at`.

---

## 11. Celery tasks

All: `bind=True`, `soft_time_limit` and `time_limit`, idempotent, `workers.db.get_sync_engine()`, tenant set before any query. Beat entries go in `workers/scheduler.py` (`celery_app.conf.beat_schedule`).

| Task name | File | Runs when | Limits (soft, hard) |
|---|---|---|---|
| `workers.tasks.snapshots.verify_snapshot(tenant_id, version_id)` | `workers/tasks/snapshots.py` | `POST /snapshots/{id}/verify` | 1 h, 1 h 5 min |
| `workers.tasks.snapshots.nightly()` | same | Beat, daily 01:30 UTC. Per tenant: seal versions with no manifest (`backfill`), compact tombstones that are due, verify the least recently verified snapshots within the byte budget | 4 h, 4 h 10 min |
| `workers.tasks.ledger.backfill_ledger(tenant_id)` | `workers/tasks/ledger.py` | `POST /ledger/backfill`, and once per tenant from `anchor_nightly` when the tenant has decisions but no ledger rows | 1 h, 1 h 5 min |
| `workers.tasks.ledger.anchor_nightly()` | same | Beat, daily 01:10 UTC | 10 min, 12 min |
| `workers.tasks.decision_guard.run_source_guard(tenant_id, version_id)` | `workers/tasks/decision_guard.py` | Sent by name from `run_extraction._extract` after the seal, for a delta extraction that is not a `purpose` run; and `POST /source-guard/run` | 30 min, 35 min |
| `workers.tasks.replay.record_original(tenant_id, version_id)` | `workers/tasks/replay.py` | Sent by name at the end of `_run_checks`, after the version is marked finished | 30 min, 35 min |
| `workers.tasks.replay.run_replay(tenant_id, replay_id)` | same | `POST /replays` | Same as `run_checks` (`MERIDIAN_CHECKS_TIME_LIMIT`) |

Carry-forward is not a task: it runs inside `run_checks`, after `track`.

Cross-lane calls use `celery_app.send_task(<name>, args=[...])`, never an import, so a lane's file does not import another lane's task module.

Each task returns `{"status": "disabled"}` at once when its flag is off.

---

## 12. Feature G: frontend

No new route. Everything lands on existing screens, so no new help chapter mapping is needed, but the chapters named below gain a section. Every string goes through `t`, `tn` or `lc` with English, German and Japanese entries. No middle dot. Tokens only. Each view has the three states built with the kit parts already used on the same screen (`Skeleton`, `EmptyState`, `ErrorState` from `@/ui/kit`).

### 12.1 API client and fixtures

| File | Content |
|---|---|
| `frontend/lib/api/v2/ledger.ts` (new) | `getLedgerTrail`, `getLedgerHead`, `getCarryForward`, `getDecisionReviews`, `getDecisionReviewSummary`, `postResolveReviews`, with types `LedgerRow`, `Review`, `CarryForward` |
| `frontend/lib/api/v2/replay.ts` (new) | `getSnapshotManifest`, `postReplay`, `getReplays`, `getReplay`, `getReplayDiff`, `downloadReplayPart`, `getSourceGuardRuns` |
| `frontend/lib/api/v2/fixtures/ledger.ts`, `frontend/lib/api/v2/fixtures/replay.ts` (new) | Fixture answers for every read above, registered in `frontend/lib/api/v2/fixtures/index.ts` |
| `frontend/lib/v2/i18n/en.ts`, `de.ts`, `ja.ts` | New strings |

### 12.2 Decisions to review (features D and E)

Where: `frontend/ui/screens/work/Queues.tsx` (route `/work/queues`, `app/(app)/work/queues/page.tsx`). A new card, "Decisions to review", above "My queue", built in a new file `frontend/ui/screens/work/DecisionReviews.tsx` with its test.

- Header line: "{n} decisions need a second look" with two filter chips, "Values changed" (`input_changed`) and "Edited in SAP" (`source_edit`), and a "Mine" toggle. The URL parameter `review` preselects the chip, so the notification link lands filtered.
- Table columns: object, record key (Geist Mono), rule, the decision and who made it, what changed (changed fields; for a source edit "Changed by {user} with {tcode} on {date}" or "Changed in SAP, no change document"), found in run.
- A row opens a sheet (register `decision-review` in `frontend/ui/sheets.ts`, body in `frontend/ui/screens/work/sheets.tsx`): before and after values side by side with changed fields marked, the decision's note, and three actions: "Keep the decision" (asks for a reason, calls `confirm`), "Take the decision back" (`revise`, then opens the record), and for a source edit "Not relevant" (`dismiss`).
- Bulk: select rows, then "Keep the decision" or "Not relevant".
- Timing `before_decision` shows the line "This record had already changed in SAP when the decision was made."
- Loading: `Skeleton lines={5} label="Loading decisions to review"`.
- Empty: heading "No decision needs a second look", body "When a signed-off record changes in SAP, or its values change in a new run, it shows here with what changed."
- Error: heading "The decisions to review could not be loaded", retry "Try again".
- Shadow mode (`summary.shadow > 0` and nothing open): an information line "Carry-forward is in shadow mode. {n} decisions would have been reopened in the last run. An administrator can turn it on."

Also `frontend/ui/screens/work/CleanBoard.tsx`: one count chip "Decisions to review: {n}" linking to `/work/queues?review=open`, hidden at zero.

### 12.3 Record decision trail (features D and E)

Where: `frontend/ui/screens/work/RecordDetail.tsx`. A section "Decisions on this record" under the existing issue history, in a new file `frontend/ui/screens/work/DecisionTrail.tsx` with its test, using the kit `Timeline`.

- One entry per ledger row: decision in words ("Signed off as not an issue", "Accepted the risk", "Fix value approved", "Taken back", "Reopened: values changed", "Carried into run {n}"), who, approver when there is one, when, the note, and for a fix the old and new value.
- An entry not yet tied to values shows the chip "Not tied to values" with the tip "Made before values were tracked. It is tied to the record's values at the next run."
- Banner at the top of the record when it has an open review: "Changed in SAP by {user} with {tcode} on {date}, after this was signed off." with the action "Review".
- Loading: `Skeleton lines={3} label="Loading the decisions"`. Empty: heading "No decision on this record yet". Error: heading "The decisions could not be loaded", retry.

### 12.4 Run page (features D and F)

Where: `frontend/ui/screens/runs/Run.tsx`.

- In the run summary, a stat row from `getCarryForward(version)`: "Decisions carried {n}", "Reopened {n}", "Not tied to values {n}". Reopened links to the review queue filtered to this run. Hidden when the endpoint returns 404 (run predates Wave 1). In shadow mode the row is labelled "Shadow: nothing was changed".
- A sixth tab is not added (the five-view rule). Replay lives in the existing actions menu as "Replay this run" and in a card "Replays" at the foot of the run's first tab, in a new file `frontend/ui/screens/runs/Replays.tsx` with its test.
- "Replay this run" opens a sheet (register `run-replay` in `frontend/ui/sheets.ts`, body in `frontend/ui/screens/runs/sheets.tsx`): rules "As they were in this run" or "Today's rules"; decisions "As they stood when the run finished" or "As they stand now"; a line stating the snapshot digest (first 12 characters, Geist Mono) and whether the snapshot was verified. Submit starts the job and closes the sheet; the card shows progress through the existing job hairline (`JobHairline`).
- The card lists replays: when, who, rules, result. Result reads "Identical to the original run" with the result digest, or "Differs from the original run: {a} findings new, {b} gone, {c} records new, {d} gone", or "Not comparable: {reason}" using `guarantee.reasons` (engine build changed, records erased since, rules predate tracking, today's rules). Row actions: "See differences" (a `DataTable` over `getReplayDiff`) and "Download" with the three parts.
- Loading: `Skeleton lines={3} label="Loading replays"`. Empty: heading "This run has not been replayed", body "A replay runs rules again on the stored data of this run and proves whether the result is the same." Error: heading "The replays could not be loaded", retry. A purged run shows the action disabled with the tip "The data of this run was purged, so it cannot be replayed."

### 12.5 Extraction detail (features A and E)

Where: `frontend/ui/screens/runs/Extract.tsx`. A card "Stored data" from `getSnapshotManifest`: sealed at, tables, rows, the manifest digest, "Last verified {date}: unchanged" or "A stored table no longer matches its digest" (error tone), and a line per erasure event ("Records erased on request from {n} tables on {date}"). For a delta extraction, a line from `getSourceGuardRuns`: "{n} signed-off records were edited in SAP since their decision" linking to the review queue, and when `tables_not_compared` is not empty "Not checked: {tables}".

Loading, empty ("This extraction was stored before digests were kept") and error states as above.

### 12.6 Documentation owned by the frontend lane

`frontend/docs/guide/monitoring.md` and `frontend/docs/guide/run-compare.md` gain a section each (decisions to review; replay). `docs/journeys/find-fix-approve-send.md` and `docs/journeys/audit.md` gain the steps, so each feature sits in a journey. Run `npm run help:index`. Playwright: extend `frontend/e2e/journeys-work.spec.ts` with the review flow on fixtures.

---

## 13. Back-fill and rollback

### 13.1 Back-fill

- **Manifests.** `snapshot_store.backfill` seals every existing version that still has objects, `sealed_by = 'backfill'`. Such a manifest proves no change since the back-fill, not since the extraction; the screen says "digests kept since {sealed_at}". Run by the nightly task, at most 200 versions per tenant per night, newest first.
- **Ledger.** `ledger.backfill`, idempotent (it skips a key that already has a `decision_current` row), in `decided_at` order:
  - From `record_issues` with `status = 'accepted'`: `reject` or `waive` by `resolution`; actor, note and time from the newest `record_issue_events` row with `action = 'status'` and `to_value = 'accepted'` (`system` and `updated_at` when there is none); `snapshot_version_id = last_seen_version`; `judged_values` from that finding record when it still exists.
  - From `remediation_items` of batches that were approved and not sent back: `accept` or `fix_value` as in section 6.3, with the batch's maker, approver and `approved_at`.
  - All rows get `origin = 'backfill'`, `source_table = 'backfill'`, `input_hash = NULL`. No input hash can be reconstructed, because stored values are masked and older runs kept none. The first run after the upgrade anchors each one (section 7.3). This is trust on first use and the carry-forward summary counts it as `anchored`.
  - Ends with `ledger.anchor` and an audit row `ledger.backfill` with the counts.
- **Input hashes.** Not back-filled. Findings of runs before the upgrade have `input_hash = NULL`.
- **Originals.** No `replay_runs` original is made for runs before the upgrade. Such a run can be replayed with today's rules only, and is never reported as identical.

### 13.2 Rollback

| Level | Action | Effect |
|---|---|---|
| Behaviour | `MERIDIAN_LEDGER_CARRY_FORWARD=off`, `MERIDIAN_SOURCE_GUARD=false`, `MERIDIAN_REPLAY=false`, `MERIDIAN_SNAPSHOT_MANIFEST=false`, `MERIDIAN_LEDGER_INPUT_HASH=false`; restart api and worker | The platform behaves as before Wave 1. Tables stay. Nothing is lost. |
| Ledger capture | `ALTER TABLE record_issue_events DISABLE TRIGGER decision_capture_event; ALTER TABLE remediation_batches DISABLE TRIGGER decision_capture_batch;` | No ledger rows are written. On re-enable, run `POST /ledger/backfill` to pick up decisions made meanwhile (they arrive as `backfill` rows). |
| Erasure | `MERIDIAN_SNAPSHOT_ERASURE_COMPACT_DAYS=0` is the default and equals today's behaviour | |
| Schema | `alembic downgrade 195` | Drops in reverse: 200 (capture triggers), 199, 198, 197, 196. Ledger rows are lost, so `GET /ledger/export` first. `finding_records.input_hash` and `tenants.ledger_hash_key` are dropped. Objects under `_delta/`, `rulepacks/` and `replays/` are left in storage and removed by the tenant storage sweep; add the three prefixes to `retention._tenant_storage_prefixes`. |

A reopened issue is not rolled back by turning carry-forward off; it stays open until a steward signs it off again. That is the reason the default is `shadow`.

---

## 14. Performance budget

| Item | Budget | How it is held |
|---|---|---|
| Existing 400k check | `tests/checks/test_perf_400k.py` keeps `BUDGET_SECONDS = 60` unchanged with input hashing on | The file is not edited |
| Input digests | 400,000 failing rows with three judged fields hashed in at most 3 s; at most 5% added wall time on the 400k test | New perf test, marker `perf`, added to `.github/workflows/perf-400k.yml` |
| Sealing | Adds at most 2% to extraction wall time | sha256 of bytes already in memory; no object is read back |
| Storage | `finding_records.input_hash` adds 33 bytes a row (about 175 MB at 5.3 million failing records) | bytea, no index |
| Ledger capture | 5,000 decisions in one transaction add at most 3 s at commit | Perf test on Postgres |
| Carry-forward | 100,000 standing decisions against 400,000 finding records in at most 10 s; one statement per case, each bounded by the batch size already used in `track` (`MERIDIAN_LIFECYCLE_RECORDS`) | Perf test on Postgres |
| DuckDB memory | Peak resident growth of a task at most `memory_limit` plus 256 MB; `memory_limit` at most one eighth of the container limit by default | Test measures `resource.getrusage` before and after a join of 400,000 delta keys with 100,000 decisions; budget 5 s |
| Source guard | At most 60 s for a delta of one million changed keys | DuckDB join, results streamed |
| Replay | At most 1.25 times the wall time of the original analysis, never more than one run of rules in memory at a time (checks slot) | Reuses `load_dataset(lazy=True)` |
| API reads | Ledger trail, review list, manifest: p95 under 300 ms at 100,000 ledger rows | Indexes in sections 6.1 and 7.4 |
| Nightly verification | Bounded by `MERIDIAN_SNAPSHOT_VERIFY_GB_PER_NIGHT`; streamed in 8 MiB parts | |

---

## 15. Acceptance tests

Postgres tests end in `_pg.py` like their siblings. Each lane's tests live in its own files.

### Spine

| Test | Asserts |
|---|---|
| `tests/test_migration_196_199_pg.py::test_tables_have_forced_rls` | Every new table has `relrowsecurity` and `relforcerowsecurity`, and a second tenant reads no row |
| `::test_snapshot_tables_refuse_update_and_delete` | UPDATE, DELETE and TRUNCATE raise; DELETE passes under `app.snapshot_purge` |
| `::test_ledger_chain_and_guard` | Three inserts give seq 1 to 3 linked by `prev_hash`; UPDATE and DELETE raise; the erasure UPDATE passes and the row still verifies |
| `::test_decision_current_follows_ledger` | The projection holds the newest row per key; an `anchor` row changes only the hash columns |
| `tests/test_migration_round_trip_pg.py` (existing) | Upgrade to head and downgrade to 195 leave the schema as before |
| `tests/test_columnar_engine.py::test_duckdb_imports_and_reads_arrow_dataset` | The pinned DuckDB reads a local Parquet dataset written by pyarrow 26 and pandas 3 strings |

### Lane A

| Test | Asserts |
|---|---|
| `tests/test_snapshot_store.py::test_schema_hash_is_stable_and_order_sensitive` | Same schema, same hash; a renamed, retyped or reordered column changes it |
| `::test_manifest_digest_is_order_independent` | Objects in any order give one digest; one changed sha256 changes it |
| `tests/test_snapshot_store_pg.py::test_seal_is_idempotent` | A second `seal` of a version returns the same id and writes nothing |
| `::test_extraction_seals_every_stored_table` | After a fake extraction, one object row per table with the sha256 of the uploaded bytes and the right row count |
| `::test_delta_sets_list_inserted_updated_deleted_keys` | A baseline and a delta with one insert, one update and one delete give a delta object with exactly those three keys, ops and key columns |
| `::test_delta_objects_are_not_listed_as_tables` | `load_dataset` and the process discovery listing of the version prefix see no `_delta` object |
| `::test_changedocs_object_holds_only_dictionary_fields` | The stored `CDHDR` object has only fields the dictionary table holds, and none when the table is missing |
| `::test_erasure_hides_rows_at_read_and_keeps_generation_one_digest` | After an erasure with compaction off, readers see no row of the subject, the stored bytes still match the sealed sha256, and a `tombstone` event exists |
| `::test_compaction_appends_generation_and_event` | With compaction on, generation 2 exists with a new sha256 and `reason = 'erasure'`, generation 1's row is unchanged, the stored bytes hold no row of the subject |
| `::test_verify_detects_a_changed_object` | Overwriting an object outside `snapshot_store` gives `verify_failed`, an audit row and `ok = False` |
| `::test_purge_keeps_manifest_and_marks_purged` | After `purge_version` the manifest rows remain, a `purged` event exists, the `_delta` prefix is gone |
| `tests/test_columnar_engine.py::test_connect_applies_limits_and_blocks_extensions` | `memory_limit`, `threads`, temp directory are set, extension autoinstall and autoload are off, configuration is locked |
| `::test_table_view_pushes_projection` | Selecting two columns of a wide local table reads only those columns (asserted through a counting filesystem wrapper) |
| `::test_pending_tombstones_are_filtered_before_duckdb_reads` | A table with a pending tombstone returns no suppressed row through `table_view` |
| `::test_record_across_masks_sensitive_columns` | A sensitive column comes back masked |
| `tests/test_columnar_perf.py::test_join_400k_keys_within_memory_and_time` (perf) | The budget of section 14 |
| `tests/test_snapshots_route_pg.py` | Manifest, delta list and delta page shapes; 404 without a manifest; another tenant gets 404 |

### Lane B

| Test | Asserts |
|---|---|
| `tests/checks/test_input_digest.py::test_field_order_does_not_matter` | Columns given in any order give the same digest |
| `::test_null_blank_and_trailing_space_are_equal` | `None`, `NaN`, `""`, and a value with trailing spaces against the same without |
| `::test_leading_space_case_and_value_change_differ` | Each of the three changes the digest |
| `::test_nfc_normalisation` | A composed and a decomposed form of one string give the same digest |
| `::test_field_name_is_part_of_the_message` | Values swapped between two fields change the digest |
| `::test_masked_columns_are_hashed_unmasked` | Two different values of a sensitive column give different digests while `failing_record_values` shows both masked |
| `::test_golden_vector` | A fixed frame gives a fixed hex digest written in the test, so the algorithm cannot drift unnoticed |
| `::test_digests_are_parallel_to_keys` | Same length and order as `failing_record_keys`, also for `ddic_conformance` |
| `tests/checks/test_perf_input_hash.py::test_400k_rows_three_fields` (perf) | At most 3 s |
| `tests/test_ledger_capture_pg.py::test_sign_off_not_an_issue_writes_reject` | `POST /work/decide` with `not_an_issue` gives one `reject` row with the actor, note, `input_hash` of the finding record and `judged_values` |
| `::test_accept_risk_writes_waive` | The same for `accept_risk` |
| `::test_bulk_status_writes_one_row_per_issue` | `POST /record-issues/bulk` to accepted over 50 issues gives 50 rows |
| `::test_undo_writes_withdraw` | `POST /actions/undo` of a sign-off gives a `withdraw` row that supersedes the sign-off |
| `::test_batch_approval_writes_fix_rows_with_maker_and_approver` | Approving a batch with one rule-proposed and one steward-entered item gives `accept` and `fix_value`, actor the maker, approver the approver, old and new value set |
| `::test_send_back_withdraws` | Sending an approved batch back gives `withdraw` rows |
| `::test_event_before_update_order_is_irrelevant` | A transaction that inserts the event first and updates the issue after gives the same ledger row |
| `::test_sandbox_scope_is_not_captured` | No row for a `sandbox:` scope |
| `::test_capture_is_idempotent_per_source` | The unique index refuses a second row for the same event |
| `::test_5000_decisions_commit_within_budget` (perf) | Section 14 |
| `tests/test_ledger_service_pg.py::test_verify_passes_then_detects_tamper` | `verify` is ok; after a superuser edits a row it reports that row |
| `::test_anchor_is_in_audit_chain_and_checked` | `anchor` writes one `ledger.anchor` audit row; `audit_chain.verify` still passes; `ledger.verify` checks it |
| `::test_rebuild_current_equals_projection` | Truncating and rebuilding `decision_current` gives the same rows |
| `::test_erase_subject_nulls_payload_and_chain_still_verifies` | After erasure the key and payload are NULL, the projection and reviews of the key are gone, `verify` is ok with `payloads_erased` counted |
| `::test_backfill_is_idempotent_and_unanchored` | Two runs give the same row count; rows have `origin = 'backfill'` and no input hash |
| `tests/test_carry_forward_pg.py::test_unchanged_values_stay_accepted_and_write_nothing` | A second run with the same values: issue still accepted, no new ledger row, `carried = 1` |
| `::test_changed_value_reopens_with_before_and_after` | A second run with one judged value changed: issue `open`, event `decision_reopened`, ledger `reopen`, one open review with `before_values`, `after_values` and the changed field |
| `::test_change_outside_judged_fields_does_not_reopen` | A change in a column the rule does not read leaves the decision carried |
| `::test_resolved_then_failing_again_with_same_values_is_reapplied` | Issue returns to `accepted`, event `decision_carried`, ledger row with origin `carry` |
| `::test_backfilled_decision_is_anchored_on_first_run` | An `anchor` row appears and the next run with a changed value reopens it |
| `::test_shadow_mode_changes_no_issue` | Reviews with `status = 'shadow'`, issue untouched, summary counts filled |
| `::test_not_the_newest_run_is_skipped` | Re-analysing an older version writes nothing |
| `::test_rule_change_alone_is_counted_not_reopened` | `rule_changed = 1`, issue still accepted |
| `::test_100k_decisions_within_budget` (perf) | Section 14 |
| `tests/test_decision_reviews_pg.py::test_confirm_resigns_with_new_hash` | After `confirm`, the issue is accepted, a ledger row with origin `review` holds the new hash, and the next unchanged run carries it |
| `::test_revise_withdraws` | Ledger `withdraw`, issue open, review `revised` |
| `::test_resolve_needs_approve_permission_and_note` | 403 without the permission, 400 without a note |
| `::test_one_live_review_per_decision` | A second `open_review` for the same decision returns None |
| `tests/test_ledger_route_pg.py` | Shapes of section 10.2; no input hash in any response; tenant isolation |

### Lane C

| Test | Asserts |
|---|---|
| `tests/test_source_guard_pg.py::test_changed_record_after_decision_is_flagged_with_user_and_tcode` | A decision, then a delta whose set holds the key and a change document after the decision time: one `source_edit` review with `changed_by`, `changed_tcode`, `changed_at`, `timing = 'after_decision'`, `match = 'record'` |
| `::test_change_before_decision_is_flagged_as_before` | `timing = 'before_decision'` |
| `::test_row_hash_change_without_change_document_is_unknown` | `timing = 'unknown'`, no user |
| `::test_unchanged_record_is_not_flagged` | No review |
| `::test_subset_key_layout_matches` | A decision keyed on fewer fields than the table's key matches the delta row |
| `::test_table_over_hash_limit_uses_object_match` | `match = 'object'` from the change document alone |
| `::test_uncovered_grain_is_reported_not_checked` | Listed in `tables_not_compared` |
| `::test_rerun_adds_nothing` | A second run leaves the same reviews |
| `::test_sap_local_time_uses_offset` | `changed_at` shifts by `sap_utc_offset_seconds` |
| `::test_notification_holds_no_value_or_user_name` | The inbox row has a count and a link only |
| `tests/test_replay_inputs_pg.py::test_same_inputs_one_bundle` | Two captures of equal inputs give one sha256 and one stored object |
| `::test_bundle_round_trip` | `load(capture(x)) == x` |
| `tests/test_replay_canonical.py::test_line_format_and_order` | Sorted keys, no white space, six-decimal rate strings, sorted lines, `\n` ends |
| `::test_worklist_state_table` | Every row of the state table in section 9.4 |
| `tests/test_replay_pg.py::test_replay_is_byte_identical_to_original` | A run, then `record_original`, then a replay `as_run` at the recorded ledger position: the three files have the original's three sha256 values, `matches_original` is true, `guarantee.byte_exact` is true |
| `::test_two_replays_are_byte_identical` | Two replays of the same request produce files with equal bytes, compared byte by byte, not only by digest |
| `::test_replay_after_rule_edit_as_run_still_matches` | After a rule file changes on disk, an `as_run` replay still matches; a `current` replay reports a diff and `byte_exact` false with reason `current_rules` |
| `::test_later_decision_changes_only_the_worklist` | A replay at a later ledger position has equal findings and records digests and a different work list digest |
| `::test_replay_writes_nothing_to_findings_or_issues` | Row counts and `updated_at` of `findings`, `finding_records`, `record_issues`, `worklist` are unchanged |
| `::test_erasure_since_original_is_declared` | `byte_exact` false with reason `erasure_applied` |
| `::test_engine_version_change_is_declared` | `byte_exact` false with reason `engine_version` |
| `::test_purged_snapshot_is_410` | |
| `::test_replay_takes_a_checks_slot` | With the slot held, the task retries and does not load the dataset |
| `tests/test_replay_route_pg.py`, `tests/test_source_guard_route_pg.py` | Shapes of sections 10.4 and 10.5; tenant isolation |
| `tests/test_report_provenance_pg.py::test_stored_report_file_is_stamped` | A stored run report carries the manifest digest, ledger position and rule set |

### Lane D

| Test | Asserts |
|---|---|
| `frontend/ui/screens/work/DecisionReviews.test.tsx` | Loading, empty, error and filled states; the chip filter; `confirm` asks for a reason; the shadow line |
| `frontend/ui/screens/work/DecisionTrail.test.tsx` | Each decision in words; the "Not tied to values" chip; the banner with user and transaction |
| `frontend/ui/screens/runs/Replays.test.tsx` | The three result sentences; each not-comparable reason; the disabled action on a purged run |
| `frontend/ui/screens/runs/Run.test.tsx`, `Extract.test.tsx` (extended) | The carry-forward row and the stored data card, and that both hide on 404 |
| `frontend/lib/api/v2/fixtures/fixtures.test.ts` (existing) | New fixtures registered |
| Existing gates | `npm run lint:tokens`, `node scripts/i18n-extract.mjs` (0 untranslated, 0 missing, 0 gaps), the middle dot test, `lib/v2/help.test.ts` |
| `frontend/e2e/journeys-work.spec.ts` (extended) | On fixtures: open the queue from a notification link, keep one decision, take one back |

---

## 16. Build lanes

One short serial step, then four lanes in separate worktrees. File ownership is disjoint. A lane that needs a change in a file it does not own stops and reports it; it does not edit the file.

### 16.1 Step 0: spine (one agent, merges first, before any lane starts)

Purpose: fix every shared file and every interface once, so the lanes never touch the same file.

Owns:

- `requirements.txt`, `requirements.lock`, `THIRD_PARTY_NOTICES.md`
- `api/config.py`, `.env.example`
- `db/migrations/versions/196_snapshot_manifest.py`, `197_decision_ledger.py`, `198_decision_reviews.py`, `199_replay.py` (revisions `"196"` to `"199"`, each `down_revision` the one before; 196 revises `"195"`)
- `db/schema.py` (models for the new tables and columns)
- `api/main.py` (register the five new routers)
- `workers/celery_app.py`, `workers/scheduler.py` (task imports and the two beat entries)
- Interface stubs, each with the exact signatures of this document and a body that raises `NotImplementedError` (routers are empty, tasks return `{"status": "disabled"}`):
  `api/services/snapshot_store.py`, `api/services/columnar.py`, `api/services/ledger.py`, `api/services/ledger_carry.py`, `api/services/decision_reviews.py`, `api/services/source_guard.py`, `api/services/replay.py`, `api/services/replay_inputs.py` (the `RunInputs` dataclass complete), `api/routes/snapshots.py`, `api/routes/ledger.py`, `api/routes/decision_reviews.py`, `api/routes/source_guard.py`, `api/routes/replays.py`, `workers/tasks/snapshots.py`, `workers/tasks/ledger.py`, `workers/tasks/decision_guard.py`, `workers/tasks/replay.py`
- `tests/test_migration_196_199_pg.py`, `tests/test_columnar_engine.py` (the import test only)
- `CLAUDE.md` (migration head and counts)

After the spine merges, the stub files belong to the lanes below.

### 16.2 Lanes

**Lane A: snapshots and columnar engine** (features A and B)

- `api/services/snapshot_store.py`, `api/services/columnar.py`
- `api/services/delta_extraction.py`
- `workers/tasks/run_extraction.py`
- `api/services/connectivity_manager.py` (only `_delta_keys` and the plumbing that hands its `CDHDR` rows to the extraction)
- `sap/change_documents.py`
- `api/services/subject_requests.py`, `api/services/purge.py`, `api/routes/retention.py`
- `api/routes/snapshots.py`, `workers/tasks/snapshots.py`
- `tests/test_snapshot_store.py`, `tests/test_snapshot_store_pg.py`, `tests/test_snapshots_route_pg.py`, `tests/test_columnar_engine.py`, `tests/test_columnar_perf.py`

Calls into other lanes, by interface only: `ledger.erase_subject` from the erasure path; `send_task("workers.tasks.decision_guard.run_source_guard", ...)` after the seal.

**Lane B: decision ledger and carry-forward** (features C and D)

- `db/migrations/versions/200_decision_capture.py` (revision `"200"`, revises `"199"`)
- `checks/base.py`, `checks/ddic_conformance.py`
- `api/services/record_issues.py`
- `workers/tasks/run_checks.py`
- `api/services/ledger.py`, `api/services/ledger_carry.py`, `api/services/decision_reviews.py`
- `api/routes/ledger.py`, `api/routes/decision_reviews.py`, `workers/tasks/ledger.py`
- `.github/workflows/perf-400k.yml` (add the new perf test)
- `tests/checks/test_input_digest.py`, `tests/checks/test_perf_input_hash.py`, `tests/test_ledger_capture_pg.py`, `tests/test_ledger_service_pg.py`, `tests/test_carry_forward_pg.py`, `tests/test_decision_reviews_pg.py`, `tests/test_ledger_route_pg.py`

Calls into other lanes, by interface only: `replay_inputs.capture(...)` where `rule_set` is computed; `send_task("workers.tasks.replay.record_original", ...)` at the end of the run.

**Lane C: source edit guard and replay** (features E and F)

- `api/services/source_guard.py`, `api/services/replay.py`, `api/services/replay_inputs.py`
- `api/routes/source_guard.py`, `api/routes/replays.py`
- `workers/tasks/decision_guard.py`, `workers/tasks/replay.py`
- `api/services/report_history.py` (the provenance stamp only)
- `tests/test_source_guard_pg.py`, `tests/test_source_guard_route_pg.py`, `tests/test_replay_inputs_pg.py`, `tests/test_replay_canonical.py`, `tests/test_replay_pg.py`, `tests/test_replay_route_pg.py`, `tests/test_report_provenance_pg.py`

Uses lane A (`snapshot_store`, `columnar`) and lane B (`ledger.as_of`, `ledger.anchor`, `decision_reviews.open_review`) through the spine's signatures. While A and B are in flight, lane C writes its unit tests against fakes of those functions; its Postgres tests run for real after it rebases on A and B.

**Lane D: frontend** (feature G)

- Everything under `frontend/` named in section 12
- `docs/journeys/find-fix-approve-send.md`, `docs/journeys/audit.md`

Builds on fixtures against the response shapes of section 10 and needs no backend lane to be finished.

### 16.3 Merge order

1. Spine
2. Lane A
3. Lane B
4. Lane C (rebased on A and B; its full test file set must pass on the rebased branch)
5. Lane D (any time after the spine; last by default, so its e2e run sees the real API shapes)

A and B do not depend on each other and can merge in either order. No lane other than B adds a migration. If lane A or C finds that it needs a schema change, it reports it; the change is added as 201 after lane B's 200 has merged.

After the last merge: set `MERIDIAN_LEDGER_CARRY_FORWARD=shadow` on the first customer box, run `POST /ledger/backfill`, read the shadow summary of two runs, then switch to `on`.

---

## 17. Open decisions, and the choice made

| # | Question | Choice made in this specification |
|---|---|---|
| 1 | Erasure: overlay only, or also remove the bytes? | Overlay at once (digests stay valid), and physical removal kept as an audited new generation, default inside the request as today. A pure overlay would leave erased personal data in object storage for good, which weakens what the platform does now. `MERIDIAN_SNAPSHOT_ERASURE_COMPACT_DAYS=-1` gives the pure overlay if the owner wants it. |
| 2 | DuckDB version | `duckdb>=1.4,<1.5` (the long-term-support line). Verified by the spine (2026-12-23): duckdb 1.4.5 installs on Python 3.12 (macOS arm64) beside the locked pandas 3.0.6 and pyarrow 26.0.0, and `tests/test_columnar_engine.py` passes. Locked at `duckdb==1.4.5`. Linux amd64 wheel not exercised here; CI covers it. |
| 3 | How DuckDB reaches object storage | Through pyarrow's S3 filesystem, no DuckDB extension, because an extension download is network egress. |
| 4 | Where delta sets live | Parquet objects under `staging/<tenant>/_delta/<version>/`, listed in the manifest. Not Postgres rows. |
| 5 | How decisions reach the ledger | Deferred database triggers on `record_issue_events` and `remediation_batches`, because ten modules write decisions and a helper call would be missed by one of them sooner or later. |
| 6 | Meaning of "chained into audit_chain" | The ledger has its own chain of the same construction, anchored into `audit_log` by `ledger.anchor` rows; `ledger.verify` checks both. One audit row per decision would have flooded the audit log. |
| 7 | Decision vocabulary | `reject` (not an issue), `waive` (accepted risk), `accept` (proposed value approved), `fix_value` (steward value approved), plus `withdraw` and `reopen` for the life cycle. |
| 8 | Input hash: keyed or plain | Keyed with a per-tenant key that is separate from the JWT secret, so low-entropy personal values cannot be recovered from a leaked ledger and a JWT rotation does not reopen everything. |
| 9 | Null against blank, and white space | Null equals blank; trailing spaces ignored; leading spaces and case kept. |
| 10 | Does a rule change reopen a decision? | No. It is counted (`rule_changed`) and the rule hash is kept on the ledger row. Reopening on rule change can be a later setting. |
| 11 | Decisions made before Wave 1 | Back-filled without an input hash and anchored to the values of the first run after the upgrade (trust on first use), counted and shown as such. |
| 12 | Carry-forward default | `shadow`. It reopens signed-off work, so the first runs only report what they would do. |
| 13 | Source edit guard scope | Record-level match from the delta set, with user and transaction from `CDHDR` for the three mapped object classes; object-level match only where a table is too large to compare. Field-level detail from `CDPOS` is left for a later wave. A change made before the decision but after its snapshot is also flagged. |
| 14 | Historical rule versions | Rule content and every other run input are stored per run (the input bundle) and run by the current engine. A historical engine build is not kept; a replay across builds says it is not byte-exact. |
| 15 | Byte for byte | Defined on a canonical three-file artefact, not on PDF or workbook reports, which carry render timestamps. Stored report files are stamped with their provenance now; rebuilding them from a replay is a later wave. |
| 16 | Snapshots of uploads | Sealed by the nightly back-fill, not at upload time, to keep `api/routes/upload.py` out of Wave 1. |
| 17 | Object lock | Not assumed. Immutability is by code path and proven by scheduled verification. |
| 18 | Ledger analytics on DuckDB | Not in Wave 1. The ledger is in Postgres and small; SQL there is enough. DuckDB is used only where snapshot Parquet is read. |
