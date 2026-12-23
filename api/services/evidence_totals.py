"""Exact totals over the export snapshot for an evidence pack (docs/phase2/W4-programme-spec.md sections 8.3, 8.7).
Pure over DuckDB views and the dictionary: no session, no storage.

Hash totals: SHA-256 of the ascending concatenation of the per-record SHA-256 hex digests. Independent of row order.
Value totals: DuckDB ``DECIMAL(38, decimals)`` sums, exact. Personal amounts in a group of fewer than
``PII_MIN_GROUP`` records are withheld.
"""
from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from api.utils.pii_fields import is_pii_field

CLIENT = "(client)"
SEP = "\x1f"
PII_MIN_GROUP = 5
_ORG = Path(__file__).resolve().parents[2] / "sap" / "dictionaries" / "migration" / "org_units.yaml"
_UNIT_TYPE = {"CURR": "CUKY", "QUAN": "UNIT"}


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _val(col: str) -> str:
    return f"coalesce(trim(CAST({_q(col)} AS VARCHAR)), '')"


def _grp(group: str | None) -> str:
    return f"CASE WHEN trim(coalesce(CAST({_q(group)} AS VARCHAR), '')) = '' THEN '{CLIENT}' " \
           f"ELSE trim(CAST({_q(group)} AS VARCHAR)) END" if group else f"'{CLIENT}'"


@lru_cache(maxsize=1)
def _org_units() -> dict[str, dict]:
    return yaml.safe_load(_ORG.read_text()) or {}


def org_unit_column(table: str) -> tuple[str | None, str | None]:
    """The field that names a record's organisational unit and its kind; ``(None, None)`` for a client-level table."""
    e = _org_units().get(table.upper())
    return (e["field"], e["kind"]) if e else (None, None)


def row_hash_total(con: Any, view: str, fields: list[str], group: str | None) -> dict[str, tuple[int, str]]:
    """Org unit -> (records, hash) over every loaded field, in the order given; trimmed, null as empty."""
    joined = f"concat_ws('{SEP}', {', '.join(_val(f) for f in fields)})" if fields else "''"
    rows = con.execute(
        f"SELECT g, count(*), sha256(string_agg(h, '' ORDER BY h)) FROM "
        f"(SELECT {_grp(group)} AS g, sha256({joined}) AS h FROM {_q(view)}) GROUP BY g ORDER BY g").fetchall()
    return {g: (int(n), d) for g, n, d in rows}


def _key_fields(table: str, dictionary: Any) -> list[str]:
    t = dictionary.table(table) if dictionary is not None else None
    return list(t.keys) if t else []


def _norm_keys(rows: list[tuple], kfields: list[str], table: str, dictionary: Any, skip: int):
    from api.services.migration.post_load import normalise_key

    fds = [dictionary.field(table, k) for k in kfields]
    for r in rows:
        yield r[:skip], SEP.join(normalise_key(v or "", fd) for v, fd in zip(r[skip:], fds))


def key_totals(con: Any, view: str, table: str, dictionary: Any, group: str | None,
               keys: "pa.Table | None" = None) -> dict[str, tuple[int, str]]:  # noqa: F821
    """Org unit -> (records, hash) over the normalised keys (``post_load.normalise_key``, so ALPHA padding and case do
    not matter). With ``keys`` (a table of the key columns), only records whose key is in it are counted: the target
    extract restricted to what the load carried."""
    kf = _key_fields(table, dictionary)
    if not kf:
        return {}
    cols = ", ".join(f"CAST({_q(k)} AS VARCHAR)" for k in kf)
    rows = con.execute(f"SELECT {_grp(group)}, {cols} FROM {_q(view)}").fetchall()
    wanted = None
    if keys is not None:
        kr = [tuple(None if v is None else str(v) for v in r) for r in zip(*(keys.column(k).to_pylist() for k in kf))]
        wanted = {k for _, k in _norm_keys(kr, kf, table, dictionary, 0)}
    per: dict[str, list[str]] = {}
    for (g,), k in _norm_keys(rows, kf, table, dictionary, 1):
        if wanted is None or k in wanted:
            per.setdefault(g, []).append(hashlib.sha256(k.encode()).hexdigest())
    return {g: (len(h), hashlib.sha256("".join(sorted(h)).encode()).hexdigest()) for g, h in sorted(per.items())}


def key_hash_total(con: Any, view: str, table: str, dictionary: Any, group: str | None,
                   keys: "pa.Table | None" = None) -> dict[str, str]:  # noqa: F821
    """Org unit -> key hash total; see ``key_totals``."""
    return {g: h for g, (_, h) in key_totals(con, view, table, dictionary, group, keys).items()}


def value_totals(con: Any, view: str, table: str, dictionary: Any, group: str | None) -> dict[str, list[dict]]:
    """Org unit -> a total per CURR / QUAN field present in the view. With exactly one CUKY (for CURR) or UNIT (for
    QUAN) field in the table the total is given per unit and ``unit_field`` names it; with none or several it is one
    ungrouped total with ``unit_field`` null, because a mixed sum has no currency."""
    t = dictionary.table(table) if dictionary is not None else None
    if t is None:
        return {}
    have = {r[0] for r in con.execute(f"DESCRIBE {_q(view)}").fetchall()}
    out: dict[str, list[dict]] = {}
    for f in t.fields.values():
        if f.type not in _UNIT_TYPE or f.name not in have:
            continue
        units = [u.name for u in t.fields.values() if u.type == _UNIT_TYPE[f.type] and u.name in have]
        ufield = units[0] if len(units) == 1 else None
        dec = int(f.decimals or 0)
        raw = f"trim(CAST({_q(f.name)} AS VARCHAR))"
        num = f"TRY_CAST(CASE WHEN {raw} LIKE '%-' THEN '-' || left({raw}, -1) ELSE {raw} END AS DECIMAL(38, {dec}))"
        unit = f"trim(coalesce(CAST({_q(ufield)} AS VARCHAR), ''))" if ufield else "''"
        pii = is_pii_field(f"{table}.{f.name}")
        rows = con.execute(
            f"SELECT {_grp(group)} AS g, {unit} AS u, count(*) AS n, "
            f"count(*) FILTER (WHERE coalesce({raw}, '') <> '') AS nb, "
            f"count(*) FILTER (WHERE coalesce({raw}, '') <> '' AND {num} IS NULL) AS bad, "
            f"CAST(sum({num}) AS VARCHAR) AS s FROM {_q(view)} GROUP BY g, u ORDER BY g, u").fetchall()
        for g, u, n, nb, bad, s in rows:
            e = {"field": f.name, "type": f.type, "unit_field": ufield, "unit": u if ufield else None,
                 "sum": _fmt(s, dec), "non_blank": int(nb), "unparsed": int(bad)}
            if pii and n < PII_MIN_GROUP:
                e["sum"], e["withheld"] = None, True
            out.setdefault(g, []).append(e)
    return out


def _fmt(s: str | None, dec: int) -> str:
    """The DuckDB decimal text with exactly ``dec`` decimals ('0.00' for an empty sum)."""
    if s is None:
        return f"{0:.{dec}f}" if dec else "0"
    return s
