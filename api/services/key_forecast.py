"""Key and number collision forecast before systems, company codes or plants are merged
(docs/phase2/W2-semantic-spec.md section 8.7). Migration 212.

Layout of this file:
  1. pure helpers (``propose_rules`` and the number runs it works on),
  2. the columnar engine: DuckDB over the sealed snapshot views, no wide read, results written by COPY,
  3. the database layer: scenarios, runs, rules, overrides, mapping, validation, agreement.

Row-level results are Parquet under ``staging/<tenant>/_keymaps/<run>/`` and hold keys and codes only. Postgres holds
scenarios, summaries, mapping rules and the exceptions a person decided. A number range interval that cannot be found
is ``unresolved``, never assumed; NRIV object names are one overridable constant (``golden_keys.RANGE_OBJECTS``).
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import os
import re
import shutil
import tempfile
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import TYPE_CHECKING, Any, Callable, Iterator

from sqlalchemy import event, text

from api.services import golden_keys
from api.services.golden_keys import KEY_OBJECTS, KeyObject

if TYPE_CHECKING:
    from api.services.purge import Actor

logger = logging.getLogger("meridian.key_forecast")

CLASSES = ("free", "same_object", "different_object", "duplicate_of")
EVIDENCE = ("golden_cluster", "match_score", "pair_constraint", "identity_fields", "fuzzy_score", "none")
RANGE_STATES = ("fits_external", "in_internal_issued", "in_internal_ahead", "outside_all", "unchecked_by_config",
                "unresolved")
STRATEGIES = ("keep", "offset", "external_range", "renumber_internal")
OVERRIDE_ACTIONS = ("map_to_existing", "new_number", "keep", "exclude")
KINDS = ("system", "company_code", "plant")
MAX_PAGE = 500
KEEP_RUNS = 3
ROW_GROUP = 50_000
TARGET_ID_PARAMS = {"chunk": 5000}
_RANGE_CONFLICT = ("in_internal_issued", "in_internal_ahead", "outside_all")
_CLEAR_STATES = ("fits_external", "unchecked_by_config", "unresolved")


class KeyForecastError(Exception):
    """A refusal with an HTTP status the route turns into a response; ``data`` rides along (violations)."""

    def __init__(self, status: int, message: str, data: Any = None):
        super().__init__(message)
        self.status, self.message, self.data = status, message, data


# --------------------------------------------------------------------------------------------------------------------
# 1. pure helpers
# --------------------------------------------------------------------------------------------------------------------

Runs = list[tuple[int, int]]


def _runs_overlap(a: Runs, b: Runs, shift: int = 0) -> bool:
    """``a`` moved by ``shift`` meets ``b``. Both sorted and disjoint."""
    j = 0
    for lo, hi in a:
        lo, hi = lo + shift, hi + shift
        while j < len(b) and b[j][1] < lo:
            j += 1
        if j < len(b) and b[j][0] <= hi:
            return True
    return False


def free_gaps(occupied: Runs, lo: int, hi: int) -> Iterator[tuple[int, int]]:
    """Maximal stretches of [lo, hi] that hold no occupied number."""
    cur = lo
    for a, b in occupied:
        if b < cur:
            continue
        if a > hi:
            break
        if a > cur:
            yield cur, a - 1
        cur = max(cur, b + 1)
        if cur > hi:
            return
    if cur <= hi:
        yield cur, hi


def _group_ranges(ranges: dict, group: str) -> dict:
    by = ranges.get("by_group") or {}
    return by.get(group) or by.get("") or {"external": ranges.get("external", []), "internal": ranges.get("internal", [])}


def _lazy(v: Any) -> Any:
    return v() if callable(v) else v


def propose_rules(summary: dict, ranges: dict, key_length: int, headroom: float) -> list[dict]:
    """One proposed strategy per source group (spec section 8.7 step 8). Pure.

    ``summary``: ``{group: {"count", "different_object", "range_conflicts", "all_clear", "numeric",
    "source_runs": [(lo, hi)], "unresolved"}}``. ``ranges``: ``{"by_group": {group: {"external": [{"range", "from",
    "to"}], "internal": [{"range", "from", "to", "issued_to", "left", "rate"}]}}, "target_runs": [(lo, hi)] or a
    callable}``. Returns ``[{"group_value", "strategy", "params", "basis", "range_exhausted"}]``; ``strategy`` is None
    when the target has no room (the range must be extended in SAP first)."""
    out: list[dict] = []
    for group, g in sorted(summary.items()):
        count = int(g.get("count", 0))
        base = {"count": count, "different_object": int(g.get("different_object", 0)),
                "range_conflicts": int(g.get("range_conflicts", 0)), "unresolved": int(g.get("unresolved", 0))}
        if g.get("different_object", 0) == 0 and g.get("all_clear", False):
            out.append({"group_value": group, "strategy": "keep", "params": {}, "basis": base,
                        "range_exhausted": False})
            continue
        gr = _group_ranges(ranges, group)
        runs: Runs = g.get("source_runs") or []
        proposal: dict | None = None
        if g.get("numeric") and runs:
            kmin, kmax = runs[0][0], runs[-1][1]
            span = kmax - kmin + 1
            target_runs: Runs = _lazy(ranges.get("target_runs")) or []
            ahead = [(max(i["from"], i.get("issued_to", i["from"] - 1) + 1), i["to"]) for i in gr.get("internal", [])]
            ahead.sort()
            best: tuple[int, dict] | None = None
            for iv in gr.get("external", []):
                for lo, hi in free_gaps(target_runs, iv["from"], iv["to"]):
                    start = max(lo, kmin)
                    if start + span - 1 > hi:
                        continue
                    off = start - kmin
                    if kmax + off >= 10 ** key_length:
                        continue
                    if best is None or off < best[0]:
                        best = (off, {"range": iv["range"], "offset": off, "band": [start, start + span - 1]})
            if best is not None:
                proposal = {"strategy": "external_range", "params": {"range": best[1]["range"], "offset": best[0]},
                            "basis": {**base, "band": best[1]["band"]}}
            else:
                for k in range(1, key_length + 1):
                    off = 10 ** k
                    if kmax + off >= 10 ** key_length:
                        break
                    if not _runs_overlap(runs, target_runs, off) and not _runs_overlap(runs, ahead, off):
                        proposal = {"strategy": "offset", "params": {"offset": off}, "basis": base}
                        break
        if proposal is None:
            need = count * (1 + headroom)
            fits = [i for i in gr.get("internal", []) if i.get("left", 0) >= need]
            if fits:
                iv = max(fits, key=lambda i: i["left"])
                left_after = iv["left"] - count
                rate = iv.get("rate")
                proposal = {"strategy": "renumber_internal", "params": {"range": iv["range"]},
                            "basis": {**base, "left_after": left_after,
                                      "months_left_after": round(left_after / rate, 1) if rate else None}}
        if proposal is None:
            out.append({"group_value": group, "strategy": None, "params": {}, "basis": base, "range_exhausted": True})
        else:
            out.append({"group_value": group, "range_exhausted": False, **proposal})
    return out


# --------------------------------------------------------------------------------------------------------------------
# 2. the columnar engine
# --------------------------------------------------------------------------------------------------------------------

def _q(ident: str) -> str:
    return '"' + ident.replace('"', '""') + '"'


def _nk(col: str, width: int) -> str:
    """The key in SAP's internal form: trimmed, digits zero-padded to the field width."""
    c = f"trim(CAST({col} AS VARCHAR))"
    return f"CASE WHEN regexp_matches({c}, '^[0-9]+$') AND length({c}) < {int(width)} THEN lpad({c}, {int(width)}, '0') ELSE {c} END"


def _norm(col: str) -> str:
    return f"NULLIF(regexp_replace(upper(trim(CAST({col} AS VARCHAR))), '\\s+', ' ', 'g'), '')"


@dataclass
class Side:
    """One snapshot as DuckDB views: ``views[table]`` is a registered view name, ``columns[table]`` its columns."""
    system_id: str
    version_id: str | None = None
    views: dict[str, str] = field(default_factory=dict)
    columns: dict[str, set[str]] = field(default_factory=dict)
    org: list[str] | None = None
    as_of: date | None = None
    manifest_sha256: str | None = None

    def has(self, table: str, *fields_: str) -> bool:
        cols = self.columns.get(table)
        return cols is not None and all(f"{table}.{f}" in cols for f in fields_)


@dataclass
class TargetConfig:
    """What the target's own configuration says about numbers: intervals and the group to range map."""
    intervals: list[dict] = field(default_factory=list)   # {"nr","extern","from","to","nrlevel","subobject"}
    groups: dict[str, dict] = field(default_factory=dict)  # group -> {"internal","external","envop"}
    group_table_read: bool = False
    nriv_read: bool = False


def describe(con, view: str) -> set[str]:
    return {r[0] for r in con.execute(f"DESCRIBE {view}").fetchall()}


def _hugeint_table(rows: list[dict], cols: dict[str, str]):
    """An Arrow table whose number columns are decimal(38,0), so DuckDB can cast them to HUGEINT."""
    import pyarrow as pa
    from decimal import Decimal

    arrays, names = [], []
    for name, kind in cols.items():
        vals = [r.get(name) for r in rows]
        if kind == "num":
            arrays.append(pa.array([None if v is None else Decimal(int(v)) for v in vals], type=pa.decimal128(38, 0)))
        elif kind == "bool":
            arrays.append(pa.array([bool(v) for v in vals], type=pa.bool_()))
        else:
            arrays.append(pa.array([None if v is None else str(v) for v in vals], type=pa.string()))
        names.append(name)
    return pa.table(arrays, names=names)


def range_config(ko: KeyObject, rows: dict[str, list[dict]], range_object: str) -> TargetConfig:
    """Intervals and groups of one key object from configuration rows (``config_snapshots`` ``config_data``)."""
    cfg = TargetConfig()
    nriv = [r for r in rows.get("NRIV", []) if str(r.get("OBJECT", "")).strip() == range_object]
    cfg.nriv_read = "NRIV" in rows
    for r in nriv:
        def num(v):
            s = str(v or "").strip()
            return int(s) if s.isdigit() else None

        cfg.intervals.append({
            "nr": str(r.get("NRRANGENR", "")).strip(), "subobject": str(r.get("SUBOBJECT", "")).strip(),
            "extern": str(r.get("EXTERNIND", "")).strip().upper() == "X",
            "from": num(r.get("FROMNUMBER")), "to": num(r.get("TONUMBER")),
            "from_text": str(r.get("FROMNUMBER", "")).strip(), "to_text": str(r.get("TONUMBER", "")).strip(),
            "nrlevel": num(r.get("NRLEVEL"))})
    grows = rows.get(ko.range_table)
    cfg.group_table_read = grows is not None
    for r in grows or []:
        g = str(r.get(ko.range_group, "")).strip()
        internal = str(r.get(ko.range_internal, "") or "").strip()
        external = str(r.get(ko.range_external, "") or "").strip() if ko.range_external else internal
        cfg.groups[g] = {"internal": internal or None, "external": external or None,
                         "envop": str(r.get("ENVOP", "") or "").strip() if ko.object == "material" else ""}
    return cfg


def _runs_sql(con, view: str, key: str, group_filter: list[str] | None = None, by_group: bool = False):
    """Islands of consecutive numeric keys, streamed out of DuckDB."""
    if by_group:
        sql = (f"SELECT g, min(kn), max(kn) FROM (SELECT g, kn, kn - row_number() OVER (PARTITION BY g ORDER BY kn) AS grp "
               f"FROM {view} WHERE kn IS NOT NULL AND (? IS NULL OR list_contains(?, g))) GROUP BY g, grp ORDER BY g, 2")
        return con.execute(sql, [group_filter, group_filter]).fetchall()
    sql = (f"SELECT min(kn), max(kn) FROM (SELECT kn, kn - row_number() OVER (ORDER BY kn) AS grp FROM {view} "
           f"WHERE kn IS NOT NULL) GROUP BY grp ORDER BY 1")
    return con.execute(sql).fetchall()


@dataclass
class Collected:
    """Phase A of one object and source system: the classified table plus what proposals and ranges need."""
    tag: str
    system_id: str
    table: str                      # DuckDB temp table of classified rows
    summary: dict[str, dict]        # per source group
    proposals: list[dict]
    ranges: dict                    # target intervals with capacity and rate (JSON-able)
    counts: dict
    coverage: dict
    key_length: int
    sk: str                         # source keys view (k, g, kn) kept for the segment step


def _install_udf(con) -> None:
    from api.services.standardisers import material_description

    try:
        import duckdb

        con.create_function("md_norm", lambda v: None if v is None else (
            re.sub(r"\s+", " ", material_description(v).strip()) or None), [duckdb.typing.VARCHAR],
            duckdb.typing.VARCHAR, null_handling="special")
    except Exception:  # already registered on this connection
        pass


