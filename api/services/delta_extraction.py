"""Delta extraction: read only what changed, and log what changed per table (migration 111).

A sync profile with ``extraction_mode = 'delta'`` extracts against the previous extraction of the same system,
objects and scope (workers/tasks/run_extraction.delta_baseline). Per table, in this order:

  change documents   tables SAP's change documents cover (CDHDR) re-read only the changed keys (existing path,
                     api/services/connectivity_manager._delta_read)
  change date        when the previous extraction left row hashes (record_hashes), a table whose data dictionary
                     entry has a date-of-last-change field (sap/data_dictionary.get_change_date_field) is read
                     ``field >= since`` and merged by key over the previous extraction's rows; a merged count that
                     disagrees with SAP's row count falls back to a full read (deleted records leave no change date)
  full read          everything else

SuccessFactors raw entity sets (connectivity_manager._sf_every_entity_set) take the same flow per set: a set whose
$metadata has a filterable last-change stamp (sap/successfactors.LAST_MODIFIED) and a watermark in the baseline's
coverage is read ``stamp gt <watermark>`` (every effective-dated record, fromDate 1900-01-01) and merged by its
$metadata key over the baseline (``mode: last_modified``); any other set is read in full and compared by row hash
(``mode: hash``). Each set's watermark is the greatest stamp it read less ``SF_OVERLAP``, kept in its coverage entry, so
it advances only once the set is stored. SF returns no deleted rows: a delta never removes one. Deletions show on the
periodic full read (run_extraction.DELTA_FULL_DAYS) as keys the row hash comparison finds gone.

Every data table of a delta extraction is then compared by row hash with the previous extraction (record_hashes:
``module`` = the table's object, ``record_key`` = ``TABLE:<record key>``, ``row_hash`` = a hash of the row's fields)
and logged in extraction_changes: rows read from SAP, inserted, updated, deleted, unchanged and the read time. The
hashes are then replaced by this extraction's, within the extraction's system and scope (migration 234), so two
systems or two scopes running the same object never replace each other's. Tables over ``HASH_ROW_LIMIT`` rows keep
no hashes; a table SAP counts above connectivity_manager.STREAM_ROWS is streamed in full and compared in DuckDB
(``diff_columnar``) instead of being merged over the baseline in memory.
"""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from datetime import datetime, timedelta

import pandas as pd
from sqlalchemy import text

HASH_ROW_LIMIT = 2_000_000
_CHUNK = 5_000


def change_date_where(field: str, since: str) -> str:
    """The RFC_READ_TABLE condition for rows changed on or after ``since`` (YYYYMMDD)."""
    if not (since.isdigit() and len(since) == 8) or not field.replace("_", "").isalnum():
        raise ValueError("since must be YYYYMMDD and field a plain field name")
    return f"{field} >= '{since}'"


# re-read this far behind the last stamp seen: rows committed late, and SF clocks, are not missed
SF_OVERLAP = timedelta(minutes=int(os.getenv("MERIDIAN_SF_DELTA_OVERLAP_MINUTES", "10")))


def sf_since_filter(prop: str, edm_type: str, watermark: str) -> str:
    """The OData V2 $filter for rows changed after ``watermark`` (ISO, UTC) in the literal ``edm_type`` needs."""
    datetime.fromisoformat(watermark)  # a malformed watermark never reaches the URL
    if not prop.isalnum():
        raise ValueError("prop must be a plain property name")
    if edm_type == "Edm.DateTimeOffset":
        return f"{prop} gt datetimeoffset'{watermark}Z'"
    return f"{prop} gt datetime'{watermark}'"


def sf_watermark(latest: str | None, now: datetime) -> str | None:
    """The watermark after a read whose greatest last-change stamp was ``latest`` (odata_date form), never later than
    ``now`` (naive UTC; a stamp in the future would hide every later change), less SF_OVERLAP, as
    ``YYYY-MM-DDTHH:MM:SS``. None when the read saw no stamp."""
    if not latest:
        return None
    return (min(datetime.fromisoformat(latest[:19]), now) - SF_OVERLAP).strftime("%Y-%m-%dT%H:%M:%S")


