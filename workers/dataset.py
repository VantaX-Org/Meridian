"""Load an analysis version's dataset from MinIO into per-table frames.

  "<prefix>/"         → live-extraction bundle, one <TABLE>.parquet per SAP table
  "<path>.parquet"    → flat upload with TABLE.FIELD columns (split by DDIC key)

Shared by the check pipeline and the migration analyser so both read exactly
the same data the same way.
"""

from __future__ import annotations

import io
import logging
import os
from typing import Callable, Iterator, Optional
from urllib.parse import quote, unquote

import pandas as pd

from checks.frames import ParquetTable, TableFrames, tables_of
from sap.ddic import Dictionary

logger = logging.getLogger("meridian.workers.dataset")


def _client():
    from minio import Minio

    return Minio(
        endpoint=os.getenv("MINIO_ENDPOINT", "minio:9000"),
        access_key=os.getenv("MINIO_ACCESS_KEY", "meridian"),
        secret_key=os.getenv("MINIO_SECRET_KEY") or os.getenv("MINIO_PASSWORD") or "",
        secure=False,
    )


def _read(client, bucket: str, name: str) -> bytes:
    resp = client.get_object(bucket, name)
    try:
        data = resp.read()
    finally:
        resp.close()
        resp.release_conn()
    from api.services import suppression  # rows erased on request stay out of every analysis (D-27)
    return suppression.filter_parquet(name, data)[0]


def parquet_name(table: str) -> str:
    """Bundle object name for a table; /SCWM/AQUA → %2FSCWM%2FAQUA.parquet (one object, no sub-folders)."""
    return quote(table, safe="") + ".parquet"


CHUNK_ROWS = 250_000


def bundle_object(path: str, table: str) -> str:
    """Object name of one table inside an extraction bundle prefix."""
    return path + parquet_name(table)


def iter_parquet_chunks(path: str, keep: Optional[Callable[[str], bool]] = None,
                        chunk_rows: int = CHUNK_ROWS) -> Iterator[pd.DataFrame]:
    """Row batches of one parquet object in file order, projected to the columns ``keep``
    accepts. Only one decoded batch is in pandas at a time.

    ponytail: the compressed object is read into memory once; switch to a ranged
    MinIO file object if single parquet objects outgrow worker RAM."""
    import pyarrow.parquet as pq

    bucket = os.getenv("MINIO_BUCKET_UPLOADS", "meridian-uploads")
    pf = pq.ParquetFile(io.BytesIO(_read(_client(), bucket, path)))
    cols = [c for c in pf.schema_arrow.names if keep is None or keep(c)]
    if not cols:
        return
    for batch in pf.iter_batches(batch_size=chunk_rows, columns=cols):
        yield batch.to_pandas()