def classify_source(con, ko: KeyObject, tgt: Side, src: Side, *, tag: str, width: int, cfg: TargetConfig,
                    evidence_fn: Callable[[Any, str, str], tuple[list[tuple], list[tuple]]] | None = None,
                    group_map: dict[str, str] | None = None, as_of: date | None = None, older: Side | None = None,
                    headroom: float = 0.2, same_system: bool = False,
                    fuzzy_fn: Callable[[Any, str, "Side", "Side"], list[tuple] | None] | None = None,
                    fuzzy_cap: int = 0) -> Collected:
    """Classify every source key against the target (spec steps 1 to 8) for one source system.

    ``evidence_fn(con, clash_view, src_id) -> (evidence_rows, duplicate_rows)``: ``(key, class, evidence)`` for clashing
    keys and ``(source_key, target_key, evidence)`` for same objects under another number; supplied by the database
    layer (golden clusters, match scores, pair constraints). Without it only identity fields decide.

    ``fuzzy_fn(con, candidate_view, src, tgt) -> [(key, class, evidence, score, needs_decision)] | None`` scores the
    clashing keys that none of those decided (W6 spec 5). None means the domain cannot be scored. At most ``fuzzy_cap``
    candidates, in key order, are scored; the rest keep their Wave 2 class and are counted in ``fuzzy_not_scored``."""
    coverage: dict[str, Any] = {"tables_missing": [], "identity_fields_missing": [], "ranges_unresolved": []}
    key_col = f"{ko.table}.{ko.key}"
    gcol = f"{ko.table}.{ko.group}"
    ident = [c for c in ko.identity if c.split(".")[0] == ko.table]
    ident_ok = [c for c in ident if src.has(ko.table, c.split(".")[1]) and tgt.has(ko.table, c.split(".")[1])]
    coverage["identity_fields_missing"] = [c for c in ko.identity if c not in ident_ok and
                                           not (c == "MAKT.MAKTX" and src.has("MAKT", "MATNR", "SPRAS", "MAKTX")
                                                and tgt.has("MAKT", "MATNR", "SPRAS", "MAKTX"))]
    sv, tv = src.views[ko.table], tgt.views[ko.table]
    has_g_s, has_g_t = src.has(ko.table, ko.group), tgt.has(ko.table, ko.group)

    def keys_view(name: str, side: Side, view: str, has_g: bool, org: list[str] | None) -> None:
        kexpr = _nk(_q(key_col), width)
        gexpr = f"COALESCE(trim({_q(gcol)}), '')" if has_g else "''"
        crexpr = f"trim(CAST({_q(key_col.split('.')[0] + '.' + ko.created)} AS VARCHAR))" if side.has(ko.table, ko.created) else "NULL"
        sel = [f"{kexpr} AS k", f"{gexpr} AS g"]
        for i, c in enumerate(ident_ok):
            sel.append(f"{_norm(_q(c))} AS c{i}")
        sel.append(f"{crexpr} AS cr")
        where, params = "", []
        seg = next(iter(ko.segments), None) if org else None
        if org and seg and side.has(seg, ko.org_field[seg], ko.segments[seg][0]):
            segkey = _nk(_q(seg + "." + ko.segments[seg][0]), width)
            orgcol = _q(seg + "." + ko.org_field[seg])
            where = (f"WHERE {kexpr} IN (SELECT {segkey} FROM {side.views[seg]} "
                     f"WHERE list_contains(?, trim(CAST({orgcol} AS VARCHAR))))")
            params = [list(org)]
        con.execute(f"CREATE OR REPLACE TEMP TABLE {name} AS SELECT * FROM (SELECT {', '.join(sel)} FROM {view} {where}) "
                    "WHERE k <> '' QUALIFY row_number() OVER (PARTITION BY k ORDER BY k) = 1", params)

    s, t = f"s_{tag}", f"t_{tag}"
    keys_view(s, src, sv, has_g_s, src.org if not same_system else src.org)
    keys_view(t, tgt, tv, has_g_t, None)
    n_src = con.execute(f"SELECT count(*) FROM {s}").fetchone()[0]

    # step 2 and 3: same key, same object or not
    cmp_terms = " + ".join(f"CASE WHEN a.c{i} IS NOT NULL AND b.c{i} IS NOT NULL THEN 1 ELSE 0 END"
                           for i in range(len(ident_ok))) or "0"
    eq_terms = " + ".join(f"CASE WHEN a.c{i} IS NOT NULL AND b.c{i} IS NOT NULL AND a.c{i} = b.c{i} THEN 1 ELSE 0 END"
                          for i in range(len(ident_ok))) or "0"
    meins_i = ident_ok.index("MARA.MEINS") if "MARA.MEINS" in ident_ok else None
    meins = (f"(a.c{meins_i} IS NOT NULL AND b.c{meins_i} IS NOT NULL AND a.c{meins_i} <> b.c{meins_i})"
             if meins_i is not None else "false")
    makt = ko.object == "material" and src.has("MAKT", "MATNR", "SPRAS", "MAKTX") and tgt.has("MAKT", "MATNR", "SPRAS", "MAKTX")
    mk_join, mk_cmp, mk_eq = "", "0", "0"
    if makt:
        _install_udf(con)

        def mk(name: str, side: Side) -> None:
            con.execute(f"CREATE OR REPLACE TEMP TABLE {name} AS SELECT {_nk(_q('MAKT.MATNR'), width)} AS k, "
                        f"trim({_q('MAKT.SPRAS')}) AS sp, md_norm(CAST({_q('MAKT.MAKTX')} AS VARCHAR)) AS tx "
                        f"FROM {side.views['MAKT']}")
        mk(f"ms_{tag}", src)
        mk(f"mt_{tag}", tgt)
        con.execute(f"CREATE OR REPLACE TEMP TABLE mk_{tag} AS SELECT a.k, count(*) AS cmp, "
                    f"sum(CASE WHEN a.tx = b.tx THEN 1 ELSE 0 END) AS eq FROM ms_{tag} a JOIN mt_{tag} b "
                    f"ON a.k = b.k AND a.sp = b.sp WHERE a.tx IS NOT NULL AND b.tx IS NOT NULL GROUP BY a.k")
        mk_join = f"LEFT JOIN mk_{tag} m ON m.k = a.k"
        mk_cmp, mk_eq = "CASE WHEN m.cmp > 0 THEN 1 ELSE 0 END", "CASE WHEN m.cmp > 0 AND m.eq = m.cmp THEN 1 ELSE 0 END"
    if same_system:
        con.execute(f"CREATE OR REPLACE TEMP TABLE j_{tag} AS SELECT a.k, a.g, NULL::VARCHAR AS tk, 0 AS cmp, 0 AS eq, "
                    f"false AS meins_diff, false AS clash FROM {s} a")
    else:
        con.execute(
            f"CREATE OR REPLACE TEMP TABLE j_{tag} AS SELECT a.k, a.g, b.k AS tk, "
            f"({cmp_terms}) + ({mk_cmp}) AS cmp, ({eq_terms}) + ({mk_eq}) AS eq, {meins} AS meins_diff, "
            f"b.k IS NOT NULL AS clash FROM {s} a LEFT JOIN {t} b ON a.k = b.k {mk_join}")

    ev_rows: list[tuple] = []
    dup_rows: list[tuple] = []
    if evidence_fn is not None and not same_system:
        con.execute(f"CREATE OR REPLACE TEMP VIEW clash_{tag} AS SELECT k FROM j_{tag} WHERE clash")
        ev_rows, dup_rows = evidence_fn(con, f"clash_{tag}", src.system_id)
    import pyarrow as pa

    con.register(f"ev_raw_{tag}", pa.table({"k": pa.array([r[0] for r in ev_rows], pa.string()),
                                            "cls": pa.array([r[1] for r in ev_rows], pa.string()),
                                            "evidence": pa.array([r[2] for r in ev_rows], pa.string())}))
    con.register(f"dup_raw_{tag}", pa.table({"a": pa.array([r[0] for r in dup_rows], pa.string()),
                                             "b": pa.array([r[1] for r in dup_rows], pa.string()),
                                             "evidence": pa.array([r[2] for r in dup_rows], pa.string())}))
    con.execute(f"CREATE OR REPLACE TEMP TABLE dup_{tag} AS SELECT d.a, min(d.b) AS b, min(d.evidence) AS evidence "
                f"FROM dup_raw_{tag} d JOIN {t} t ON t.k = d.b GROUP BY d.a")
    con.execute(f"CREATE OR REPLACE TEMP TABLE ev_{tag} AS SELECT k, min(cls) AS cls, min(evidence) AS evidence "
                f"FROM ev_raw_{tag} GROUP BY k")

    fz_rows: list[tuple] = []
    coverage["fuzzy_not_scored"] = coverage["fuzzy_unavailable"] = 0
    if fuzzy_fn is not None and not same_system and fuzzy_cap > 0:
        con.execute(f"CREATE OR REPLACE TEMP TABLE fzall_{tag} AS SELECT j.k FROM j_{tag} j LEFT JOIN ev_{tag} e ON e.k = j.k "
                    f"LEFT JOIN dup_{tag} d ON d.a = j.k WHERE j.clash AND e.k IS NULL AND d.a IS NULL "
                    f"AND NOT (j.cmp >= 2 AND j.eq = j.cmp)")
        n_cand = con.execute(f"SELECT count(*) FROM fzall_{tag}").fetchone()[0]
        con.execute(f"CREATE OR REPLACE TEMP TABLE fzc_{tag} AS SELECT k FROM fzall_{tag} ORDER BY k LIMIT {int(fuzzy_cap)}")
        got = fuzzy_fn(con, f"fzc_{tag}", src, tgt) if n_cand else []
        if got is None:
            coverage["fuzzy_unavailable"] = n_cand
        else:
            fz_rows = got
            coverage["fuzzy_not_scored"] = n_cand - len(fz_rows)
    con.register(f"fz_{tag}", pa.table({"k": pa.array([r[0] for r in fz_rows], pa.string()),
                                        "cls": pa.array([r[1] for r in fz_rows], pa.string()),
                                        "evidence": pa.array([r[2] for r in fz_rows], pa.string()),
                                        "score": pa.array([r[3] for r in fz_rows], pa.float64()),
                                        "review": pa.array([r[4] for r in fz_rows], pa.bool_())}))

    # numeric view of source and target keys
    con.execute(f"CREATE OR REPLACE TEMP TABLE sk_{tag} AS SELECT k, g, TRY_CAST(CASE WHEN regexp_matches(k, '^[0-9]{{1,36}}$') "
                f"THEN k END AS HUGEINT) AS kn FROM {s}")
    con.execute(f"CREATE OR REPLACE TEMP TABLE tk_{tag} AS SELECT k, g, cr, TRY_CAST(CASE WHEN regexp_matches(k, '^[0-9]{{1,36}}$') "
                f"THEN k END AS HUGEINT) AS kn FROM {t}")

    # step 5 and 6: ranges
    iv_rows = [{**i, "id": n} for n, i in enumerate(cfg.intervals)]
    for r in iv_rows:
        r["f"], r["t"], r["ft"], r["tt"] = r["from"], r["to"], r["from_text"], r["to_text"]
    con.register(f"iv_{tag}", _hugeint_table(iv_rows, {"id": "str", "nr": "str", "extern": "bool", "f": "num", "t": "num",
                                                        "ft": "str", "tt": "str", "nrlevel": "num"}))
    con.execute(f"CREATE OR REPLACE TEMP TABLE ivx_{tag} AS SELECT i.id, i.nr, i.extern, CAST(i.f AS HUGEINT) AS f, "
                f"CAST(i.t AS HUGEINT) AS t, i.ft, i.tt, CASE WHEN i.extern OR i.f IS NULL THEN NULL ELSE "
                f"GREATEST(COALESCE(CAST(i.nrlevel AS HUGEINT), 0), COALESCE(m.mx, 0)) END AS issued_to "
                f"FROM iv_{tag} i LEFT JOIN (SELECT i2.id, max(k.kn) AS mx FROM iv_{tag} i2 JOIN tk_{tag} k "
                f"ON k.kn BETWEEN CAST(i2.f AS HUGEINT) AND CAST(i2.t AS HUGEINT) GROUP BY i2.id) m ON m.id = i.id")
    gm = group_map or {}
    tg_groups = cfg.groups
    gr_rows = [{"g": g, "internal": v["internal"], "external": v["external"], "envop": v["envop"]}
               for g, v in tg_groups.items()]
    con.register(f"gr_{tag}", _hugeint_table(gr_rows, {"g": "str", "internal": "str", "external": "str", "envop": "str"}))
    con.register(f"gmap_{tag}", _hugeint_table([{"g": a, "tg": b} for a, b in gm.items()], {"g": "str", "tg": "str"}))
    # an interval of the group: by its internal or external range number
    con.execute(f"CREATE OR REPLACE TEMP TABLE giv_{tag} AS SELECT g.g, x.* FROM gr_{tag} g JOIN ivx_{tag} x "
                f"ON x.nr = g.internal OR x.nr = g.external")
    # rate per interval: records created in the 12 months before the snapshot, of the groups that use it
    asof = (as_of or tgt.as_of or date.today()).isoformat()
    con.execute(f"CREATE OR REPLACE TEMP TABLE rate_{tag} AS SELECT v.id, CASE WHEN sum(c.n) > 0 THEN sum(c.n) / 12.0 END AS rate "
                f"FROM (SELECT DISTINCT id, g FROM giv_{tag} WHERE NOT extern) v JOIN (SELECT g, count(*) FILTER "
                f"(WHERE TRY_STRPTIME(CAST(cr AS VARCHAR), '%Y%m%d') >= CAST(? AS DATE) - INTERVAL 365 DAY AND "
                f"TRY_STRPTIME(CAST(cr AS VARCHAR), '%Y%m%d') <= CAST(? AS DATE)) AS n FROM tk_{tag} GROUP BY g) c ON c.g = v.g GROUP BY v.id",
                [asof, asof])
    rate_basis: dict[str, str] = {}
    delta_rate: dict[str, float] = {}
    if older is not None and older.as_of and tgt.as_of and older.has(ko.table, ko.key) and cfg.intervals:
        ov_ = older.views[ko.table]
        months = max((tgt.as_of - older.as_of).days / 30.4375, 0.0)
        con.execute(f"CREATE OR REPLACE TEMP TABLE ok_{tag} AS SELECT TRY_CAST(CASE WHEN regexp_matches(k, '^[0-9]{{1,36}}$') "
                    f"THEN k END AS HUGEINT) AS kn FROM (SELECT {_nk(_q(key_col), width)} AS k FROM {ov_})")
        if months > 0:
            for iid, grown in con.execute(
                    f"SELECT x.id, x.issued_to - COALESCE((SELECT max(o.kn) FROM ok_{tag} o WHERE o.kn BETWEEN x.f AND x.t), x.f - 1) "
                    f"FROM ivx_{tag} x WHERE NOT x.extern AND x.f IS NOT NULL").fetchall():
                if grown is not None and grown > 0:
                    delta_rate[str(iid)] = float(grown) / months
                    rate_basis[str(iid)] = "nriv_delta"
    if delta_rate:  # a growth rate between two snapshots beats the created dates
        con.register(f"dr_{tag}", _hugeint_table([{"id": i, "rate": str(r)} for i, r in delta_rate.items()],
                                                  {"id": "str", "rate": "str"}))
        con.execute(f"CREATE OR REPLACE TEMP TABLE rate_{tag} AS SELECT COALESCE(d.id, r.id) AS id, "
                    f"COALESCE(CAST(d.rate AS DOUBLE), r.rate) AS rate FROM rate_{tag} r FULL JOIN dr_{tag} d ON d.id = r.id")
    con.execute(
        f"CREATE OR REPLACE TEMP TABLE st_{tag} AS SELECT s.k, s.g, s.kn, COALESCE(gm.tg, s.g) AS tg, "
        f"max(CASE WHEN v.extern AND ((s.kn IS NOT NULL AND v.f IS NOT NULL AND s.kn BETWEEN v.f AND v.t) OR "
        f"(s.kn IS NULL AND v.ft IS NOT NULL AND length(s.k) = length(v.ft) AND s.k BETWEEN v.ft AND v.tt)) THEN 1 ELSE 0 END) AS ext_hit, "
        f"max(CASE WHEN NOT v.extern AND s.kn BETWEEN v.f AND v.t AND s.kn <= v.issued_to THEN 1 ELSE 0 END) AS issued_hit, "
        f"max(CASE WHEN NOT v.extern AND s.kn BETWEEN v.f AND v.t AND s.kn > v.issued_to THEN 1 ELSE 0 END) AS ahead_hit, "
        f"min(CASE WHEN NOT v.extern AND s.kn BETWEEN v.f AND v.t AND s.kn > v.issued_to AND r.rate > 0 "
        f"THEN CAST(s.kn - v.issued_to AS DOUBLE) / r.rate END) AS months, count(v.id) AS n_iv "
        f"FROM sk_{tag} s LEFT JOIN gmap_{tag} gm ON gm.g = s.g LEFT JOIN giv_{tag} v ON v.g = COALESCE(gm.tg, s.g) "
        f"LEFT JOIN rate_{tag} r ON r.id = v.id GROUP BY s.k, s.g, s.kn, COALESCE(gm.tg, s.g)")

    # classes and range state in one table
    con.execute(
        f"CREATE OR REPLACE TEMP TABLE cls_{tag} AS SELECT j.k, j.g, "
        f"CASE WHEN j.clash AND e.cls = 'same_object' THEN 'same_object' "
        f"WHEN d.a IS NOT NULL THEN 'duplicate_of' "
        f"WHEN NOT j.clash THEN 'free' "
        f"WHEN e.cls IS NOT NULL THEN e.cls "
        f"WHEN f.k IS NOT NULL THEN f.cls "
        f"WHEN j.cmp >= 2 AND j.eq = j.cmp THEN 'same_object' ELSE 'different_object' END AS class, "
        f"CASE WHEN d.a IS NOT NULL AND NOT (j.clash AND e.cls = 'same_object') THEN d.b "
        f"WHEN j.clash THEN j.tk END AS target_key, "
        f"CASE WHEN j.clash AND e.cls = 'same_object' THEN e.evidence "
        f"WHEN d.a IS NOT NULL THEN d.evidence WHEN NOT j.clash THEN 'none' WHEN e.cls IS NOT NULL THEN e.evidence "
        f"WHEN f.k IS NOT NULL THEN f.evidence "
        f"WHEN j.cmp >= 2 THEN 'identity_fields' ELSE 'none' END AS evidence, "
        f"CASE WHEN j.clash THEN CAST(j.cmp AS INTEGER) END AS fields_compared, "
        f"CASE WHEN j.clash THEN CAST(j.eq AS INTEGER) END AS fields_equal, "
        f"CASE WHEN x.ext_hit = 1 THEN 'fits_external' "
        f"WHEN COALESCE(gr.envop, '') <> '' THEN 'unchecked_by_config' "
        f"WHEN x.n_iv = 0 THEN 'unresolved' WHEN x.issued_hit = 1 THEN 'in_internal_issued' "
        f"WHEN x.ahead_hit = 1 THEN 'in_internal_ahead' ELSE 'outside_all' END AS range_state, "
        f"CASE WHEN x.ext_hit = 0 AND x.issued_hit = 0 AND x.ahead_hit = 1 AND x.months IS NOT NULL "
        f"THEN round(x.months, 2) END AS reached_in_months, "
        f"x.kn, x.tg, j.meins_diff AND j.clash AS meins_diff, f.score AS score, COALESCE(f.review, false) AS fz_review "
        f"FROM j_{tag} j JOIN st_{tag} x ON x.k = j.k LEFT JOIN ev_{tag} e ON e.k = j.k LEFT JOIN fz_{tag} f ON f.k = j.k "
        f"LEFT JOIN dup_{tag} d ON d.a = j.k LEFT JOIN gr_{tag} gr ON gr.g = x.tg")

    # summary, per group
    rows = con.execute(
        f"SELECT g, count(*), count(*) FILTER (WHERE class = 'different_object'), "
        f"count(*) FILTER (WHERE class <> 'same_object' AND range_state IN ('in_internal_issued','in_internal_ahead','outside_all')), "
        f"count(*) FILTER (WHERE class <> 'same_object' AND range_state = 'unresolved'), "
        f"count(*) FILTER (WHERE NOT (class = 'same_object' OR range_state IN ('fits_external','unchecked_by_config','unresolved'))), "
        f"count(*) FILTER (WHERE kn IS NULL) FROM cls_{tag} GROUP BY g").fetchall()
    summary = {g: {"count": n, "different_object": d, "range_conflicts": c, "unresolved": u, "all_clear": bad == 0 and d == 0,
                   "numeric": nonnum == 0} for g, n, d, c, u, bad, nonnum in rows}
    need_runs = [g for g, v in summary.items() if not v["all_clear"] and v["numeric"]]
    if need_runs:
        for g, lo, hi in _runs_sql(con, f"cls_{tag}", key_col, need_runs, by_group=True):
            summary[g].setdefault("source_runs", []).append((int(lo), int(hi)))

    key_length = _key_length(ko)
    ivs = con.execute(f"SELECT x.id, x.nr, x.extern, x.f, x.t, x.ft, x.tt, x.issued_to, r.rate FROM ivx_{tag} x "
                      f"LEFT JOIN rate_{tag} r ON r.id = x.id").fetchall()
    by_group: dict[str, dict] = {}
    for g, v in tg_groups.items():
        ext, inte = [], []
        for iid, nr, extern, f, t_, ft, tt, issued, rate in ivs:
            if nr not in (v["internal"], v["external"]) or f is None:
                continue
            if extern:
                ext.append({"range": nr, "from": int(f), "to": int(t_)})
            else:
                inte.append({"range": nr, "from": int(f), "to": int(t_), "issued_to": int(issued), "left": int(t_ - issued),
                             "rate": float(rate) if rate else None})
        by_group[g] = {"external": ext, "internal": inte}
    # source groups mapped to a target group take its ranges
    ranges_in: dict[str, Any] = {"by_group": {g: by_group.get(gm.get(g, g), {"external": [], "internal": []}) for g in summary},
                                 "target_runs": (lambda: [(int(a), int(b)) for a, b in _runs_sql(con, f"tk_{tag}", key_col)])}
    proposals = propose_rules(summary, ranges_in, key_length, headroom)

    # the ranges of the target, with what the proposals would add
    incoming: dict[str, int] = {}
    for p in proposals:
        if p["strategy"] == "renumber_internal":
            incoming[p["params"]["range"]] = incoming.get(p["params"]["range"], 0) + summary[p["group_value"]]["count"]
        elif p["strategy"] == "external_range":
            incoming[p["params"]["range"]] = incoming.get(p["params"]["range"], 0) + summary[p["group_value"]]["count"]
    ranges_out = []
    for iid, nr, extern, f, t_, ft, tt, issued, rate in ivs:
        left = None if issued is None else int(t_ - issued)
        inc = incoming.get(nr, 0)
        left_after = None if left is None else left - inc
        ranges_out.append({
            "object": ko.object, "NRRANGENR": nr, "EXTERNIND": "X" if extern else "", "FROMNUMBER": ft, "TONUMBER": tt,
            "issued_to": None if issued is None else int(issued), "left": left,
            "rate": float(rate) if rate else None, "rate_basis": (rate_basis.get(str(iid)) or "created_dates") if rate else None,
            "months_left": round(left / float(rate), 1) if left is not None and rate else None,
            "incoming": inc, "left_after": left_after,
            "months_left_after": round(left_after / float(rate), 1) if left_after is not None and rate else None,
            "overlaps": [], "source_system_id": None})
    coverage["ranges_unresolved"] = sorted(g for g, v in summary.items()
                                           if not cfg.groups.get(gm.get(g, g)) or not any(
                                               i["nr"] in (cfg.groups[gm.get(g, g)]["internal"], cfg.groups[gm.get(g, g)]["external"])
                                               for i in cfg.intervals))
    cnt = con.execute(f"SELECT count(*), count(*) FILTER (WHERE class='free'), count(*) FILTER (WHERE class='same_object'), "
                      f"count(*) FILTER (WHERE class='different_object'), count(*) FILTER (WHERE class='duplicate_of'), "
                      f"count(*) FILTER (WHERE meins_diff AND class='same_object') FROM cls_{tag}").fetchone()
    by_state = dict(con.execute(f"SELECT range_state, count(*) FROM cls_{tag} GROUP BY 1").fetchall())
    counts = {"keys": cnt[0], "free": cnt[1], "same_object": cnt[2], "different_object": cnt[3], "duplicate_of": cnt[4],
              "range_state": {k: by_state.get(k, 0) for k in RANGE_STATES}, "base_unit_differs": cnt[5],
              "needs_decision": 0, "source_keys_read": n_src}
    return Collected(tag, src.system_id, f"cls_{tag}", summary, proposals, {"intervals": ranges_out}, counts, coverage,
                     key_length, f"sk_{tag}")