def sf_watermarks(coverage: list | None) -> dict[str, str]:
    """{set: watermark} of the sets a baseline stored (its coverage entries)."""
    return {c["table"]: c["watermark"] for c in coverage or () if isinstance(c, dict) and c.get("watermark")
            and c.get("status") == "live"}


def merge_by_key(baseline: pd.DataFrame, fresh: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
    """The previous rows whose key was not re-read, plus every re-read row (a hashed key join, no per-row Python)."""
    if not keys:
        return fresh
    reread = pd.MultiIndex.from_frame(fresh[keys].astype(str))
    gone = pd.MultiIndex.from_frame(baseline[keys].astype(str)).isin(reread)
    return pd.concat([baseline[~gone], fresh], ignore_index=True)


def scope_key(scope: dict | None) -> str:
    """The record_hashes scope of an extraction: '' unscoped, else a stable hash of the scope."""
    if not scope:
        return ""
    return hashlib.sha256(json.dumps(scope, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()[:32]


def row_hashes(df: pd.DataFrame, key_cols: list[str]) -> pd.Series:
    """{record key: row hash} of a frame with ``TABLE.FIELD`` columns (hash over every column, sorted)."""
    from checks.base import record_keys

    cols = sorted(df.columns)
    hashed = pd.util.hash_pandas_object(df[cols].astype("string").fillna(""), index=False)
    out = pd.Series(hashed.map(lambda h: f"{int(h):016x}").to_numpy(), index=record_keys(df, key_cols).to_numpy())
    return out[~out.index.duplicated(keep="last")]


@dataclass
class TableChange:
    table: str
    mode: str
    rows_read: int
    rows_total: int
    inserted: int | None = None
    updated: int | None = None
    deleted: int | None = None
    unchanged: int | None = None
    duration_s: float | None = None
    method: str | None = None  # 'hash' (row hashes in Postgres), 'columnar' (DuckDB between two snapshots) or None

    @property
    def changed(self) -> int | None:
        if self.inserted is None:
            return None
        return self.inserted + (self.updated or 0) + (self.deleted or 0)


def diff(previous: dict[str, str], current: pd.Series) -> tuple[int, int, int, int]:
    """(inserted, updated, deleted, unchanged) of the current hashes against the previous ones."""
    keys = set(current.index)
    inserted = sum(1 for k in keys if k not in previous)
    same = sum(1 for k, h in current.items() if previous.get(k) == h)
    updated = len(keys) - inserted - same
    deleted = sum(1 for k in previous if k not in keys)
    return inserted, updated, deleted, same


def diff_keys(previous: dict[str, str], current: pd.Series) -> pd.DataFrame:
    """The changed keys behind ``diff``: columns ``record_key``, ``op`` (I, U, D), ``hash_before``, ``hash_after``,
    in record key order. Unchanged keys are not listed."""
    prev = pd.Series(previous, dtype=object)
    cur = current.astype(object)
    both = cur.index.intersection(prev.index)
    moved = both[cur[both].to_numpy() != prev[both].to_numpy()]
    new, gone = cur.index.difference(prev.index), prev.index.difference(cur.index)
    parts = [(new, "I", None, cur), (moved, "U", prev, cur), (gone, "D", prev, None)]
    frames = [pd.DataFrame({"record_key": list(idx), "op": op,
                            "hash_before": [b[k] for k in idx] if b is not None else "",
                            "hash_after": [a[k] for k in idx] if a is not None else ""})
              for idx, op, b, a in parts if len(idx)]
    if not frames:
        return pd.DataFrame({c: pd.Series([], dtype=object) for c in ("record_key", "op", "hash_before", "hash_after")})
    return pd.concat(frames, ignore_index=True).sort_values("record_key", kind="stable", ignore_index=True)


def hashes_exist(session, tenant_id: str, version_id: str | None) -> bool:
    if not version_id:
        return False
    return session.execute(text("SELECT 1 FROM record_hashes WHERE tenant_id = :t AND version_id = CAST(:v AS uuid) LIMIT 1"),
                           {"t": tenant_id, "v": version_id}).fetchone() is not None


def _prefix(table: str) -> str:
    return f"{table}:"


def previous_hashes(session, tenant_id: str, module: str, table: str, system_id: str = "",
                    scope: str = "") -> dict[str, str]:
    """The table's hashes the baseline left: those of the same system and scope (the baseline is always of both)."""
    p = _prefix(table)
    return {r[0][len(p):]: r[1] for r in session.execute(text(
        "SELECT record_key, row_hash FROM record_hashes WHERE tenant_id = :t AND system_id = :s AND scope_key = :sc "
        "AND module = :m AND starts_with(record_key, :p)"),
        {"t": tenant_id, "s": system_id, "sc": scope, "m": module, "p": p}).fetchall()}


def store_hashes(session, tenant_id: str, version_id: str, module: str, table: str, hashes: pd.Series,
                 system_id: str = "", scope: str = "") -> None:
    """Replace the table's hashes of this system and scope with this extraction's: upsert the current rows, drop the
    keys that are gone. Another system's or scope's hashes are never touched."""
    p = _prefix(table)
    items = list(hashes.items())
    for i in range(0, len(items), _CHUNK):
        session.execute(text("""
            INSERT INTO record_hashes (tenant_id, system_id, scope_key, module, record_key, row_hash, version_id)
            SELECT :t, :s, :sc, :m, CAST(:p AS text) || k, h, CAST(:v AS uuid)
              FROM unnest(CAST(:ks AS text[]), CAST(:hs AS text[])) AS x(k, h)
            ON CONFLICT (tenant_id, system_id, scope_key, module, record_key)
            DO UPDATE SET row_hash = EXCLUDED.row_hash, version_id = EXCLUDED.version_id"""),
            {"t": tenant_id, "s": system_id, "sc": scope, "m": module, "p": p, "v": version_id,
             "ks": [k for k, _ in items[i:i + _CHUNK]], "hs": [h for _, h in items[i:i + _CHUNK]]})
    session.execute(text("DELETE FROM record_hashes WHERE tenant_id = :t AND system_id = :s AND scope_key = :sc "
                         "AND module = :m AND starts_with(record_key, :p) AND version_id <> CAST(:v AS uuid)"),
                    {"t": tenant_id, "s": system_id, "sc": scope, "m": module, "p": p, "v": version_id})


def track_table(session, tenant_id: str, version_id: str, module: str, table: str, df: pd.DataFrame,
                key_cols: list[str], entry: dict, compare: bool, system_id: str = "",
                scope: str = "") -> tuple[TableChange, pd.DataFrame | None]:
    """The table's change log entry and, when the comparison ran, the changed keys (``diff_keys``; None otherwise).
    With ``compare`` (a delta whose baseline left hashes) the hash comparison runs too.
    Hashes are stored for every table under the limit, so the next delta can compare."""
    info = entry.get("delta") if isinstance(entry.get("delta"), dict) else None
    # an SF last-modified read is a change-date read; an SF hash delta is a full read compared by hash
    how = (info or {}).get("mode")
    mode = "full" if info is None or how == "hash" else \
        "change_date" if how in ("change_date", "last_modified") else "change_documents"
    change = TableChange(table, mode, rows_read=int(info.get("reread", len(df))) if info else len(df), rows_total=len(df),
                         duration_s=entry.get("seconds"))
    if len(df) > HASH_ROW_LIMIT:
        return change, None
    current = row_hashes(df, key_cols)
    keys = None
    if compare:
        previous = previous_hashes(session, tenant_id, module, table, system_id, scope)
        change.inserted, change.updated, change.deleted, change.unchanged = diff(previous, current)
        keys = diff_keys(previous, current) if key_cols else None  # positional keys ("row:N") name no record
        change.method = "hash"
    store_hashes(session, tenant_id, version_id, module, table, current, system_id, scope)
    return change, keys


def record_changes(session, tenant_id: str, version_id: str, changes: list[TableChange]) -> None:
    for c in changes:
        session.execute(text("""
            INSERT INTO extraction_changes (tenant_id, version_id, table_name, mode, rows_read, rows_total, inserted,
                                            updated, deleted, unchanged, duration_s, method)
            VALUES (:t, CAST(:v AS uuid), :tbl, :mode, :read, :total, :ins, :upd, :del, :same, :dur, :method)
            ON CONFLICT (version_id, table_name) DO UPDATE SET mode = EXCLUDED.mode, rows_read = EXCLUDED.rows_read,
                rows_total = EXCLUDED.rows_total, inserted = EXCLUDED.inserted, updated = EXCLUDED.updated,
                deleted = EXCLUDED.deleted, unchanged = EXCLUDED.unchanged, duration_s = EXCLUDED.duration_s,
                method = EXCLUDED.method"""),
            {"t": tenant_id, "v": version_id, "tbl": c.table, "mode": c.mode, "read": c.rows_read, "total": c.rows_total,
             "ins": c.inserted, "upd": c.updated, "del": c.deleted, "same": c.unchanged, "dur": c.duration_s,
             "method": c.method})


# ── columnar delta for tables above HASH_ROW_LIMIT (docs/phase2/W5-scale-aletheia-spec.md section 7.1) ────────────

_US = "chr(31)"


def _q(ident: str) -> str:
    return '"' + ident.replace('"', '""') + '"'


def _digest_sql(cols: list[str], have: set[str]) -> str:
    """md5 over the non-key columns joined with U+001F; a column the side lacks reads as blank."""
    parts = [f"coalesce(CAST({_q(c)} AS VARCHAR), '')" if c in have else "''" for c in cols]
    return f"md5(concat_ws({_US}, {', '.join(parts)}))" if parts else "md5('')"


def _side_sql(view: str, keys: list[str], cols: list[str], have: set[str]) -> str:
    """One row per record key (a duplicate key keeps the greatest digest), with the bare key fields."""
    rk = " || '|' || ".join(f"'{k.rpartition('.')[2]}=' || trim(coalesce(CAST({_q(k)} AS VARCHAR), ''))" for k in keys)
    kcols = ", ".join(f"any_value(trim(coalesce(CAST({_q(k)} AS VARCHAR), ''))) AS k{i}" for i, k in enumerate(keys))
    return (f"SELECT rk, {kcols}, max(h) AS h FROM (SELECT {rk} AS rk, "
            + ", ".join(f"{_q(k)}" for k in keys) + f", {_digest_sql(cols, have)} AS h FROM {_q(view)}) GROUP BY rk")


def diff_columnar(session, tenant_id: str, version_id: str, baseline_version_id: str, table: str,
                  key_fields: list[str], *, new_object_key: str) -> dict:
    """The change set of a table too large for the Postgres hash comparison, computed in DuckDB between the baseline's
    sealed table and the object just stored for this version (not in the manifest yet: the seal comes after, and it
    cannot add objects later). Returns ``{inserted, updated, deleted, object, reason}``; ``object`` is the delta set
    (exactly the Wave 1 schema, uploaded, described) for the caller to append to what it seals. ``inserted`` is None and
    ``object`` None, with a ``reason``, when the table was not compared. The digest is an md5 of the non-key columns,
    not the 16-hex row hash of ``record_hashes``; ``extraction_changes.method`` says which was used."""
    import pyarrow as pa
    import pyarrow.dataset as ds
    import pyarrow.parquet as pq

    from api.config import settings
    from api.services import columnar, snapshot_store, suppression
    from api.services.storage import upload_file

    none = {"inserted": None, "updated": None, "deleted": None, "object": None}
    if not settings.delta_columnar:
        return {**none, "reason": "columnar comparison is turned off"}
    if not key_fields:
        return {**none, "reason": "the table has no key"}
    keys = [k if "." in k else f"{table}.{k}" for k in key_fields]
    fs = columnar.filesystem()
    bucket_key = f"{settings.minio_bucket_uploads}/{new_object_key}"
    new = ds.dataset(bucket_key, format="parquet", filesystem=fs)
    rows = new.count_rows()
    if rows > settings.delta_columnar_max_rows:
        return {**none, "reason": f"{rows:,} rows is above the columnar ceiling"}
    out_key = f"{snapshot_store.delta_prefix(tenant_id, version_id)}{_parquet_name(table)}"
    with columnar.connect(slot=True) as con:
        try:
            columnar.table_view(con, session, tenant_id, baseline_version_id, table, view="d_base")
        except LookupError:
            return {**none, "reason": "the baseline has no sealed copy of the table"}
        con.register("d_new", new)
        have_n = {d[0] for d in con.execute('SELECT * FROM "d_new" LIMIT 0').description}
        have_b = {d[0] for d in con.execute('SELECT * FROM "d_base" LIMIT 0').description}
        if not set(keys) <= have_n & have_b:
            return {**none, "reason": "a key column is missing from one of the two versions"}
        cols = sorted((have_n & have_b) - set(keys))  # a column on one side only is a schema change, not a record change
        sql = ("SELECT coalesce(n.rk, b.rk) AS record_key, "
               + ", ".join(f"coalesce(n.k{i}, b.k{i}) AS k{i}" for i in range(len(keys)))
               + ", CASE WHEN b.rk IS NULL THEN 'I' WHEN n.rk IS NULL THEN 'D' ELSE 'U' END AS op, "
                 "coalesce(b.h, '') AS hash_before, coalesce(n.h, '') AS hash_after "
               f"FROM ({_side_sql('d_new', keys, cols, have_n)}) n FULL OUTER JOIN "
               f"({_side_sql('d_base', keys, cols, have_b)}) b ON n.rk = b.rk "
               "WHERE b.rk IS NULL OR n.rk IS NULL OR b.h <> n.h ORDER BY record_key")
        names = [k.rpartition(".")[2] for k in keys] + ["record_key", "op", "hash_before", "hash_after"]
        order = [f"k{i}" for i in range(len(keys))] + ["record_key", "op", "hash_before", "hash_after"]
        schema = pa.schema([(n, pa.large_string()) for n in names])
        buf = pa.BufferOutputStream()
        counts = {"I": 0, "U": 0, "D": 0}
        with pq.ParquetWriter(buf, schema) as w:
            for batch in columnar.stream(con, sql):
                t = pa.Table.from_batches([batch]).select(order)
                for op in t["op"].to_pylist():
                    counts[op] += 1
                w.write_table(pa.Table.from_arrays([c.cast(pa.large_string()) for c in t.columns], schema=schema))
    # ponytail: the delta set (changed rows only) is built in memory; stream to a temp file if one outgrows the worker
    data, dropped, _ = suppression.filter_parquet(out_key, buf.getvalue().to_pybytes())
    suppression.record_dropped(tenant_id, dropped)
    upload_file(settings.minio_bucket_uploads, out_key, data, suppress=False)
    return {"inserted": counts["I"], "updated": counts["U"], "deleted": counts["D"], "rows": rows,
            "object": snapshot_store.describe(table, "delta", out_key, data), "reason": None}


def _parquet_name(table: str) -> str:
    from workers.dataset import parquet_name

    return parquet_name(table)