def load_dataset(path: str, dictionary: Dictionary, modules: Optional[list[str]] = None,
                 extra: Optional[set[str]] = None, conversions: Optional[dict[str, dict[str, str]]] = None,
                 lazy: bool = False, *, tables: Optional[set[str]] = None,
                 ) -> tuple[TableFrames, Optional[pd.DataFrame], int, int]:
    """(frames, flat_df_or_None, row_count, column_count) for a dataset path.

    ``lazy``: hold each bundle table as its compressed parquet bytes and decode only
    the columns a rule reads (checks/frames.ParquetTable). A full material bundle
    decoded at once is larger than the worker's memory.

    ``tables``, when given, restricts loading to those table names: bundle files by
    name, flat columns by their ``TABLE.`` prefix — loading everything eagerly has
    OOM'd workers that only need a handful (e.g. proven-cost metrics).
    """
    from sap.sf_tables import raw_aliases, raw_set
    client = _client()
    bucket = os.getenv("MINIO_BUCKET_UPLOADS", "meridian-uploads")
    if path.endswith("/"):
        loaded: dict[str, pd.DataFrame | ParquetTable] = {}
        for obj in client.list_objects(bucket, prefix=path):
            name = obj.object_name.rsplit("/", 1)[-1]
            if name.endswith(".parquet"):
                table_name = unquote(name[: -len(".parquet")])
                if tables is not None and table_name not in tables and raw_set(table_name) not in tables:
                    continue
                data = _read(client, bucket, obj.object_name)
                loaded[table_name] = ParquetTable(data) if lazy else pd.read_parquet(io.BytesIO(data))
        # a set the history-mode raw read landed as SFRAW_<set> is also its generated table <set>, so the generic
        # rules (sap/sf_tables.py) evaluate on it
        loaded.update(raw_aliases(loaded, dictionary))
        if tables is not None:
            loaded = {k: v for k, v in loaded.items() if k in tables}
        if not loaded:
            raise ValueError(f"No table parquet files under {path}")
        return (TableFrames(loaded, dictionary), None, sum(len(t) for t in loaded.values()),
                sum(len(t.columns) for t in loaded.values()))

    buf = io.BytesIO(_read(client, bucket, path))
    needed: set[str] = set()
    if modules:
        # Column pruning: every column any rule reads plus each referenced
        # table's DDIC key (needed to split the flat frame at its grain).
        try:
            from checks.runner import get_required_columns
            from checks.config_rules import fields_for as config_fields
            from checks.country_rules import fields_for as country_fields
            from checks.value_placement import fields_for
            from checks.field_fitness import fields_for as fitness_fields
            from checks.config_rules import live_tables
            for mod in modules:
                needed |= get_required_columns(mod)
                needed |= {f"{t}.{f}" for t, fs in live_tables(mod, dictionary).items() for f in fs}
            needed |= set(extra or ())
            needed |= {f"{t}.{f}" for t in tables_of(needed)
                       for f in fields_for(t, dictionary) | country_fields(t, dictionary) | config_fields(t, dictionary)
                       | fitness_fields(t, dictionary)}
            needed |= {f"{t}.{k}" for t in tables_of(needed) for k in dictionary.keys(t)}
        except FileNotFoundError:
            needed = set()
    import pyarrow.parquet as pq
    all_cols = set(pq.read_schema(buf).names)
    buf.seek(0)
    project = [c for c in all_cols if c in needed] if needed else None
    if tables is not None:
        project = [c for c in (project or all_cols) if c.split(".", 1)[0] in tables]
    df = pd.read_parquet(buf, columns=project or None)
    return TableFrames.from_flat(df, dictionary, conversions=conversions), df, len(df), len(df.columns)


def _one_to_one_closure(anchor: str, edges) -> set[str]:
    """The anchor plus every table reachable from it through 1:1 edges."""
    out, todo = {anchor}, [anchor]
    while todo:
        cur = todo.pop()
        for e in edges:
            if e.parent == cur and e.cardinality == "one" and e.child not in out:
                out.add(e.child)
                todo.append(e.child)
    return out


def load_module_frame(path: str, module: str, dictionary: Optional[Dictionary] = None,
                      anchor: Optional[str] = None) -> pd.DataFrame:
    """One flat frame for record-level consumers (cleaning, dedup, mining).

    Flat uploads are returned as uploaded. Extraction bundles return the
    module's anchor table (e.g. LFA1 for accounts_payable), or ``anchor`` when
    a consumer needs another grain (PERINFO for person-level matching), joined
    with its 1:1 attribute tables (address, e-mail, bank …) — one row per
    business object, never fanned out.
    """
    from checks.frames import _graph
    from sap.ddic import get_dictionary

    d = dictionary or get_dictionary("s4hana")
    edges, anchors = _graph()
    # a bundle reads only the anchor and its 1:1 tables: decoding every table of a large
    # module (e.g. 40M-row stock tables) blew the mining time limits and worker memory
    want = anchor or anchors.get(module)
    only = _one_to_one_closure(want, edges) if path.endswith("/") and want else None
    try:
        frames, flat, _, _ = load_dataset(path, d, [module], tables=only)
    except ValueError:  # none of those tables in the bundle: fall back to every table
        frames, flat, _, _ = load_dataset(path, d, [module])
    if flat is not None:
        return flat
    if only is not None and want not in frames.frames:  # anchor missing: best effort needs every table
        frames, _, _, _ = load_dataset(path, d, [module])
    anchor = anchor if anchor in frames.frames else anchors.get(module)
    if anchor not in frames.frames:
        anchor = max(frames.frames, key=lambda t: len(frames.frames[t]))  # best effort: largest table
    tables, todo = {anchor}, [anchor]
    while todo:
        cur = todo.pop()
        for e in edges:
            if e.parent == cur and e.cardinality == "one" and e.child in frames.frames and e.child not in tables:
                tables.add(e.child)
                todo.append(e.child)
    cols = [c for t in tables for c in frames.frames[t].columns]
    built = frames.frame_for(cols, grain=anchor)
    return built[0] if built else frames.frames[anchor]