def _key_length(ko: KeyObject) -> int:
    from sap.ddic import get_dictionary

    f = get_dictionary("ecc6").field(ko.table, ko.key)
    return int(f.length) if f and f.length else 18


def key_width(ko: KeyObject) -> int:
    return _key_length(ko)


def apply_rules_sql(con, c: Collected, ko: KeyObject, rules: dict[str, dict], tag_out: str) -> str:
    """The classified rows of one source system with the effective strategy and proposed new number of its group.
    ``rules``: group -> {"strategy", "params"}. Returns the name of the temp table."""
    import pyarrow as pa

    items = [(g, r["strategy"], int((r.get("params") or {}).get("offset", 0)), str((r.get("params") or {}).get("range") or ""))
             for g, r in rules.items() if r and r.get("strategy")]
    con.register(f"rl_{tag_out}", pa.table({"g": pa.array([i[0] for i in items], pa.string()),
                                            "strategy": pa.array([i[1] for i in items], pa.string()),
                                            "off": pa.array([i[2] for i in items], pa.int64()),
                                            "rng": pa.array([i[3] for i in items], pa.string())}))
    L = c.key_length
    shifted = (f"CASE WHEN r.strategy = 'keep' THEN x.k WHEN r.strategy IN ('offset', 'external_range') AND x.kn IS NOT NULL "
               f"AND x.kn + r.off >= 0 AND length(CAST(x.kn + r.off AS VARCHAR)) <= {L} "
               f"THEN lpad(CAST(x.kn + r.off AS VARCHAR), CAST(length(x.k) AS INTEGER), '0') END")
    con.execute(f"CREATE OR REPLACE TEMP TABLE out_{tag_out} AS SELECT x.*, r.strategy AS strategy, {shifted} AS proposed_target_key "
                f"FROM {c.table} x LEFT JOIN rl_{tag_out} r ON r.g = x.g")
    return f"out_{tag_out}"


def write_collisions(con, ko: KeyObject, tables: list[tuple[str, str]], path: str) -> int:
    """One Parquet file of an object: ``tables`` is ``[(temp table with strategy, source system id)]``."""

    key_col = f"{ko.table}.{ko.key}"
    parts = []
    for name, sid in tables:
        parts.append(f"SELECT k AS {_q(key_col)}, '{sid.replace(chr(39), '')}' AS source_system_id, '{ko.object}' AS object, "
                     f"g AS group_value, class, target_key, evidence, fields_compared, fields_equal, range_state, "
                     f"reached_in_months, strategy, proposed_target_key, "
                     f"(class = 'different_object' AND (evidence = 'none' OR strategy IS NULL OR fz_review)) AS needs_decision, "
                     f"score FROM {name}")
    sql = ("SELECT * FROM (" + " UNION ALL ".join(parts) + f") ORDER BY class, source_system_id, {_q(key_col)}")
    quoted = path.replace("'", "''")
    return int(con.execute(f"COPY ({sql}) TO '{quoted}' (FORMAT PARQUET, ROW_GROUP_SIZE {ROW_GROUP})").fetchone()[0])


# segments (spec 8.8) ---------------------------------------------------------------------------------------------

def compare_segments(con, ko: KeyObject, tgt: Side, src: Side, *, kind: str, target_org: str | None, width: int,
                     out_dir: str, tag: str, key_map: str | None = None, valuation: dict | None = None) -> dict:
    """Per segment table: keys on both sides, on the source only, on the target only, and a histogram of the fields that
    differ. Writes ``segments.<TABLE>.parquet`` (key, side, fields_differing) into ``out_dir``. No value is stored.
    ``key_map``: a view ``(k, tk)`` that renames source keys to the number they will have."""
    out: list[dict] = []
    for seg, keys in ko.segments.items():
        org_f = ko.org_field[seg]
        if kind in ("company_code", "plant") and ko.org_kind[seg] != kind:
            continue
        if not (src.has(seg, *keys) and tgt.has(seg, *keys)):
            out.append({"table": seg, "both": 0, "source_only": 0, "target_only": 0, "fields": [], "comparable": False,
                        "reason": "not read from one of the systems"})
            continue
        if seg == "MBEW" and kind == "plant" and valuation is not None and not valuation.get("same", True):
            out.append({"table": seg, "both": 0, "source_only": 0, "target_only": 0, "fields": [], "comparable": False,
                        "reason": valuation.get("reason") or "The plants are valued in different company codes, "
                                                              "so valuation data is not compared."})
            continue
        okeys = [k for k in keys if k != org_f]
        key0 = keys[0]
        non_key = sorted((src.columns[seg] & tgt.columns[seg]) - {f"{seg}.{k}" for k in keys})

        def side_sql(side: Side, org_values: list[str] | None, mapped: bool) -> tuple[str, list]:
            sel = [f"{_nk(_q(f'{seg}.{key0}'), width) if k == key0 else 'trim(CAST(' + _q(f'{seg}.{k}') + ' AS VARCHAR))'} AS {_q(k)}"
                   for k in okeys]
            if mapped and key_map:
                sel[okeys.index(key0)] = f"COALESCE(m.tk, {_nk(_q(f'{seg}.{key0}'), width)}) AS {_q(key0)}"
            sel += [f"{_q(c)} AS {_q('v_' + c)}" for c in non_key]
            frm = side.views[seg] + (f" LEFT JOIN {key_map} m ON m.k = {_nk(_q(f'{seg}.{key0}'), width)}" if mapped and key_map else "")
            where = "true"
            params: list = []
            if org_values is not None:
                where = f"list_contains(?, trim(CAST({_q(f'{seg}.{org_f}')} AS VARCHAR)))"
                params = [org_values]
            return f"SELECT {', '.join(sel)} FROM {frm} WHERE {where}", params

        s_org = src.org if kind != "system" or src.org else None
        t_org = [target_org] if target_org and kind != "system" else None
        ssql, sp = side_sql(src, s_org if s_org else None, True)
        tsql, tp = side_sql(tgt, t_org, False)
        con.execute(f"CREATE OR REPLACE TEMP TABLE sg_s_{tag}_{seg} AS {ssql}", sp)
        con.execute(f"CREATE OR REPLACE TEMP TABLE sg_t_{tag}_{seg} AS {tsql}", tp)
        on = " AND ".join(f"a.{_q(k)} = b.{_q(k)}" for k in okeys)
        diff_terms = " + ".join(f"CASE WHEN a.{_q('v_' + c)} IS DISTINCT FROM b.{_q('v_' + c)} THEN 1 ELSE 0 END"
                                for c in non_key) or "0"
        keysel = ", ".join(f"COALESCE(a.{_q(k)}, b.{_q(k)}) AS {_q(f'{seg}.{k}')}" for k in okeys)
        con.execute(f"CREATE OR REPLACE TEMP TABLE sg_{tag}_{seg} AS SELECT {keysel}, "
                    f"CASE WHEN a.{_q(okeys[0])} IS NULL THEN 'target' WHEN b.{_q(okeys[0])} IS NULL THEN 'source' ELSE 'both' END AS side, "
                    f"CASE WHEN a.{_q(okeys[0])} IS NOT NULL AND b.{_q(okeys[0])} IS NOT NULL THEN CAST({diff_terms} AS INTEGER) END "
                    f"AS fields_differing FROM sg_s_{tag}_{seg} a FULL JOIN sg_t_{tag}_{seg} b ON {on}")
        both, so, to = (con.execute(f"SELECT count(*) FILTER (WHERE side='both'), count(*) FILTER (WHERE side='source'), "
                                    f"count(*) FILTER (WHERE side='target') FROM sg_{tag}_{seg}").fetchone())
        hist: list[dict[str, Any]] = []
        if non_key and both:
            agg = ", ".join(f"sum(CASE WHEN a.{_q('v_' + c)} IS DISTINCT FROM b.{_q('v_' + c)} THEN 1 ELSE 0 END)" for c in non_key)
            vals = con.execute(f"SELECT {agg} FROM sg_s_{tag}_{seg} a JOIN sg_t_{tag}_{seg} b ON {on}").fetchone() or ()
            hist = sorted(({"field": c, "differing": int(v or 0)} for c, v in zip(non_key, vals) if v), key=lambda x: (-int(str(x["differing"])), str(x["field"])))[:30]
        os.makedirs(os.path.join(out_dir, "parts"), exist_ok=True)
        quoted = os.path.join(out_dir, "parts", f"{seg}.{src.system_id}.parquet").replace("'", "''")
        sid = src.system_id.replace("'", "")
        con.execute(f"COPY (SELECT *, '{sid}' AS source_system_id FROM sg_{tag}_{seg}) TO '{quoted}' (FORMAT PARQUET)")
        out.append({"table": seg, "both": both, "source_only": so, "target_only": to, "fields": hist, "comparable": True,
                    "reason": None})
    return {"tables": out}


# --------------------------------------------------------------------------------------------------------------------
# 3. the database layer
# --------------------------------------------------------------------------------------------------------------------

def _uid(value: Any, what: str = "scenario") -> str:
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, TypeError, AttributeError):
        raise KeyForecastError(404, f"No such {what}.")


def _j(v: Any) -> str:
    return json.dumps(v, default=str)


def _audit(session, tenant_id: str, actor: "Actor | None", action: str, entity_type: str, entity_id: str,
           after: dict) -> None:
    from api.services.purge import write_audit_row

    write_audit_row(session, tenant_id, actor, action, entity_type, entity_id, after)


def _label(actor: Any) -> str | None:
    return getattr(actor, "email", None)


def _enabled() -> None:
    from api.config import settings

    if not settings.key_forecast:
        raise KeyForecastError(409, "The key forecast is turned off on this installation.")


def _scenario_out(r: Any) -> dict:
    m = r._mapping if hasattr(r, "_mapping") else r
    return {"id": str(m["id"]), "name": m["name"], "kind": m["kind"],
            "target": {"system_id": str(m["target_system_id"]),
                       "version_id": str(m["target_version_id"]) if m["target_version_id"] else None,
                       "org": m["target_org"]},
            "sources": m["sources"] or [], "objects": list(m["objects"] or []), "status": m["status"],
            "agreed_by_label": m["agreed_by_label"], "agreed_at": m["agreed_at"], "created_at": m["created_at"],
            "updated_at": m["updated_at"]}


def _get_row(session, tenant_id: str, scenario_id: str) -> Any:
    row = session.execute(text("SELECT * FROM key_merge_scenarios WHERE id = CAST(:i AS uuid) "
                               "AND tenant_id = CAST(:t AS uuid)"), {"i": _uid(scenario_id), "t": str(tenant_id)}).first()
    if row is None:
        raise KeyForecastError(404, "No such forecast.")
    return row


def _latest_run(session, tenant_id: str, scenario_id: str) -> dict | None:
    row = session.execute(text("SELECT id FROM key_forecast_runs WHERE tenant_id = CAST(:t AS uuid) "
                               "AND scenario_id = CAST(:s AS uuid) ORDER BY created_at DESC LIMIT 1"),
                          {"t": str(tenant_id), "s": scenario_id}).first()
    return get_run(session, tenant_id, str(row[0])) if row else None


def list_scenarios(session, tenant_id: str) -> dict:
    rows = session.execute(text("SELECT * FROM key_merge_scenarios WHERE tenant_id = CAST(:t AS uuid) "
                                "ORDER BY created_at DESC"), {"t": str(tenant_id)}).fetchall()
    out = []
    for r in rows:
        s = _scenario_out(r)
        s["latest_run"] = _latest_run(session, tenant_id, s["id"])
        out.append(s)
    return {"items": out}


def get_scenario(session, tenant_id: str, scenario_id: str) -> dict:
    s = _scenario_out(_get_row(session, tenant_id, scenario_id))
    s["latest_run"] = _latest_run(session, tenant_id, s["id"])
    return s


def _validate_body(session, tenant_id: str, body: dict, current: dict | None = None) -> dict:
    """The create body after checks; for a patch, merged over ``current``. Raises 400."""
    cur = current or {}
    kind = body.get("kind", cur.get("kind"))
    name = str(body.get("name", cur.get("name")) or "").strip()
    target = {**(cur.get("target") or {}), **(body.get("target") or {})}
    sources = body["sources"] if "sources" in body else cur.get("sources")
    objects = body["objects"] if "objects" in body else cur.get("objects")
    if not name:
        raise KeyForecastError(400, "A forecast needs a name.")
    if kind not in KINDS:
        raise KeyForecastError(400, "The kind must be system, company_code or plant.")
    if not target.get("system_id"):
        raise KeyForecastError(400, "A forecast needs a target system.")
    if kind != "system" and not str(target.get("org") or "").strip():
        raise KeyForecastError(400, "A company code or plant forecast needs the target company code or plant.")
    if not sources:
        raise KeyForecastError(400, "A forecast needs at least one source.")
    bad = [o for o in (objects or []) if o not in KEY_OBJECTS]
    if bad or not objects:
        raise KeyForecastError(400, f"Unknown object: {', '.join(bad) or 'none given'}.")
    clean_sources = []
    for s in sources:
        sid = s.get("system_id")
        if not sid:
            raise KeyForecastError(400, "Every source needs a system.")
        org = [str(x).strip() for x in (s.get("org") or []) if str(x).strip()]
        if str(sid) == str(target["system_id"]) and not org:
            raise KeyForecastError(400, "A source that is the target system needs the company codes or plants to merge.")
        if kind != "system" and not org:
            raise KeyForecastError(400, "A company code or plant forecast needs the codes of every source.")
        clean_sources.append({"system_id": str(sid), "version_id": s.get("version_id") or None, "org": org})
    ids = sorted({str(target["system_id"]), *[str(s["system_id"]) for s in clean_sources]})
    try:
        for i in ids:
            uuid.UUID(i)
    except ValueError:
        raise KeyForecastError(400, "A system id is not valid.")
    known = {r[0] for r in session.execute(text("SELECT id::text FROM sap_systems WHERE tenant_id = CAST(:t AS uuid) "
                                                "AND id = ANY(CAST(:i AS uuid[]))"), {"t": str(tenant_id), "i": ids})}
    if set(ids) - known:
        raise KeyForecastError(400, "A system of the forecast does not exist.")
    return {"name": name, "kind": kind, "target": {"system_id": str(target["system_id"]),
                                                     "version_id": target.get("version_id") or None,
                                                     "org": str(target.get("org") or "").strip() or None},
            "sources": clean_sources, "objects": list(dict.fromkeys(objects))}


def create_scenario(session, tenant_id: str, body: dict, actor: "Actor") -> dict:
    _enabled()
    b = _validate_body(session, tenant_id, body)
    if session.execute(text("SELECT 1 FROM key_merge_scenarios WHERE tenant_id = CAST(:t AS uuid) AND name = :n"),
                       {"t": str(tenant_id), "n": b["name"]}).first():
        raise KeyForecastError(409, "A forecast with this name exists.")
    row = session.execute(text("""
        INSERT INTO key_merge_scenarios (tenant_id, name, kind, target_system_id, target_version_id, target_org,
                                         sources, objects, created_by)
        VALUES (CAST(:t AS uuid), :n, :k, CAST(:ts AS uuid), CAST(:tv AS uuid), :to, CAST(:s AS jsonb), :o,
                CAST(:u AS uuid)) RETURNING *"""),
                          {"t": str(tenant_id), "n": b["name"], "k": b["kind"], "ts": b["target"]["system_id"],
                           "tv": b["target"]["version_id"], "to": b["target"]["org"], "s": _j(b["sources"]),
                           "o": b["objects"], "u": getattr(actor, "user_id", None)}).first()
    out = _scenario_out(row)
    _audit(session, tenant_id, actor, "key_forecast.scenario_created", "key_merge_scenario", out["id"],
           {"name": out["name"], "kind": out["kind"], "objects": out["objects"]})
    out["latest_run"] = None
    return out


def update_scenario(session, tenant_id: str, scenario_id: str, body: dict, actor: "Actor") -> dict:
    row = _get_row(session, tenant_id, scenario_id)
    cur = _scenario_out(row)
    if row.status == "agreed" and set(body) - {"status"}:
        raise KeyForecastError(409, "An agreed forecast cannot be changed. Archive it first.")
    if row.status == "agreed" and body.get("status") not in (None, "archived"):
        raise KeyForecastError(409, "An agreed forecast can only be archived.")
    status = body.get("status")
    if status is not None and status not in ("draft", "archived"):
        raise KeyForecastError(400, "The status can only be set to archived.")
    changing = {k: v for k, v in body.items() if k != "status"}
    if changing:
        b = _validate_body(session, tenant_id, body, cur)
        if b["name"] != cur["name"] and session.execute(
                text("SELECT 1 FROM key_merge_scenarios WHERE tenant_id = CAST(:t AS uuid) AND name = :n"),
                {"t": str(tenant_id), "n": b["name"]}).first():
            raise KeyForecastError(409, "A forecast with this name exists.")
        session.execute(text("""UPDATE key_merge_scenarios SET name = :n, kind = :k, target_system_id = CAST(:ts AS uuid),
                  target_version_id = CAST(:tv AS uuid), target_org = :to, sources = CAST(:s AS jsonb), objects = :o,
                  status = CASE WHEN status = 'forecast' THEN 'draft' ELSE status END, updated_at = now()
                  WHERE id = CAST(:i AS uuid) AND tenant_id = CAST(:t AS uuid)"""),
                        {"i": cur["id"], "t": str(tenant_id), "n": b["name"], "k": b["kind"],
                         "ts": b["target"]["system_id"], "tv": b["target"]["version_id"], "to": b["target"]["org"],
                         "s": _j(b["sources"]), "o": b["objects"]})
    if status == "archived":
        session.execute(text("UPDATE key_merge_scenarios SET status = 'archived', updated_at = now() "
                             "WHERE id = CAST(:i AS uuid) AND tenant_id = CAST(:t AS uuid)"),
                        {"i": cur["id"], "t": str(tenant_id)})
    _audit(session, tenant_id, actor, "key_forecast.scenario_updated", "key_merge_scenario", cur["id"],
           {"fields": sorted(body)})
    return get_scenario(session, tenant_id, cur["id"])


def _remove_prefix(prefix: str | None) -> None:
    if not prefix:
        return
    from api.config import settings
    from api.services import columnar

    try:
        columnar.filesystem().delete_dir(f"{settings.minio_bucket_uploads}/{prefix.rstrip('/')}")
    except (FileNotFoundError, OSError):
        pass


def delete_scenario(session, tenant_id: str, scenario_id: str, actor: "Actor") -> None:
    row = _get_row(session, tenant_id, scenario_id)
    for (prefix,) in session.execute(text("SELECT result_prefix FROM key_forecast_runs WHERE scenario_id = CAST(:s AS uuid) "
                                          "AND tenant_id = CAST(:t AS uuid)"), {"s": str(row.id), "t": str(tenant_id)}):
        _remove_prefix(prefix)
    session.execute(text("DELETE FROM key_merge_scenarios WHERE id = CAST(:i AS uuid) AND tenant_id = CAST(:t AS uuid)"),
                    {"i": str(row.id), "t": str(tenant_id)})
    _audit(session, tenant_id, actor, "key_forecast.scenario_deleted", "key_merge_scenario", str(row.id), {"name": row.name})


# --- runs ---------------------------------------------------------------------------------------------------------

def _resolve_side(session, tenant_id: str, system_id: str, version_id: str | None) -> dict:
    """The sealed snapshot of one side: the named version, or the newest version of the system that has a manifest."""
    from api.services import snapshot_store

    if version_id:
        _uid(version_id, "version")
        row = session.execute(text("SELECT version_id::text, system_id, manifest_sha256, sealed_at FROM snapshot_manifests "
                                   "WHERE tenant_id = CAST(:t AS uuid) AND version_id = CAST(:v AS uuid)"),
                              {"t": str(tenant_id), "v": version_id}).first()
        if row is not None and row[1] and str(row[1]) != str(system_id):
            row = None
    else:
        row = session.execute(text("SELECT version_id::text, system_id, manifest_sha256, sealed_at FROM snapshot_manifests "
                                   "WHERE tenant_id = CAST(:t AS uuid) AND system_id = :s ORDER BY sealed_at DESC LIMIT 1"),
                              {"t": str(tenant_id), "s": str(system_id)}).first()
    if row is None:
        raise KeyForecastError(409, "A side of this forecast has no sealed snapshot. Extract and seal the system first.")
    man = snapshot_store.manifest(session, tenant_id, row[0])
    if man is not None and man.get("purged"):
        raise KeyForecastError(409, "The data of a side of this forecast has been purged.")
    return {"system_id": str(system_id), "version_id": row[0], "manifest_sha256": row[2],
            "sealed_at": row[3].isoformat() if row[3] else None}


def _older_target(session, tenant_id: str, target: dict) -> dict | None:
    """A sealed snapshot of the target at least 30 days older than the one used, for the growth of the counter."""
    if not target.get("sealed_at"):
        return None
    row = session.execute(text(
        "SELECT version_id::text, manifest_sha256, sealed_at FROM snapshot_manifests WHERE tenant_id = CAST(:t AS uuid) "
        "AND system_id = :s AND sealed_at <= CAST(:at AS timestamptz) - INTERVAL '30 days' ORDER BY sealed_at DESC LIMIT 1"),
        {"t": str(tenant_id), "s": target["system_id"], "at": target["sealed_at"]}).first()
    return None if row is None else {"system_id": target["system_id"], "version_id": row[0], "manifest_sha256": row[1],
                                     "sealed_at": row[2].isoformat()}


def request_run(session, tenant_id: str, scenario_id: str, actor: "Actor") -> dict:
    """Creates the run row and queues the job after the caller's commit. Raises 409 when a side has no sealed snapshot."""
    _enabled()
    row = _get_row(session, tenant_id, scenario_id)
    if row.status == "archived":
        raise KeyForecastError(409, "This forecast is archived.")
    target = _resolve_side(session, tenant_id, str(row.target_system_id), str(row.target_version_id) if row.target_version_id else None)
    sources = [_resolve_side(session, tenant_id, s["system_id"], s.get("version_id")) for s in (row.sources or [])]
    inputs = {"target": target, "sources": sources, "older_target": _older_target(session, tenant_id, target)}
    run_id = session.execute(text("""
        INSERT INTO key_forecast_runs (tenant_id, scenario_id, status, inputs, requested_by, requested_by_label)
        VALUES (CAST(:t AS uuid), CAST(:s AS uuid), 'queued', CAST(:i AS jsonb), CAST(:u AS uuid), :l) RETURNING id::text"""),
                             {"t": str(tenant_id), "s": str(row.id), "i": _j(inputs), "u": getattr(actor, "user_id", None),
                              "l": _label(actor)}).scalar()
    job_id = str(uuid.uuid4())
    session.execute(text("UPDATE key_forecast_runs SET task_id = :j WHERE id = CAST(:i AS uuid)"), {"j": job_id, "i": run_id})

    def send(_session) -> None:  # after the caller's commit: the worker must find the row
        from workers.celery_app import celery_app

        celery_app.send_task("workers.tasks.key_forecast.run_forecast", args=[str(tenant_id), run_id], task_id=job_id)

    event.listen(session, "after_commit", send, once=True)
    return {"run_id": run_id, "job_id": job_id}


def get_run(session, tenant_id: str, run_id: str) -> dict:
    r = session.execute(text("SELECT * FROM key_forecast_runs WHERE id = CAST(:i AS uuid) AND tenant_id = CAST(:t AS uuid)"),
                        {"i": _uid(run_id, "run"), "t": str(tenant_id)}).first()
    if r is None:
        raise KeyForecastError(404, "No such run.")
    m = r._mapping
    return {"id": str(m["id"]), "scenario_id": str(m["scenario_id"]), "status": m["status"], "inputs": m["inputs"],
            "summary": m["summary"], "ranges": m["ranges"], "segments": m["segments"], "coverage": m["coverage"],
            "result_sha256": m["result_sha256"], "error": m["error"], "requested_by_label": m["requested_by_label"],
            "created_at": m["created_at"], "finished_at": m["finished_at"]}


def _run_row(session, tenant_id: str, run_id: str) -> Any:
    r = session.execute(text("SELECT * FROM key_forecast_runs WHERE id = CAST(:i AS uuid) AND tenant_id = CAST(:t AS uuid)"),
                        {"i": _uid(run_id, "run"), "t": str(tenant_id)}).first()
    if r is None:
        raise KeyForecastError(404, "No such run.")
    return r


def _newest_done_run(session, tenant_id: str, scenario_id: str) -> Any:
    r = session.execute(text("SELECT * FROM key_forecast_runs WHERE tenant_id = CAST(:t AS uuid) AND scenario_id = CAST(:s AS uuid) "
                             "AND status = 'done' ORDER BY created_at DESC LIMIT 1"),
                        {"t": str(tenant_id), "s": scenario_id}).first()
    if r is None:
        raise KeyForecastError(409, "Run the forecast first.")
    return r


# --- reading what the engine needs from Postgres ------------------------------------------------------------------

def _config_rows(session, tenant_id: str, system_id: str, tables: list[str]) -> dict[str, list[dict]]:
    """Live configuration tables of a system as rows (``config_snapshots``); the newest per table wins."""
    out: dict[str, list[dict]] = {}
    for table, data in session.execute(text(
            "SELECT config_table, config_data FROM config_snapshots WHERE tenant_id = CAST(:t AS uuid) "
            "AND system_id = CAST(:s AS uuid) AND config_table = ANY(CAST(:c AS text[])) "
            "ORDER BY (source = 'live') ASC, synced_at ASC"), {"t": str(tenant_id), "s": system_id, "c": tables}):
        out[table] = [r for r in (data or []) if isinstance(r, dict)]
    return out


def _range_objects(session, tenant_id: str) -> dict[str, str]:
    v = session.execute(text("SELECT value FROM tenant_settings WHERE tenant_id = CAST(:t AS uuid) AND key = 'key_forecast.range_objects'"),
                        {"t": str(tenant_id)}).scalar()
    return golden_keys.range_objects(v if isinstance(v, dict) else None)


def _group_map(session, tenant_id: str, ko: KeyObject, src_id: str, tgt_id: str) -> dict[str, str]:
    """Source account group -> target group, from confirmed transfer value mappings (pair scope over global)."""
    out: dict[str, str] = {}
    rows = session.execute(text(
        "SELECT source_value, target_value, source_system_id IS NOT NULL FROM transfer_value_mappings "
        "WHERE tenant_id = CAST(:t AS uuid) AND module = :m AND target_field = ANY(CAST(:f AS text[])) AND status = 'confirmed' "
        "AND (source_system_id IS NULL OR source_system_id = CAST(:s AS uuid)) "
        "AND (target_system_id IS NULL OR target_system_id = CAST(:g AS uuid)) ORDER BY 3 ASC"),
        {"t": str(tenant_id), "m": ko.domain, "f": [f"{ko.table}.{ko.group}", ko.group], "s": src_id, "g": tgt_id})
    for sv, tv, _pair in rows:
        out[str(sv).strip()] = str(tv).strip()
    return out


def _golden_keys_of(rows: dict[str, tuple], k: str, system_id: str) -> tuple[str, tuple] | None:
    """The golden record of key ``k`` held by ``system_id``: plain or qualified key, whichever carries the system."""
    cands = [(key, rows[key]) for key in (k, golden_keys.qualify(k, system_id)) if key in rows]
    for key, rec in cands:
        if system_id in rec[2]:
            return key, rec
    untagged = [(key, rec) for key, rec in cands if not rec[2]]
    return untagged[0] if len(untagged) == 1 and len(cands) == 1 else None


def golden_evidence(session, tenant_id: str, domain: str, keys: list[str], src_id: str, tgt_id: str) -> list[tuple]:
    """For clashing keys: ``(key, class, evidence)`` from pair constraints, golden clusters and match scores, in that
    order. Keys with none of them are left to the identity fields."""
    from api.services.merge_explain import AUTO_MERGE, pair_key

    out: list[tuple] = []
    for i in range(0, len(keys), TARGET_ID_PARAMS["chunk"]):
        chunk = keys[i:i + TARGET_ID_PARAMS["chunk"]]
        want = sorted({x for k in chunk for x in (k, golden_keys.qualify(k, src_id), golden_keys.qualify(k, tgt_id))})
        rows = {r[1]: (r[0], r[2], golden_keys.contribution_systems(r[3] if isinstance(r[3], dict) else {}))
                for r in session.execute(text(
                    "SELECT id::text, sap_object_key, merged_into::text, COALESCE(own_contributions, source_contributions) "
                    "FROM master_records WHERE tenant_id = CAST(:t AS uuid) AND domain = :d "
                    "AND sap_object_key = ANY(CAST(:k AS text[]))"), {"t": str(tenant_id), "d": domain, "k": want})}
        pairs: dict[str, tuple] = {}
        for k in chunk:
            a, b = _golden_keys_of(rows, k, src_id), _golden_keys_of(rows, k, tgt_id)
            if a and b and a[0] != b[0]:
                pairs[k] = (a, b)
        if not pairs:
            continue
        gk = sorted({x[0] for p in pairs.values() for x in p})
        blocked = {(r[0], r[1]) for r in session.execute(text(
            "SELECT key_lo, key_hi FROM mdm_pair_constraints WHERE tenant_id = CAST(:t AS uuid) AND domain = :d "
            "AND kind = 'do_not_match' AND key_lo = ANY(CAST(:k AS text[])) AND key_hi = ANY(CAST(:k AS text[]))"),
            {"t": str(tenant_id), "d": domain, "k": gk})}
        scored = {pair_key(r[0], r[1]) for r in session.execute(text(
            "SELECT candidate_a_key, candidate_b_key FROM match_scores WHERE tenant_id = CAST(:t AS uuid) AND domain = :d "
            "AND candidate_a_key = ANY(CAST(:k AS text[])) AND candidate_b_key = ANY(CAST(:k AS text[])) "
            "AND (total_score >= :am OR steward_decision IN ('accept', 'merge'))"),
            {"t": str(tenant_id), "d": domain, "k": gk, "am": AUTO_MERGE})}
        for k, ((ak, arec), (bk, brec)) in pairs.items():
            pk = pair_key(ak, bk)
            if pk in blocked:
                out.append((k, "different_object", "pair_constraint"))
            elif (arec[1] or arec[0]) == (brec[1] or brec[0]):
                out.append((k, "same_object", "golden_cluster"))
            elif pk in scored:
                out.append((k, "same_object", "match_score"))
    return out


def golden_duplicates(session, tenant_id: str, domain: str, src_id: str, tgt_id: str) -> list[tuple]:
    """Same object under another number: ``(source key, target key, evidence)`` from clusters and match scores that join a
    record of the source system to one of the target system."""
    from api.services.merge_explain import AUTO_MERGE

    def systems(c: Any) -> set[str]:
        return golden_keys.contribution_systems(c if isinstance(c, dict) else {})

    found: dict[str, tuple] = {}
    heads: dict[str, list[tuple]] = {}
    conn = session.connection().execution_options(stream_results=True, yield_per=2000)
    for key, head, c in conn.execute(text(
            "SELECT r.sap_object_key, COALESCE(r.merged_into, r.id)::text, COALESCE(r.own_contributions, r.source_contributions) "
            "FROM master_records r WHERE r.tenant_id = CAST(:t AS uuid) AND r.domain = :d AND (r.merged_into IS NOT NULL "
            "OR EXISTS (SELECT 1 FROM master_records m WHERE m.merged_into = r.id AND m.tenant_id = r.tenant_id))"),
            {"t": str(tenant_id), "d": domain}):
        heads.setdefault(head, []).append((golden_keys.plain(key), systems(c)))
    for members in heads.values():
        for a, sa in members:
            if src_id not in sa:
                continue
            for b, sb in members:
                if tgt_id in sb and a != b:
                    found.setdefault(a, (a, b, "golden_cluster"))
    for ka, kb, ca, cb in conn.execute(text(
            "SELECT ms.candidate_a_key, ms.candidate_b_key, COALESCE(ra.own_contributions, ra.source_contributions), "
            "COALESCE(rb.own_contributions, rb.source_contributions) FROM match_scores ms "
            "JOIN master_records ra ON ra.tenant_id = ms.tenant_id AND ra.domain = ms.domain AND ra.sap_object_key = ms.candidate_a_key "
            "JOIN master_records rb ON rb.tenant_id = ms.tenant_id AND rb.domain = ms.domain AND rb.sap_object_key = ms.candidate_b_key "
            "WHERE ms.tenant_id = CAST(:t AS uuid) AND ms.domain = :d AND (ms.total_score >= :am OR ms.steward_decision IN ('accept', 'merge'))"),
            {"t": str(tenant_id), "d": domain, "am": AUTO_MERGE}):
        for x, y, sx, sy in ((ka, kb, ca, cb), (kb, ka, cb, ca)):
            px, py = golden_keys.plain(x), golden_keys.plain(y)
            if px != py and src_id in systems(sx) and tgt_id in systems(sy):
                found.setdefault(px, (px, py, "match_score"))
    return list(found.values())


def _evidence_fn(session, tenant_id: str, ko: KeyObject, tgt_id: str, width: int):
    from api.services import columnar

    def pad(k: str) -> str:
        return k.rjust(width, "0") if k.isdigit() and len(k) < width else k

    def fn(con, view: str, src_id: str):
        ev: list[tuple] = []
        for batch in columnar.stream(con, f"SELECT k FROM {view}", batch_rows=TARGET_ID_PARAMS["chunk"]):
            ev += golden_evidence(session, tenant_id, ko.domain, batch.column(0).to_pylist(), src_id, tgt_id)
        return ev, golden_duplicates(session, tenant_id, ko.domain, src_id, tgt_id)

    return fn


def _fuzzy_fn(session, tenant_id: str, ko: KeyObject, width: int):
    """Scores the clashing keys that no evidence decided, with the tenant's active match rules for the object's domain.

    Same maths as ``match_engine.score_candidate_pair(..., dry_run=True)`` (it calls ``merge_explain.explain_pair`` with
    the engine's own thresholds), but the rules are read once and the semantic comparator is never called, so the
    forecast stays deterministic, calls no model and issues no query per pair. A ``semantic`` rule is left out.
    Rule fields are read from ``ko.table`` of both sealed extractions: ``FIELD`` or ``TABLE.FIELD``, any case.
    Returns None when the domain has no usable rule (``fuzzy_unavailable``)."""
    from api.services.merge_explain import AUTO_MERGE, REVIEW_FLOOR, explain_pair

    rules = [dict(r._mapping) for r in session.execute(text(
        "SELECT field, match_type, weight, threshold FROM match_rules WHERE tenant_id = CAST(:t AS uuid) AND domain = :d "
        "AND active = true AND match_type <> 'semantic' ORDER BY weight DESC, field, match_type"),
        {"t": str(tenant_id), "d": ko.domain})]

    def fn(con, view: str, src: Side, tgt: Side) -> list[tuple] | None:
        usable = []
        for r in rules:
            tbl, _, fld = str(r["field"]).upper().rpartition(".")
            col = f"{ko.table}.{fld}"
            if tbl in ("", ko.table) and col in src.columns.get(ko.table, ()) and col in tgt.columns.get(ko.table, ()):
                usable.append((r, col))
        if not usable:
            return None
        cols = sorted({c for _r, c in usable})

        def side_sql(sd: Side) -> str:
            sel = ", ".join(f"CAST({_q(c)} AS VARCHAR) AS v{i}" for i, c in enumerate(cols))
            order = ", ".join(f"v{i}" for i in range(len(cols)))
            return (f"SELECT * FROM (SELECT {_nk(_q(ko.table + '.' + ko.key), width)} AS k, {sel} FROM {sd.views[ko.table]}) "
                    f"WHERE k IN (SELECT k FROM {view}) QUALIFY row_number() OVER (PARTITION BY k ORDER BY {order}) = 1")

        n = len(cols)
        rows = con.execute(f"SELECT a.k, {', '.join(f'a.v{i}' for i in range(n))}, {', '.join(f'b.v{i}' for i in range(n))} "
                           f"FROM ({side_sql(src)}) a JOIN ({side_sql(tgt)}) b ON a.k = b.k ORDER BY a.k").fetchall()
        out: list[tuple] = []
        rl = [{**r, "field": c} for r, c in usable]
        for row in rows:
            a, b = dict(zip(cols, row[1:1 + n])), dict(zip(cols, row[1 + n:]))
            ex = explain_pair(rl, a, b, auto_merge=AUTO_MERGE, review_floor=REVIEW_FLOOR)
            if not ex["weight_total"]:
                continue  # every compared field was empty on a side: nothing to score, the Wave 2 class stands
            band = ex["band"]
            out.append((row[0], "same_object" if band == "auto_merge" else "different_object", "fuzzy_score",
                        float(ex["total"]), band == "steward_review"))
        return out

    return fn


# --- running -------------------------------------------------------------------------------------------------------

def _open_side(con, session, tenant_id: str, spec: dict, tag: str, tables: list[str], org: list[str] | None = None) -> tuple[Side, list[str]]:
    from api.services import columnar

    side = Side(system_id=spec["system_id"], version_id=spec["version_id"], org=org,
                manifest_sha256=spec.get("manifest_sha256"),
                as_of=datetime.fromisoformat(spec["sealed_at"]).date() if spec.get("sealed_at") else None)
    missing: list[str] = []
    for tb in dict.fromkeys(tables):
        try:
            view = columnar.table_view(con, session, tenant_id, spec["version_id"], tb, view=f"v_{tag}_{tb}")
        except LookupError:
            missing.append(tb)
            continue
        side.views[tb], side.columns[tb] = view, describe(con, view)
    return side, missing


def _put_file(local: str, bucket: str, key: str) -> None:
    from api.services import columnar

    fs = columnar.filesystem()
    if os.environ.get("MERIDIAN_SNAPSHOT_FS", "").startswith("local:"):
        fs.create_dir(os.path.dirname(f"{bucket}/{key}"), recursive=True)
    with open(local, "rb") as src, fs.open_output_stream(f"{bucket}/{key}") as out:
        shutil.copyfileobj(src, out, 1 << 20)


def _digest(paths: list[str]) -> str:
    h = hashlib.sha256()
    for p in sorted(paths, key=os.path.basename):
        h.update(os.path.basename(p).encode())
        with open(p, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
    return h.hexdigest()


def prefix_of(tenant_id: str, run_id: str) -> str:
    return f"staging/{tenant_id}/_keymaps/{run_id}/"


def _effective_rules(session, tenant_id: str, scenario_id: str, obj: str, statuses: tuple[str, ...]) -> dict[str, dict[str, dict]]:
    out: dict[str, dict[str, dict]] = {}
    for sysid, g, strat, params in session.execute(text(
            "SELECT source_system_id::text, group_value, strategy, params FROM key_mapping_rules WHERE tenant_id = CAST(:t AS uuid) "
            "AND scenario_id = CAST(:s AS uuid) AND object = :o AND status = ANY(CAST(:st AS text[]))"),
            {"t": str(tenant_id), "s": scenario_id, "o": obj, "st": list(statuses)}):
        out.setdefault(sysid, {})[g] = {"strategy": strat, "params": params or {}}
    return out


def _upsert_proposals(session, tenant_id: str, scenario_id: str, obj: str, sysid: str, proposals: list[dict]) -> list[dict]:
    """Writes the proposed rules; decided rows and rules a person set are left alone. Returns the groups with no room."""
    exhausted = []
    for p in proposals:
        if p["strategy"] is None:
            exhausted.append({"object": obj, "source_system_id": sysid, "group_value": p["group_value"]})
            continue
        session.execute(text("""
            INSERT INTO key_mapping_rules (tenant_id, scenario_id, object, source_system_id, group_value, strategy, params,
                                           basis, status, proposed_by_label)
            VALUES (CAST(:t AS uuid), CAST(:s AS uuid), :o, CAST(:y AS uuid), :g, :st, CAST(:p AS jsonb), CAST(:b AS jsonb),
                    'proposed', 'system')
            ON CONFLICT (scenario_id, object, source_system_id, group_value) DO UPDATE
               SET strategy = EXCLUDED.strategy, params = EXCLUDED.params, basis = EXCLUDED.basis
             WHERE key_mapping_rules.status = 'proposed' AND key_mapping_rules.proposed_by_label = 'system'"""),
                        {"t": str(tenant_id), "s": scenario_id, "o": obj, "y": sysid, "g": p["group_value"],
                         "st": p["strategy"], "p": _j(p["params"]), "b": _j(p["basis"])})
    return exhausted


def execute(session, tenant_id: str, run_id: str) -> dict:
    """Runs one queued forecast in a worker. Failures are written to the run row, never raised past it."""
    from api.config import settings

    if not settings.key_forecast:
        return {"status": "disabled"}
    run = _run_row(session, tenant_id, run_id)
    if run.status == "done":
        return {"status": "done", "run_id": str(run.id)}
    scen = _get_row(session, tenant_id, str(run.scenario_id))
    session.execute(text("UPDATE key_forecast_runs SET status = 'running', error = NULL WHERE id = CAST(:i AS uuid)"), {"i": str(run.id)})
    session.commit()
    work = tempfile.mkdtemp(prefix="keymaps-")
    try:
        result = _execute(session, tenant_id, run, scen, work)
        session.execute(text("""
            UPDATE key_forecast_runs SET status = 'done', summary = CAST(:s AS jsonb), ranges = CAST(:r AS jsonb),
                   segments = CAST(:g AS jsonb), coverage = CAST(:c AS jsonb), result_prefix = :p, result_sha256 = :h,
                   finished_at = now() WHERE id = CAST(:i AS uuid)"""),
                        {"i": str(run.id), "s": _j(result["summary"]), "r": _j(result["ranges"]), "g": _j(result["segments"]),
                         "c": _j(result["coverage"]), "p": prefix_of(tenant_id, str(run.id)), "h": result["sha256"]})
        session.execute(text("UPDATE key_merge_scenarios SET status = CASE WHEN status = 'draft' THEN 'forecast' ELSE status END, "
                             "updated_at = now() WHERE id = CAST(:i AS uuid)"), {"i": str(scen.id)})
        _prune(session, tenant_id, str(scen.id))
        _audit(session, tenant_id, None, "key_forecast.run", "key_forecast_run", str(run.id),
               {"scenario": str(scen.id), "sha256": result["sha256"], "objects": list(result["summary"])})
        session.commit()
        return {"status": "done", "run_id": str(run.id), "result_sha256": result["sha256"]}
    except Exception as e:
        session.rollback()
        logger.exception("key forecast run %s failed", run_id)
        msg = e.message if isinstance(e, KeyForecastError) else "The forecast could not be completed. See the worker log."
        session.execute(text("UPDATE key_forecast_runs SET status = 'failed', error = :e, finished_at = now() "
                             "WHERE id = CAST(:i AS uuid)"), {"e": msg, "i": str(run.id)})
        session.commit()
        return {"status": "failed", "run_id": str(run.id), "error": msg}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _prune(session, tenant_id: str, scenario_id: str) -> None:
    for rid, prefix in session.execute(text(
            "SELECT id::text, result_prefix FROM key_forecast_runs WHERE tenant_id = CAST(:t AS uuid) AND scenario_id = CAST(:s AS uuid) "
            "ORDER BY created_at DESC OFFSET :k"), {"t": str(tenant_id), "s": scenario_id, "k": KEEP_RUNS}).fetchall():
        _remove_prefix(prefix)
        session.execute(text("DELETE FROM key_forecast_runs WHERE id = CAST(:i AS uuid)"), {"i": rid})


def _config_tables(ko: KeyObject) -> list[str]:
    return ["NRIV", ko.range_table, "T001W", "T001K"]


def _merge_segment_files(con, work: str) -> list[str]:
    """One ``segments.<TABLE>.parquet`` per table from the per-source parts."""
    parts = os.path.join(work, "parts")
    if not os.path.isdir(parts):
        return []
    out = []
    for table in sorted({p.split(".")[0] for p in os.listdir(parts)}):
        names = sorted(os.path.join(parts, p) for p in os.listdir(parts) if p.startswith(table + "."))
        dest = os.path.join(work, f"segments.{table}.parquet")
        con.execute(f"COPY (SELECT * FROM read_parquet(?) ORDER BY ALL) TO '{dest.replace(chr(39), chr(39) * 2)}' "
                    f"(FORMAT PARQUET, ROW_GROUP_SIZE {ROW_GROUP})", [names])
        out.append(dest)
    return out


def _merge_ranges(obj: str, collected: list[tuple["Collected", Side, TargetConfig]]) -> list[dict]:
    """One entry per target interval; ``incoming`` adds up over the source systems."""
    merged: dict[tuple, dict] = {}
    for c, _src, _scfg in collected:
        for iv in c.ranges["intervals"]:
            k = (iv["NRRANGENR"], iv["EXTERNIND"], iv["FROMNUMBER"], iv["TONUMBER"])
            if k not in merged:
                merged[k] = {**iv, "incoming": 0}
            merged[k]["incoming"] += iv["incoming"]
    for iv in merged.values():
        left, rate = iv["left"], iv["rate"]
        iv["left_after"] = None if left is None else left - iv["incoming"]
        iv["months_left_after"] = round(iv["left_after"] / rate, 1) if iv["left_after"] is not None and rate else None
        iv["object"] = obj
    return list(merged.values())


def _execute(session, tenant_id: str, run: Any, scen: Any, work: str) -> dict:
    from api.config import settings
    from api.services import columnar

    inputs = run.inputs or {}
    target_spec, older_spec = inputs["target"], inputs.get("older_target")
    kind = scen.kind
    range_obj = _range_objects(session, tenant_id)
    summary: dict[str, Any] = {}
    ranges_all: list[dict] = []
    segments: dict[str, Any] = {"objects": {}}
    coverage: dict[str, Any] = {"tables_missing": [], "ranges_unresolved": [], "identity_fields_missing": [],
                                "range_exhausted": [], "nriv_not_read": [], "fuzzy_not_scored": 0, "fuzzy_unavailable": 0}
    files: list[str] = []
    with columnar.connect() as con:
        for obj in scen.objects:
            ko = KEY_OBJECTS[obj]
            width = key_width(ko)
            tables = [ko.table, *(["MAKT"] if obj == "material" else []), *ko.segments]
            tgt, miss_t = _open_side(con, session, tenant_id, target_spec, f"t_{obj}", tables)
            if ko.table in miss_t:
                coverage["tables_missing"].append({"system_id": tgt.system_id, "table": ko.table, "object": obj})
                summary[obj] = {"skipped": "tables_missing"}
                continue
            older = None
            if older_spec:
                o, _m = _open_side(con, session, tenant_id, older_spec, f"o_{obj}", [ko.table])
                older = o if ko.table in o.views else None
            cfg = range_config(ko, _config_rows(session, tenant_id, tgt.system_id, _config_tables(ko)), range_obj[obj])
            if not cfg.nriv_read or not cfg.intervals:
                coverage["nriv_not_read"].append({"system_id": tgt.system_id, "object": obj, "range_object": range_obj[obj]})
            collected: list[tuple[Collected, Side, TargetConfig]] = []
            outs: dict[str, str] = {}
            skipped_same = False
            for si, (spec, srow) in enumerate(zip(inputs["sources"], scen.sources)):
                src, miss_s = _open_side(con, session, tenant_id, spec, f"s{si}_{obj}", tables, srow.get("org") or None)
                if ko.table in miss_s:
                    coverage["tables_missing"].append({"system_id": src.system_id, "table": ko.table, "object": obj})
                    continue
                c = None
                if src.system_id == tgt.system_id:
                    skipped_same = True  # numbers cannot collide inside one client
                else:
                    c = classify_source(con, ko, tgt, src, tag=f"{obj}{si}", width=width, cfg=cfg,
                                        group_map=_group_map(session, tenant_id, ko, src.system_id, tgt.system_id),
                                        older=older, headroom=settings.key_forecast_headroom,
                                        evidence_fn=_evidence_fn(session, tenant_id, ko, tgt.system_id, width),
                                        fuzzy_fn=_fuzzy_fn(session, tenant_id, ko, width) if settings.key_fuzzy else None,
                                        fuzzy_cap=settings.key_fuzzy_max_pairs)
                    scfg = range_config(ko, _config_rows(session, tenant_id, src.system_id, ["NRIV"]), range_obj[obj])
                    collected.append((c, src, scfg))
                    coverage["fuzzy_not_scored"] += c.coverage["fuzzy_not_scored"]
                    coverage["fuzzy_unavailable"] += c.coverage["fuzzy_unavailable"]
                    coverage["identity_fields_missing"] += [{"object": obj, "field": f, "system_id": src.system_id}
                                                            for f in c.coverage["identity_fields_missing"]]
                    coverage["ranges_unresolved"] += [{"object": obj, "system_id": src.system_id, "group_value": g}
                                                      for g in c.coverage["ranges_unresolved"]]
                    coverage["range_exhausted"] += _upsert_proposals(session, tenant_id, str(scen.id), obj, src.system_id, c.proposals)
                    rules = _effective_rules(session, tenant_id, str(scen.id), obj, ("proposed", "confirmed")).get(src.system_id, {})
                    outs[src.system_id] = apply_rules_sql(con, c, ko, _per_group(c, rules), c.tag)
                if ko.segments and kind in KINDS:
                    km = None
                    if c is not None:
                        km = f"km_{obj}{si}"
                        con.execute(f"CREATE OR REPLACE TEMP VIEW {km} AS SELECT k, COALESCE(proposed_target_key, k) AS tk FROM {outs[src.system_id]}")
                    segments["objects"][f"{obj}:{src.system_id}"] = compare_segments(
                        con, ko, tgt, src, kind=kind, target_org=scen.target_org, width=width, out_dir=work,
                        tag=f"{obj}{si}", key_map=km,
                        valuation=_valuation(session, tenant_id, src, tgt, scen, obj) if kind == "plant" else None)
            if not collected:
                summary[obj] = {"skipped": "same_system" if skipped_same else "tables_missing"}
                continue
            obj_summary: dict[str, Any] = {"keys": 0, "free": 0, "same_object": 0, "different_object": 0, "duplicate_of": 0,
                                           "range_state": {k: 0 for k in RANGE_STATES}, "base_unit_differs": 0,
                                           "needs_decision": 0, "per_system": {}}
            for c, _src, _scfg in collected:
                for k in ("keys", "free", "same_object", "different_object", "duplicate_of", "base_unit_differs"):
                    obj_summary[k] += c.counts[k]
                for k, v in c.counts["range_state"].items():
                    obj_summary["range_state"][k] += v
                obj_summary["per_system"][c.system_id] = c.counts
            path = os.path.join(work, f"{obj}.parquet")
            write_collisions(con, ko, [(outs[c.system_id], c.system_id) for c, _s, _c in collected], path)
            files.append(path)
            obj_summary["needs_decision"] = con.execute("SELECT count(*) FROM read_parquet(?) WHERE needs_decision", [path]).fetchone()[0]
            _record_duplicates(session, tenant_id, str(scen.id), ko, path, con)
            obj_ranges = _merge_ranges(obj, collected)
            _with_overlaps(obj_ranges, collected, con)
            ranges_all += obj_ranges
            summary[obj] = obj_summary
        files += _merge_segment_files(con, work)
    sha = _digest(files)
    prefix = prefix_of(tenant_id, str(run.id))
    for f in files:
        _put_file(f, settings.minio_bucket_uploads, prefix + os.path.basename(f))
    return {"summary": summary, "ranges": ranges_all, "segments": segments, "coverage": coverage, "sha256": sha}


def _per_group(c: Collected, rules: dict[str, dict]) -> dict[str, dict]:
    """The effective rule of every group of a collected source: its own, else the rule for all groups ('')."""
    return {g: (rules.get(g) or rules.get("") or {}) for g in c.summary}


def plant_valuation(src_rows: dict[str, list[dict]], tgt_rows: dict[str, list[dict]], src_plants: list[str],
                    tgt_plant: str | None) -> dict:
    """Do the source plants and the target plant share a valuation area and a company code (T001W, T001K)?
    ``*_rows``: configuration rows of each system by table. Unknown plants are reported as ``known: False`` and compared."""
    def info(rows: dict[str, list[dict]], plants: list[str]) -> dict[str, tuple[str | None, str | None]]:
        bw = {str(r.get("WERKS", "")).strip(): str(r.get("BWKEY", "")).strip() for r in rows.get("T001W", [])}
        bk = {str(r.get("BWKEY", "")).strip(): str(r.get("BUKRS", "")).strip() for r in rows.get("T001K", [])}
        return {p: (bw.get(p), bk.get(bw.get(p) or "")) for p in plants}

    s, t = info(src_rows, list(src_plants)), info(tgt_rows, [tgt_plant] if tgt_plant else [])
    if not s or not t or any(v[0] is None or v[1] is None for v in [*s.values(), *t.values()]):
        return {"same": True, "known": False}
    tb = next(iter(t.values()))
    for bwkey, bukrs in s.values():
        if bukrs != tb[1]:
            return {"same": False, "known": True, "reason": "The two plants are valued in different company codes, "
                                                            "so valuation data is not compared."}
        if bwkey != tb[0]:
            return {"same": False, "known": True, "reason": "The two plants have different valuation areas, "
                                                            "so valuation data is not compared."}
    return {"same": True, "known": True}


def _valuation(session, tenant_id: str, src: Side, tgt: Side, scen: Any, obj: str) -> dict:
    if obj != "material":
        return {"same": True}
    return plant_valuation(_config_rows(session, tenant_id, src.system_id, ["T001W", "T001K"]),
                           _config_rows(session, tenant_id, tgt.system_id, ["T001W", "T001K"]), list(src.org or []),
                           scen.target_org)


def _record_duplicates(session, tenant_id: str, scenario_id: str, ko: KeyObject, path: str, con) -> None:
    """One proposed map_to_existing override per same object held under another number."""
    from api.services import columnar

    key_col = f"{ko.table}.{ko.key}"
    sql = (f"SELECT source_system_id, {_q(key_col)}, target_key FROM read_parquet(?) WHERE class = 'duplicate_of' "
           f"AND target_key IS NOT NULL")
    for batch in columnar.stream(con, sql, [path], batch_rows=2000):
        rows = [{"t": str(tenant_id), "s": scenario_id, "o": ko.object, "y": a, "k": b, "tk": c}
                for a, b, c in zip(*(batch.column(i).to_pylist() for i in range(3)))]
        if rows:
            session.execute(text("""
                INSERT INTO key_mapping_overrides (tenant_id, scenario_id, object, source_system_id, source_key, action,
                                                   target_key, origin, status)
                VALUES (CAST(:t AS uuid), CAST(:s AS uuid), :o, CAST(:y AS uuid), :k, 'map_to_existing', :tk, 'forecast',
                        'proposed') ON CONFLICT (scenario_id, object, source_system_id, source_key) DO NOTHING"""), rows)


def _with_overlaps(obj_ranges: list[dict], collected: list, con) -> None:
    """Per target interval, the source intervals that meet it (two systems drawing from one band)."""
    for c, _src, scfg in collected:
        for si in scfg.intervals:
            if si["from"] is None or si["to"] is None:
                continue
            hit = con.execute(f"SELECT max(kn) FROM {c.sk} WHERE kn BETWEEN ? AND ?", [si["from"], si["to"]]).fetchone()[0]
            issued = None if si["extern"] else max(si["nrlevel"] or 0, int(hit or 0))
            for t in obj_ranges:
                tf, tt = str(t.get("FROMNUMBER") or ""), str(t.get("TONUMBER") or "")
                if not (tf.isdigit() and tt.isdigit()):
                    continue
                lo, hi = max(int(tf), si["from"]), min(int(tt), si["to"])
                if lo <= hi:
                    t["overlaps"].append({"source_system_id": c.system_id, "source_range": si["nr"],
                                          "source_extern": si["extern"], "source_issued_to": issued,
                                          "target_issued_to": t.get("issued_to"), "from": lo, "to": hi})


# --- reading result files (bounded, in the API process) -------------------------------------------------------------

def _dataset(key: str):
    import pyarrow.dataset as ds

    from api.config import settings
    from api.services import columnar

    return ds.dataset(f"{settings.minio_bucket_uploads}/{key}", format="parquet", filesystem=columnar.filesystem())


def _check_object(object: str) -> KeyObject:
    ko = KEY_OBJECTS.get(object)
    if ko is None:
        raise KeyForecastError(400, f"Unknown object: {object}.")
    return ko


def collisions_page(session, tenant_id: str, run_id: str, object: str, *, cls: str | None, group: str | None,
                    needs_decision: bool | None, limit: int, after: str | None) -> dict:
    from api.services import columnar

    ko = _check_object(object)
    run = _run_row(session, tenant_id, run_id)
    if run.status != "done" or not run.result_prefix:
        raise KeyForecastError(409, "The run is not finished.")
    if cls is not None and cls not in CLASSES:
        raise KeyForecastError(400, "Unknown class.")
    limit = max(1, min(int(limit or 50), MAX_PAGE))
    key_col = f"{ko.table}.{ko.key}"
    cur: list[str | None] = list(after.split("|", 2)) if after else [None, None, None]
    if after and len(cur) != 3:
        raise KeyForecastError(400, "The cursor is not valid.")
    try:
        data = _dataset(f"{run.result_prefix}{object}.parquet")
    except (FileNotFoundError, OSError):
        return {"items": [], "next": None}
    score = "score" if "score" in data.schema.names else "CAST(NULL AS DOUBLE) AS score"  # files before Wave 6 have none
    with columnar.connect(memory_mb=columnar.API_MEMORY_MB, threads=1) as con:
        con.register("f", data)
        rows = con.execute(
            f"SELECT source_system_id, {_q(key_col)}, group_value, class, target_key, evidence, fields_compared, fields_equal, "
            f"range_state, reached_in_months, strategy, proposed_target_key, needs_decision, {score} FROM f "
            "WHERE (? IS NULL OR class = ?) AND (? IS NULL OR group_value = ?) AND (? IS NULL OR needs_decision = ?) "
            f"AND (? IS NULL OR (class, source_system_id, {_q(key_col)}) > (?, ?, ?)) "
            f"ORDER BY class, source_system_id, {_q(key_col)} LIMIT ?",
            [cls, cls, group, group, needs_decision, needs_decision, cur[0], cur[0], cur[1], cur[2], limit + 1]).fetchall()
    nxt = None
    if len(rows) > limit:
        rows = rows[:limit]
        last = rows[-1]
        nxt = f"{last[3]}|{last[0]}|{last[1]}"
    ov: dict[tuple, dict] = {}
    if rows:
        for r in session.execute(text(
                "SELECT source_system_id::text, source_key, id::text, action, target_key, origin, status, note FROM key_mapping_overrides "
                "WHERE tenant_id = CAST(:t AS uuid) AND scenario_id = CAST(:s AS uuid) AND object = :o "
                "AND source_key = ANY(CAST(:k AS text[]))"),
                {"t": str(tenant_id), "s": str(run.scenario_id), "o": object, "k": [r[1] for r in rows]}):
            ov[(r[0], r[1])] = {"id": r[2], "action": r[3], "target_key": r[4], "origin": r[5], "status": r[6], "note": r[7]}
    items = [{"source_system_id": r[0], "source_key": r[1], "group_value": r[2], "class": r[3], "target_key": r[4],
              "evidence": r[5], "fields_compared": r[6], "fields_equal": r[7], "range_state": r[8],
              "reached_in_months": r[9], "strategy": r[10], "proposed_target_key": r[11], "needs_decision": bool(r[12]),
              "score": r[13],
              "override": ov.get((r[0], r[1]))} for r in rows]
    return {"items": items, "next": nxt}


def segments_page(session, tenant_id: str, run_id: str, table: str | None, side: str | None, limit: int,
                  after: str | None) -> dict:
    from api.services import columnar

    run = _run_row(session, tenant_id, run_id)
    if run.status != "done" or not run.result_prefix:
        raise KeyForecastError(409, "The run is not finished.")
    tables = [{**t, "source_system_id": k.split(":", 1)[1], "object": k.split(":", 1)[0]}
              for k, v in ((run.segments or {}).get("objects") or {}).items() for t in v.get("tables", [])]
    items: list[dict] = []
    nxt = None
    if table:
        ko = next((o for o in KEY_OBJECTS.values() if table in o.segments), None)
        if ko is None:
            raise KeyForecastError(400, "Unknown segment table.")
        if side is not None and side not in ("both", "source", "target"):
            raise KeyForecastError(400, "Unknown side.")
        limit = max(1, min(int(limit or 50), MAX_PAGE))
        keys = [f"{table}.{k}" for k in ko.segments[table] if k != ko.org_field[table]]
        try:
            data = _dataset(f"{run.result_prefix}segments.{table}.parquet")
        except (FileNotFoundError, OSError):
            return {"tables": tables, "items": [], "next": None}
        kexpr = "concat_ws('|', source_system_id, " + ", ".join(_q(k) for k in keys) + ")"
        with columnar.connect(memory_mb=columnar.API_MEMORY_MB, threads=1) as con:
            con.register("f", data)
            rows = con.execute(
                f"SELECT source_system_id, {', '.join(_q(k) for k in keys)}, side, fields_differing, {kexpr} FROM f "
                f"WHERE (? IS NULL OR side = ?) AND (? IS NULL OR {kexpr} > ?) ORDER BY {kexpr} LIMIT ?",
                [side, side, after, after, limit + 1]).fetchall()
        if len(rows) > limit:
            rows = rows[:limit]
            nxt = rows[-1][-1]
        items = [{"source_system_id": r[0], "key": list(r[1:1 + len(keys)]), "side": r[1 + len(keys)],
                  "fields_differing": r[2 + len(keys)]} for r in rows]
    return {"tables": tables, "items": items, "next": nxt}


# --- mapping rules and overrides ----------------------------------------------------------------------------------

def _rule_out(r: Any) -> dict:
    m = r._mapping if hasattr(r, "_mapping") else r
    return {"id": str(m["id"]), "object": m["object"], "source_system_id": str(m["source_system_id"]),
            "group_value": m["group_value"], "strategy": m["strategy"], "params": m["params"] or {}, "basis": m["basis"],
            "status": m["status"], "proposed_by_label": m["proposed_by_label"], "decided_by_label": m["decided_by_label"],
            "decided_at": m["decided_at"]}


def list_rules(session, tenant_id: str, scenario_id: str) -> dict:
    _get_row(session, tenant_id, scenario_id)
    rows = session.execute(text("SELECT * FROM key_mapping_rules WHERE tenant_id = CAST(:t AS uuid) AND scenario_id = CAST(:s AS uuid) "
                                "ORDER BY object, source_system_id, group_value"), {"t": str(tenant_id), "s": _uid(scenario_id)}).fetchall()
    return {"items": [_rule_out(r) for r in rows]}


def _open_scenario(session, tenant_id: str, scenario_id: str) -> Any:
    row = _get_row(session, tenant_id, scenario_id)
    if row.status in ("agreed", "archived"):
        raise KeyForecastError(409, f"This forecast is {row.status}; its mapping can no longer change.")
    return row


def _check_scope(row: Any, obj: str, system_id: str) -> None:
    if obj not in (row.objects or []):
        raise KeyForecastError(400, "The object is not part of this forecast.")
    if str(system_id) not in {s["system_id"] for s in (row.sources or [])}:
        raise KeyForecastError(400, "The system is not a source of this forecast.")


def _check_params(strategy: str, params: dict) -> dict:
    p = dict(params or {})
    try:
        if strategy in ("offset", "external_range"):
            p["offset"] = int(p["offset"])
        if strategy in ("external_range", "renumber_internal") and p.get("range") is not None:
            p["range"] = str(p["range"])
    except (KeyError, ValueError, TypeError):
        raise KeyForecastError(400, "A shift needs a whole-number offset.")
    if strategy == "external_range" and not p.get("range"):
        raise KeyForecastError(400, "An external range needs the range number.")
    return {k: v for k, v in p.items() if k in ("offset", "range")}


def set_rule(session, tenant_id: str, scenario_id: str, body: dict, actor: "Actor") -> dict:
    row = _open_scenario(session, tenant_id, scenario_id)
    obj, sysid = body.get("object"), str(body.get("source_system_id") or "")
    _check_scope(row, str(obj), sysid)
    strategy = body.get("strategy")
    if strategy not in STRATEGIES:
        raise KeyForecastError(400, "Unknown strategy.")
    params = _check_params(strategy, body.get("params") or {})
    r = session.execute(text("""
        INSERT INTO key_mapping_rules (tenant_id, scenario_id, object, source_system_id, group_value, strategy, params,
                                       status, proposed_by_label)
        VALUES (CAST(:t AS uuid), CAST(:s AS uuid), :o, CAST(:y AS uuid), :g, :st, CAST(:p AS jsonb), 'proposed', :l)
        ON CONFLICT (scenario_id, object, source_system_id, group_value) DO UPDATE
           SET strategy = EXCLUDED.strategy, params = EXCLUDED.params, status = 'proposed',
               proposed_by_label = EXCLUDED.proposed_by_label, decided_by = NULL, decided_by_label = NULL, decided_at = NULL
        RETURNING *"""), {"t": str(tenant_id), "s": str(row.id), "o": obj, "y": sysid, "g": str(body.get("group_value") or ""),
                          "st": strategy, "p": _j(params), "l": _label(actor) or "unknown"}).first()
    _audit(session, tenant_id, actor, "key_forecast.rule_set", "key_mapping_rule", str(r.id),
           {"object": obj, "group": r.group_value, "strategy": strategy, "params": params})
    return _rule_out(r)


def _decide(session, tenant_id: str, table: str, ids: list[str], decision: str, actor: "Actor", proposer_col: str,
            confirm_word: str) -> dict:
    if decision not in (confirm_word, "reject"):
        raise KeyForecastError(400, f"The decision must be {confirm_word} or reject.")
    updated, skipped = 0, []
    status = "confirmed" if decision == confirm_word else "rejected"
    for i in ids:
        try:
            i = str(uuid.UUID(str(i)))
        except ValueError:
            skipped.append({"id": str(i), "reason": "not_found"})
            continue
        r = session.execute(text(f"SELECT t.status, t.{proposer_col} AS proposer, s.status AS scen FROM {table} t "
                                 f"JOIN key_merge_scenarios s ON s.id = t.scenario_id WHERE t.id = CAST(:i AS uuid) "
                                 f"AND t.tenant_id = CAST(:t AS uuid)"), {"i": i, "t": str(tenant_id)}).first()
        if r is None:
            skipped.append({"id": i, "reason": "not_found"})
        elif r.scen in ("agreed", "archived"):
            skipped.append({"id": i, "reason": r.scen})
        elif r.status != "proposed":
            skipped.append({"id": i, "reason": "not_proposed"})
        elif status == "confirmed" and r.proposer and r.proposer != "system" and r.proposer == _label(actor):
            skipped.append({"id": i, "reason": "own_proposal"})
        else:
            session.execute(text(f"UPDATE {table} SET status = :s, decided_by = CAST(:u AS uuid), decided_by_label = :l, "
                                 f"decided_at = now() WHERE id = CAST(:i AS uuid)"),
                            {"s": status, "u": getattr(actor, "user_id", None), "l": _label(actor), "i": i})
            updated += 1
    if updated:
        _audit(session, tenant_id, actor, f"key_forecast.{table}_decided", table, ids[0], {"decision": decision, "updated": updated})
    return {"updated": updated, "skipped": skipped}


def decide_rules(session, tenant_id: str, ids: list[str], decision: str, actor: "Actor") -> dict:
    """``confirm`` or ``reject``. The proposer cannot confirm their own rule; a proposal of the system can be
    confirmed by anyone who may approve."""
    return _decide(session, tenant_id, "key_mapping_rules", ids, decision, actor, "proposed_by_label", "confirm")


def _override_out(r: Any) -> dict:
    m = r._mapping if hasattr(r, "_mapping") else r
    proposed = m["status"] == "proposed"
    return {"id": str(m["id"]), "object": m["object"], "source_system_id": str(m["source_system_id"]),
            "source_key": m["source_key"], "action": m["action"], "target_key": m["target_key"], "origin": m["origin"],
            "merge_event_id": str(m["merge_event_id"]) if m["merge_event_id"] else None, "status": m["status"],
            "note": m["note"], "proposed_by_label": m["proposed_by"],
            "decided_by_label": None if proposed else m["decided_by_label"], "decided_at": None if proposed else m["decided_at"]}


def list_overrides(session, tenant_id: str, scenario_id: str, *, object: str | None, status: str | None, limit: int,
                   after: str | None) -> dict:
    row = _get_row(session, tenant_id, scenario_id)
    limit = max(1, min(int(limit or 50), MAX_PAGE))
    rows = session.execute(text(
        "SELECT * FROM key_mapping_overrides WHERE tenant_id = CAST(:t AS uuid) AND scenario_id = CAST(:s AS uuid) "
        "AND (CAST(:o AS text) IS NULL OR object = :o) AND (CAST(:st AS text) IS NULL OR status = :st) "
        "AND (CAST(:a AS text) IS NULL OR id > CAST(:a AS uuid)) ORDER BY id LIMIT :l"),
        {"t": str(tenant_id), "s": str(row.id), "o": object, "st": status, "a": after, "l": limit + 1}).fetchall()
    nxt = str(rows[limit - 1].id) if len(rows) > limit else None
    return {"items": [_override_out(r) for r in rows[:limit]], "next": nxt}


def set_override(session, tenant_id: str, scenario_id: str, body: dict, actor: "Actor") -> dict:
    """A per-record exception. The proposer is kept in ``proposed_by`` (migration 214); a decision fills ``decided_by``."""
    row = _open_scenario(session, tenant_id, scenario_id)
    obj, sysid = body.get("object"), str(body.get("source_system_id") or "")
    _check_scope(row, str(obj), sysid)
    action, key = body.get("action"), str(body.get("source_key") or "").strip()
    if action not in OVERRIDE_ACTIONS:
        raise KeyForecastError(400, "Unknown action.")
    if not key:
        raise KeyForecastError(400, "A source key is needed.")
    tk = str(body.get("target_key") or "").strip() or None
    if action in ("map_to_existing", "new_number") and not tk:
        raise KeyForecastError(400, "This action needs the target number.")
    if action not in ("map_to_existing", "new_number"):
        tk = None
    r = session.execute(text("""
        INSERT INTO key_mapping_overrides (tenant_id, scenario_id, object, source_system_id, source_key, action, target_key,
                                           origin, status, note, proposed_by)
        VALUES (CAST(:t AS uuid), CAST(:s AS uuid), :o, CAST(:y AS uuid), :k, :a, :tk, 'steward', 'proposed', :n, :l)
        ON CONFLICT (scenario_id, object, source_system_id, source_key) DO UPDATE
           SET action = EXCLUDED.action, target_key = EXCLUDED.target_key, origin = 'steward', status = 'proposed',
               note = EXCLUDED.note, merge_event_id = NULL, proposed_by = EXCLUDED.proposed_by,
               decided_by = NULL, decided_by_label = NULL, decided_at = NULL
        RETURNING *"""), {"t": str(tenant_id), "s": str(row.id), "o": obj, "y": sysid, "k": key, "a": action, "tk": tk,
                          "n": body.get("note"), "l": _label(actor) or "unknown"}).first()
    _audit(session, tenant_id, actor, "key_forecast.override_set", "key_mapping_override", str(r.id),
           {"object": obj, "action": action})
    return _override_out(r)


def decide_overrides(session, tenant_id: str, ids: list[str], decision: str, actor: "Actor") -> dict:
    """``confirm`` or ``reject``; the person who proposed an exception cannot confirm it. A forecast's own proposal
    (``origin = 'forecast'``) can be confirmed by anyone who may approve."""
    if decision not in ("confirm", "reject"):
        raise KeyForecastError(400, "The decision must be confirm or reject.")
    updated, skipped = 0, []
    for i in ids:
        try:
            i = str(uuid.UUID(str(i)))
        except ValueError:
            skipped.append({"id": str(i), "reason": "not_found"})
            continue
        r = session.execute(text("SELECT o.status, o.origin, o.proposed_by AS proposer, s.status AS scen FROM key_mapping_overrides o "
                                 "JOIN key_merge_scenarios s ON s.id = o.scenario_id WHERE o.id = CAST(:i AS uuid) "
                                 "AND o.tenant_id = CAST(:t AS uuid)"), {"i": i, "t": str(tenant_id)}).first()
        if r is None:
            skipped.append({"id": i, "reason": "not_found"})
        elif r.scen in ("agreed", "archived"):
            skipped.append({"id": i, "reason": r.scen})
        elif r.status != "proposed":
            skipped.append({"id": i, "reason": "not_proposed"})
        elif decision == "confirm" and r.origin == "steward" and r.proposer and r.proposer == _label(actor):
            skipped.append({"id": i, "reason": "own_proposal"})
        else:
            session.execute(text("UPDATE key_mapping_overrides SET status = :s, decided_by = CAST(:u AS uuid), "
                                 "decided_by_label = :l, decided_at = now() WHERE id = CAST(:i AS uuid)"),
                            {"s": "confirmed" if decision == "confirm" else "rejected", "u": getattr(actor, "user_id", None),
                             "l": _label(actor), "i": i})
            updated += 1
    if updated:
        _audit(session, tenant_id, actor, "key_forecast.overrides_decided", "key_mapping_override", ids[0],
               {"decision": decision, "updated": updated})
    return {"updated": updated, "skipped": skipped}


# --- the mapping --------------------------------------------------------------------------------------------------

def materialise(session, tenant_id: str, scenario_id: str, memory_mb: int | None = None) -> dict:
    """Applies the confirmed rules and confirmed overrides to the newest run and writes ``mapping.<object>.parquet``
    beside its result files. An override wins over the rule of its group; a same object keeps its number."""
    import pyarrow as pa

    from api.config import settings
    from api.services import columnar

    scen = _get_row(session, tenant_id, scenario_id)
    run = _newest_done_run(session, tenant_id, str(scen.id))
    work = tempfile.mkdtemp(prefix="keymap-")
    counts: dict[str, int] = {}
    try:
        with columnar.connect(memory_mb=memory_mb) as con:
            for obj in scen.objects:
                ko = KEY_OBJECTS[obj]
                key_col = f"{ko.table}.{ko.key}"
                try:
                    con.register("c", _dataset(f"{run.result_prefix}{obj}.parquet"))
                except (FileNotFoundError, OSError):
                    continue
                rules = _effective_rules(session, tenant_id, str(scen.id), obj, ("confirmed",))
                rr = [(sy, g, r["strategy"], int((r["params"] or {}).get("offset", 0)))
                      for sy, by in rules.items() for g, r in by.items()]
                con.register("rl", pa.table({"sys": pa.array([x[0] for x in rr], pa.string()), "g": pa.array([x[1] for x in rr], pa.string()),
                                             "strategy": pa.array([x[2] for x in rr], pa.string()),
                                             "off": pa.array([x[3] for x in rr], pa.int64())}))
                ovr = session.execute(text(
                    "SELECT source_system_id::text, source_key, action, target_key FROM key_mapping_overrides "
                    "WHERE tenant_id = CAST(:t AS uuid) AND scenario_id = CAST(:s AS uuid) AND object = :o AND status = 'confirmed'"),
                    {"t": str(tenant_id), "s": str(scen.id), "o": obj}).fetchall()
                con.register("ov", pa.table({"sys": pa.array([o[0] for o in ovr], pa.string()), "k": pa.array([o[1] for o in ovr], pa.string()),
                                             "action": pa.array([o[2] for o in ovr], pa.string()),
                                             "tk": pa.array([o[3] for o in ovr], pa.string())}))
                L = key_width(ko)
                key = _q(key_col)
                kn = f"TRY_CAST(CASE WHEN regexp_matches(c.{key}, '^[0-9]{{1,36}}$') THEN c.{key} END AS HUGEINT)"
                shifted = (f"CASE WHEN COALESCE(r.strategy, r0.strategy) IN ('offset', 'external_range') AND {kn} IS NOT NULL "
                           f"AND {kn} + COALESCE(r.off, r0.off) >= 0 AND length(CAST({kn} + COALESCE(r.off, r0.off) AS VARCHAR)) <= {L} "
                           f"THEN lpad(CAST({kn} + COALESCE(r.off, r0.off) AS VARCHAR), CAST(length(c.{key}) AS INTEGER), '0') END")
                dest = os.path.join(work, f"mapping.{obj}.parquet")
                sql = (f"SELECT c.{key} AS {key}, c.source_system_id, "
                       f"CASE WHEN o.action IN ('map_to_existing', 'new_number') THEN o.tk WHEN o.action = 'keep' THEN c.{key} "
                       f"WHEN o.action = 'exclude' THEN NULL WHEN c.class = 'same_object' THEN c.{key} "
                       f"WHEN COALESCE(r.strategy, r0.strategy) = 'keep' THEN c.{key} ELSE {shifted} END AS target_key, "
                       f"CASE WHEN o.action IS NOT NULL THEN 'override:' || o.action WHEN c.class = 'same_object' THEN 'same_object' "
                       f"WHEN COALESCE(r.strategy, r0.strategy) IS NOT NULL THEN 'rule:' || COALESCE(r.strategy, r0.strategy) "
                       f"ELSE 'none' END AS basis FROM c LEFT JOIN ov o ON o.sys = c.source_system_id AND o.k = c.{key} "
                       f"LEFT JOIN rl r ON r.sys = c.source_system_id AND r.g = c.group_value "
                       f"LEFT JOIN rl r0 ON r0.sys = c.source_system_id AND r0.g = '' ORDER BY c.source_system_id, c.{key}")
                counts[obj] = int(con.execute(f"COPY ({sql}) TO '{dest.replace(chr(39), chr(39) * 2)}' "
                                              f"(FORMAT PARQUET, ROW_GROUP_SIZE {ROW_GROUP})").fetchone()[0])
                _put_file(dest, settings.minio_bucket_uploads, f"{run.result_prefix}mapping.{obj}.parquet")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return {"objects": counts, "run_id": str(run.id)}


def validate(session, tenant_id: str, scenario_id: str, memory_mb: int | None = None) -> dict:
    """Violations of the mapping built from the confirmed rules and overrides. Empty means safe."""
    import pyarrow as pa

    from api.services import columnar

    scen = _get_row(session, tenant_id, scenario_id)
    built = materialise(session, tenant_id, str(scen.id), memory_mb)
    run = _newest_done_run(session, tenant_id, str(scen.id))
    target = (run.inputs or {})["target"]
    viol: dict[str, dict] = {}

    def add(code: str, n: int, examples: list[str]) -> None:
        if n:
            v = viol.setdefault(code, {"code": code, "count": 0, "examples": []})
            v["count"] += int(n)
            v["examples"] += [e for e in examples if e not in v["examples"]][: max(0, 20 - len(v["examples"]))]

    with columnar.connect(memory_mb=memory_mb) as con:
        for obj in built["objects"]:
            ko = KEY_OBJECTS[obj]
            key_col = f"{ko.table}.{ko.key}"
            key = _q(key_col)
            width = key_width(ko)
            con.register("m", _dataset(f"{run.result_prefix}mapping.{obj}.parquet"))
            con.register("c", _dataset(f"{run.result_prefix}{obj}.parquet"))
            tag = f"{obj}"
            con.execute("CREATE OR REPLACE TEMP TABLE mm AS SELECT * FROM m")
            existing_ok = "basis NOT IN ('same_object', 'override:map_to_existing')"
            # two sources to one target
            r = con.execute(f"SELECT target_key, count(*) FROM mm WHERE target_key IS NOT NULL GROUP BY target_key "
                            f"HAVING count(*) > 1 AND count(*) FILTER (WHERE {existing_ok}) > 0 LIMIT 20").fetchall()
            n = con.execute(f"SELECT count(*) FROM (SELECT target_key FROM mm WHERE target_key IS NOT NULL GROUP BY target_key "
                            f"HAVING count(*) > 1 AND count(*) FILTER (WHERE {existing_ok}) > 0)").fetchone()[0]
            add("two_sources_one_target", n, [f"{obj}:{x[0]}" for x in r])
            # a target key that already exists in the target
            try:
                from api.services.columnar import table_view

                tv = table_view(con, session, tenant_id, target["version_id"], ko.table, view=f"vt_{tag}")
                con.execute(f"CREATE OR REPLACE TEMP TABLE tk AS SELECT DISTINCT {_nk(_q(key_col), width)} AS k FROM {tv}")
                r = con.execute(f"SELECT m.target_key FROM mm m JOIN tk ON tk.k = m.target_key WHERE m.target_key IS NOT NULL "
                                f"AND {existing_ok.replace('basis', 'm.basis')} LIMIT 20").fetchall()
                n = con.execute(f"SELECT count(*) FROM mm m JOIN tk ON tk.k = m.target_key WHERE m.target_key IS NOT NULL "
                                f"AND {existing_ok.replace('basis', 'm.basis')}").fetchone()[0]
                add("target_exists", n, [f"{obj}:{x[0]}" for x in r])
            except LookupError:
                pass
            # too long
            n = con.execute("SELECT count(*) FROM mm WHERE target_key IS NULL AND basis IN ('rule:offset', 'rule:external_range')").fetchone()[0]
            ex = con.execute(f"SELECT {key} FROM mm WHERE target_key IS NULL AND basis IN ('rule:offset', 'rule:external_range') LIMIT 20").fetchall()
            add("key_too_long", n, [f"{obj}:{x[0]}" for x in ex])
            n2 = con.execute(f"SELECT count(*) FROM mm WHERE length(target_key) > {width}").fetchone()[0]
            add("key_too_long", n2, [])
            # inside an internal interval above issued_to
            ahead = [(int(r_["issued_to"]) + 1, int(r_["TONUMBER"])) for r_ in (run.ranges or [])
                     if r_.get("object") == obj and r_.get("EXTERNIND") == "" and r_.get("issued_to") is not None
                     and str(r_.get("TONUMBER") or "").isdigit()]
            if ahead:
                from decimal import Decimal

                con.register("ah", pa.table({"lo": pa.array([Decimal(a) for a, _ in ahead], pa.decimal128(38, 0)),
                                             "hi": pa.array([Decimal(b) for _, b in ahead], pa.decimal128(38, 0))}))
                q = ("FROM mm JOIN ah ON TRY_CAST(CASE WHEN regexp_matches(mm.target_key, '^[0-9]{1,36}$') THEN mm.target_key END AS HUGEINT) "
                     "BETWEEN CAST(ah.lo AS HUGEINT) AND CAST(ah.hi AS HUGEINT) WHERE mm.basis NOT IN ('same_object', 'override:map_to_existing')")
                add("target_in_internal_ahead", con.execute(f"SELECT count(*) {q}").fetchone()[0],
                    [f"{obj}:{x[0]}" for x in con.execute(f"SELECT mm.target_key {q} LIMIT 20").fetchall()])
            # a record a person must decide, with no confirmed override
            ovr = session.execute(text("SELECT source_system_id::text, source_key FROM key_mapping_overrides WHERE tenant_id = CAST(:t AS uuid) "
                                       "AND scenario_id = CAST(:s AS uuid) AND object = :o AND status = 'confirmed'"),
                                  {"t": str(tenant_id), "s": str(scen.id), "o": obj}).fetchall()
            con.register("cov", pa.table({"sys": pa.array([o[0] for o in ovr], pa.string()), "k": pa.array([o[1] for o in ovr], pa.string())}))
            q = (f"FROM c LEFT JOIN cov ON cov.sys = c.source_system_id AND cov.k = c.{key} WHERE c.needs_decision AND cov.k IS NULL")
            add("decision_missing", con.execute(f"SELECT count(*) {q}").fetchone()[0],
                [f"{obj}:{x[0]}" for x in con.execute(f"SELECT c.{key} {q} ORDER BY c.{key} LIMIT 20").fetchall()])
            # a group with no confirmed rule
            q = "FROM (SELECT DISTINCT c.source_system_id, c.group_value FROM c JOIN mm ON mm.basis = 'none' AND mm.source_system_id = c.source_system_id " \
                f"AND mm.{key} = c.{key})"
            add("group_without_rule", con.execute(f"SELECT count(*) {q}").fetchone()[0],
                [f"{obj}:{x[0]}:{x[1] or '(all)'}" for x in con.execute(f"SELECT * {q} ORDER BY 1, 2 LIMIT 20").fetchall()])
    vs = sorted(viol.values(), key=lambda v: v["code"])
    return {"ok": not vs, "violations": vs}


def agree(session, tenant_id: str, scenario_id: str, actor: "Actor") -> dict:
    """Refuses while ``validate`` finds anything; then sets the forecast to agreed and gives each confirmed
    ``map_to_existing`` exception to ``transfer_value_mappings``, so system comparison matches those records at once."""
    scen = _get_row(session, tenant_id, scenario_id)
    if scen.status == "agreed":
        raise KeyForecastError(409, "This forecast is already agreed.")
    if scen.status == "archived":
        raise KeyForecastError(409, "This forecast is archived.")
    from api.services import columnar

    result = validate(session, tenant_id, str(scen.id), columnar.API_MEMORY_MB)
    if not result["ok"]:
        raise KeyForecastError(409, "The mapping has open violations.", result["violations"])
    published = 0
    for obj, sysid, key, tk, by in session.execute(text(
            "SELECT object, source_system_id::text, source_key, target_key, decided_by FROM key_mapping_overrides "
            "WHERE tenant_id = CAST(:t AS uuid) AND scenario_id = CAST(:s AS uuid) AND status = 'confirmed' "
            "AND action = 'map_to_existing' AND target_key IS NOT NULL"), {"t": str(tenant_id), "s": str(scen.id)}).fetchall():
        ko = KEY_OBJECTS[obj]
        session.execute(text("""
            INSERT INTO transfer_value_mappings (tenant_id, module, target_field, source_value, target_value, note, updated_by,
                   source_system_id, target_system_id, status, decided_by, decided_at)
            VALUES (CAST(:t AS uuid), :m, :f, :sv, :tv, :n, CAST(:u AS uuid), CAST(:ss AS uuid), CAST(:ts AS uuid), 'confirmed',
                    CAST(:d AS uuid), now())
            ON CONFLICT ON CONSTRAINT uq_transfer_value_mappings_scope DO UPDATE
               SET target_value = EXCLUDED.target_value, status = 'confirmed', note = EXCLUDED.note,
                   decided_by = EXCLUDED.decided_by, decided_at = now(), updated_at = now()"""),
                        {"t": str(tenant_id), "m": ko.domain, "f": f"{ko.table}.{ko.key}", "sv": key, "tv": tk,
                         "n": f"Key forecast: {scen.name}", "u": getattr(actor, "user_id", None), "ss": sysid,
                         "ts": str(scen.target_system_id), "d": getattr(actor, "user_id", None)})
        published += 1
    session.execute(text("UPDATE key_merge_scenarios SET status = 'agreed', agreed_by = CAST(:u AS uuid), agreed_by_label = :l, "
                         "agreed_at = now(), updated_at = now() WHERE id = CAST(:i AS uuid)"),
                    {"u": getattr(actor, "user_id", None), "l": _label(actor), "i": str(scen.id)})
    _audit(session, tenant_id, actor, "key_forecast.agreed", "key_merge_scenario", str(scen.id),
           {"name": scen.name, "exceptions_published": published})
    return get_scenario(session, tenant_id, str(scen.id))


def open_mapping(session, tenant_id: str, scenario_id: str, object: str, fmt: str) -> Iterator[bytes]:
    """The mapping of one object as a stream: ``csv`` or ``parquet``. Built from the confirmed mapping first."""
    from api.services import columnar

    if fmt not in ("csv", "parquet"):
        raise KeyForecastError(400, "The format must be csv or parquet.")
    ko = _check_object(object)
    scen = _get_row(session, tenant_id, scenario_id)
    if object not in (scen.objects or []):
        raise KeyForecastError(400, "The object is not part of this forecast.")
    built = materialise(session, tenant_id, str(scen.id), columnar.API_MEMORY_MB)
    if object not in built["objects"]:
        raise KeyForecastError(404, "No mapping for this object. Run the forecast first.")
    key = f"{_newest_done_run(session, tenant_id, str(scen.id)).result_prefix}mapping.{object}.parquet"
    return _stream_file(key, fmt, f"{ko.table}.{ko.key}")


def _stream_file(key: str, fmt: str, key_col: str) -> Iterator[bytes]:
    from api.config import settings
    from api.services import columnar

    if fmt == "parquet":
        with columnar.filesystem().open_input_stream(f"{settings.minio_bucket_uploads}/{key}") as f:
            while chunk := f.read(1 << 20):
                yield chunk
        return
    head = [key_col, "source_system_id", "target_key", "basis"]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(head)
    yield buf.getvalue().encode()
    with columnar.connect(memory_mb=columnar.API_MEMORY_MB, threads=1) as con:
        con.register("f", _dataset(key))
        for batch in columnar.stream(con, f"SELECT {_q(key_col)}, source_system_id, target_key, basis FROM f", batch_rows=20_000):
            buf = io.StringIO()
            w = csv.writer(buf)
            for row in zip(*(batch.column(i).to_pylist() for i in range(4))):
                # a key starting with = + - @ would run as a formula in a spreadsheet: SAP keys never do, but guard it
                w.writerow([("'" + str(v) if isinstance(v, str) and v[:1] in "=+-@" else ("" if v is None else v)) for v in row])
            yield buf.getvalue().encode()


# --- the agreed mapping applied elsewhere (W6 spec 4) --------------------------------------------------------------

def read_mapping(data: Any, key_col: str, source_system_id: str, max_rows: int) -> tuple[dict[str, str], dict]:
    """The keys a ``mapping.<object>.parquet`` dataset changes for one source system: ``({source key: target key}, info)``.

    Only rows whose target key differs from the source key and is not null (an excluded record has none) are read, and
    only the two columns, after the matching rows are counted: over ``max_rows`` nothing is read and ``info["reason"]``
    is ``too_large``. ``info["awaiting_numbers"]`` counts the records of a renumbered group, which have no target key
    until SAP issues one.
    # ponytail: a Python dict, one entry per changed key (about 100 bytes each, so 2,000,000 is about 200 MB). Above
    # that, join the file in DuckDB instead of loading it, which is the upgrade this ceiling stands for."""
    import pyarrow.compute as pc

    mine = pc.field("source_system_id") == source_system_id
    info: dict[str, Any] = {"mapped": 0, "applied": False, "reason": None,
                            "awaiting_numbers": data.count_rows(filter=mine & (pc.field("basis") == "rule:renumber_internal")
                                                                & pc.field("target_key").is_null())}
    flt = mine & pc.field("target_key").is_valid() & (pc.field(key_col) != pc.field("target_key"))
    info["mapped"] = int(data.count_rows(filter=flt))
    if info["mapped"] > max_rows:
        info["reason"] = "too_large"
        return {}, info
    t = data.to_table(columns=[key_col, "target_key"], filter=flt)
    info["applied"] = True
    return dict(zip(t.column(0).to_pylist(), t.column(1).to_pylist())), info


def _agreed_scenario(session, tenant_id: str, ko: KeyObject, source_system_id: str, target_system_id: str) -> Any:
    return session.execute(text(
        "SELECT id::text, agreed_at FROM key_merge_scenarios WHERE tenant_id = CAST(:t AS uuid) AND status = 'agreed' "
        "AND target_system_id = CAST(:g AS uuid) AND :o = ANY(objects) AND sources @> CAST(:s AS jsonb) "
        "ORDER BY agreed_at DESC NULLS LAST, id LIMIT 1"),
        {"t": str(tenant_id), "g": str(target_system_id), "o": ko.object,
         "s": json.dumps([{"system_id": str(source_system_id)}])}).first()


def agreed_key_maps(session, tenant_id: str, module: str, source_system_id: str | None,
                    target_system_id: str | None) -> tuple[dict[str, dict[str, str]], dict]:
    """The agreed key mapping of the newest agreed forecast for this system pair, keyed like ``load_value_maps``:
    ``{"KNA1.KUNNR": {source key: target key}}`` (``TABLE.FIELD`` of the object's key, the ``target_field`` that ``agree``
    writes its exceptions under). The report is ``{"scenario_id", "agreed_at", "objects": {object: {"mapped", "applied",
    "reason", "awaiting_numbers"}}}``. ``({}, {})`` when the flag is off, a system id is missing, the module is not a key
    object or no forecast is agreed for the pair."""
    from api.config import settings

    ko = golden_keys.object_of(module)
    if not settings.key_mapping_apply or not source_system_id or not target_system_id or ko is None:
        return {}, {}
    scen = _agreed_scenario(session, tenant_id, ko, source_system_id, target_system_id)
    if scen is None:
        return {}, {}
    report: dict[str, Any] = {"scenario_id": scen[0], "agreed_at": scen[1].isoformat() if scen[1] else None, "objects": {}}
    run = session.execute(text("SELECT result_prefix FROM key_forecast_runs WHERE tenant_id = CAST(:t AS uuid) "
                               "AND scenario_id = CAST(:s AS uuid) AND status = 'done' ORDER BY created_at DESC LIMIT 1"),
                          {"t": str(tenant_id), "s": scen[0]}).first()
    key_col = f"{ko.table}.{ko.key}"
    try:
        if run is None or not run[0]:
            raise FileNotFoundError
        keys, info = read_mapping(_dataset(f"{run[0]}mapping.{ko.object}.parquet"), key_col, str(source_system_id),
                                  settings.key_mapping_max_rows)
    except (FileNotFoundError, OSError):
        report["objects"][ko.object] = {"mapped": 0, "applied": False, "reason": "no_file", "awaiting_numbers": 0}
        return {}, report
    report["objects"][ko.object] = info
    return ({key_col: keys} if info["applied"] and keys else {}), report


def count_not_in_mapping(session, tenant_id: str, module: str, source_system_id: str, target_system_id: str,
                         source_keys: list[str]) -> int | None:
    """How many of the source's current keys the agreed mapping file has no row for (it is older than the data), or
    None when there is no agreed file to compare with. Keys are matched in SAP's internal form (digits zero-padded)."""
    from api.services import columnar

    ko = golden_keys.object_of(module)
    if ko is None:
        return None
    scen = _agreed_scenario(session, tenant_id, ko, source_system_id, target_system_id)
    run = scen and session.execute(text(
        "SELECT result_prefix FROM key_forecast_runs WHERE tenant_id = CAST(:t AS uuid) AND scenario_id = CAST(:s AS uuid) "
        "AND status = 'done' ORDER BY created_at DESC LIMIT 1"), {"t": str(tenant_id), "s": scen[0]}).first()
    if not run or not run[0]:
        return None
    import pyarrow as pa

    width = key_width(ko)
    pad = lambda k: k.rjust(width, "0") if k.isdigit() and len(k) < width else k  # noqa: E731
    try:
        data = _dataset(f"{run[0]}mapping.{ko.object}.parquet")
    except (FileNotFoundError, OSError):
        return None
    with columnar.connect(memory_mb=columnar.API_MEMORY_MB, threads=1) as con:
        con.register("m", data)
        con.register("k", pa.table({"k": pa.array(sorted({pad(str(x).strip()) for x in source_keys if str(x).strip()}), pa.string())}))
        row = con.execute(f"SELECT count(*) FROM k WHERE k NOT IN (SELECT {_q(f'{ko.table}.{ko.key}')} FROM m "
                          f"WHERE source_system_id = ?)", [str(source_system_id)]).fetchone()
        return int(row[0]) if row else 0


def follow_key_maps(maps: dict[str, dict[str, str]], key_fields: set[str], dictionary: Any, tables: list[str]) -> None:
    """Adds, in place, the key map of ``KNA1.KUNNR`` under every field of ``tables`` whose check table field it is
    (``KNB1.KUNNR``, ``VBAK.KUNNR``), unless that field has a map of its own, so a comparison translates a partner or
    reference field as well as the key."""
    for t in tables:
        tb = dictionary.table(t)
        for f in (tb.fields.values() if tb else ()):
            if f.check_ref in key_fields and f.qualified not in maps:
                maps[f.qualified] = maps[f.check_ref]


def note_not_in_mapping(session, tenant_id: str, module: str, source_system_id: str, target_system_id: str,
                        frames: Any, report: dict) -> None:
    """Adds ``not_in_mapping`` (and the sentence to show when it is above zero) to a ``key_mapping`` report, from the key
    column of the object's table in ``frames`` (``TableFrames``). Nothing is added without a report or a key column."""
    ko = golden_keys.object_of(module)
    df = frames.frames.get(ko.table) if ko else None
    col = f"{ko.table}.{ko.key}" if ko else ""
    if not report or df is None or col not in df.columns:
        return
    n = count_not_in_mapping(session, tenant_id, module, source_system_id, target_system_id, df[col].dropna().astype(str).tolist())
    if n is not None:
        report["not_in_mapping"] = n
        if n:
            report["message"] = "The agreed mapping is older than this data. Run the forecast again."
