"""Shadow load predictors (docs/phase2/W4-programme-spec.md section 5.2, 5.3, 5.8).

Pure: frames in, prediction arrays out. The catalogue is sap/dictionaries/migration/load_predictors.yaml (ids are
append-only) plus the rules of s4_load_rules.yaml, which enter by reference. A prediction names a record and a cause,
never a field value: the offending value leaves here only as a keyed hash (``digest``).

A *load frame* is a target table's frame as ``export.build_load_tables`` shapes it: columns named as the target
fields, plus ``SOURCE_RECORD`` (the record key) and, when known, ``SOURCE_TABLE``.

SAP message classes and numbers are never typed here: they are learned from real load logs (shadow_load.compare).
"""
from __future__ import annotations

import hashlib
import os
import tempfile
from dataclasses import dataclass, replace
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

import pandas as pd
import yaml  # type: ignore[import-untyped]

_DIR = Path(__file__).resolve().parents[3] / "sap" / "dictionaries" / "migration"
BLOCKING = ("critical", "high")
CLIENT_UNIT = "(client)"
FLUSH_ROWS = 100_000
NR_IDS = ("SL-NR-EXT", "SL-NR-NONE", "SL-NR-FULL", "SL-NR-INT")
# Predictors judged on target configuration: on the baseline they are shown and do not count against readiness.
CONFIG_FAMILIES = ("check_table", "field_status", "number_range", "period")
COLUMNS = ("module", "source_table", "record_key", "target_table", "target_key", "target_field", "predictor",
           "severity", "basis", "provisional", "org_unit", "value_digest")
# The field holding the number of a load object's record (the group field is in the catalogue file).
NUMBER_FIELD = {"supplier": "LIFNR", "customer": "KUNNR", "business_partner": "PARTNER", "material": "MATNR",
                "accounting_document": "BELNR"}
GOLDEN_KEY = {"supplier": "vendor"}  # the name golden_keys.RANGE_OBJECTS uses for the same object


@dataclass(frozen=True)
class Predictor:
    id: str
    family: str
    severity: str
    from_gap: tuple[str, ...]
    from_rule: str | None
    function: str | None
    reads: tuple[str, ...]
    scope: str
    words: str


@dataclass(frozen=True)
class Prediction:
    """One predicted failure of one record. Never a field value: ``value_digest`` is a keyed hash."""
    module: str
    source_table: str
    record_key: str
    target_table: str
    target_key: str | None
    target_field: str
    predictor: str
    severity: str
    basis: str            # live | baseline | learned
    provisional: bool
    org_unit: str
    value_digest: str | None


@dataclass(frozen=True)
class NotEvaluated:
    predictor: str
    reason: str
    table: str | None


# ── catalogue ────────────────────────────────────────────────────────────────

def _raw() -> dict:
    return yaml.safe_load((_DIR / "load_predictors.yaml").read_text())


@lru_cache(maxsize=1)
def catalogue() -> dict[str, Predictor]:
    doc = _raw()
    out = {p["id"]: Predictor(p["id"], p["family"], p["severity"], tuple(p.get("from_gap") or ()),
                              p.get("from_rule"), p.get("function"), tuple(p.get("reads") or ()),
                              p.get("scope", "record"), p["words"]) for p in doc["predictors"]}
    for ref in doc.get("reference_catalogues") or []:
        for r in yaml.safe_load((_DIR / ref["file"]).read_text())["rules"]:
            pid = f"{ref['id_prefix']}{r['id']}"
            out[pid] = Predictor(pid, ref["family"], r["severity"], ("s4_load",), r["id"], None, (), "record",
                                 r["reason"])
    return out


@lru_cache(maxsize=1)
def catalogue_sha256() -> str:
    h = hashlib.sha256()
    for f in ("load_predictors.yaml", "s4_load_rules.yaml"):
        h.update((_DIR / f).read_bytes())
    return h.hexdigest()


@lru_cache(maxsize=1)
def _by_gap() -> dict[str, str]:
    return {g: p.id for p in catalogue().values() if p.family != "s4_rule" for g in p.from_gap}


def predictor_for_gap(gap_type: str, detail: str) -> str | None:
    """'check_table_value' -> 'SL-CT'; 's4_load' with detail 'S4L-..' -> 'SL-S4L-..'; None when the gap is not a
    load failure cause (an unmapped field, a case change: SAP converts, it does not reject)."""
    if gap_type == "s4_load":
        pid = "SL-" + (detail or "").split(" ", 1)[0]
        return pid if pid in catalogue() else None
    return _by_gap().get(gap_type)


# ── digests and organisational units ─────────────────────────────────────────

def digest_bytes(key: bytes, value: Any) -> bytes:
    """Keyed hash of one value as the ledger keys values (``ledger.keyed``): equal values group, the value is not kept."""
    from api.services import ledger

    return ledger.keyed(key, hashlib.sha256(str(value).strip().encode()).digest())


def digest_series(key: bytes, values: pd.Series | None) -> pd.Series | None:
    if values is None:
        return None
    uniq = pd.unique(values.dropna().astype("string"))
    m = {str(v): digest_bytes(key, v).hex() for v in uniq}
    return values.astype("string").map(lambda v: m.get(str(v)) if v is not pd.NA and v is not None else None)


@lru_cache(maxsize=1)
def _org_units() -> dict[str, dict]:
    return yaml.safe_load((_DIR / "org_units.yaml").read_text()) or {}


def org_of(table: str, df: pd.DataFrame) -> pd.Series:
    """The organisational unit of each record as ``kind:code`` from the record's own table (org_units.yaml), else
    ``(client)``. ponytail: a client-level record is not spread over the units its dependent rows name."""
    spec = _org_units().get(table)
    if spec:
        for col in (f"{table}.{spec['field']}", spec["field"]):
            if col in df.columns:
                v = df[col].astype("string").str.strip().fillna("")
                return (spec["kind"] + ":" + v).where(v != "", CLIENT_UNIT)
    return pd.Series(CLIENT_UNIT, index=df.index)


# ── sink ─────────────────────────────────────────────────────────────────────

def _guarded(fn):
    """A sink method never raises into the analysis it observes: the first failure is kept in ``failed`` (the caller
    then skips the shadow run) and the analysis carries on."""
    import functools

    @functools.wraps(fn)
    def run(self, *a, **k):
        if self.failed:
            return None
        try:
            return fn(self, *a, **k)
        except Exception as e:  # noqa: BLE001
            self.failed = f"{type(e).__name__}: {e}"[:300]
            import logging

            logging.getLogger("meridian.shadow_load").warning("shadow sink stopped: %s", self.failed, exc_info=True)
            return None
    return run


class ShadowSink:
    """Buffers prediction rows and spills them to a local Parquet file per 100,000 rows, so memory stays flat.
    ``engine.analyze`` and ``load_sim.simulate`` call ``add`` with every failing record before the findings cap; with no
    sink nothing changes. ``finish()`` returns the rows as an Arrow reader for ``shadow_store.write_predicted``."""

    def __init__(self, key: bytes, config_basis: str = "live", provisional: Iterable[str] = (),
                 flush_rows: int = FLUSH_ROWS, directory: str | None = None) -> None:
        self.key, self.config_basis = key, config_basis
        self.floor_provisional = frozenset(provisional)  # predictors below the precision floor (spec 5.7)
        self.module = ""
        self.rows = 0
        self.failed: str | None = None
        self.not_evaluated: list[NotEvaluated] = []  # predictors that could not be judged, with the table and why
        self._flush_rows = flush_rows
        self._dir = tempfile.mkdtemp(prefix="shadow-", dir=directory)
        self._path = os.path.join(self._dir, "predicted.parquet")
        self._writer: Any = None
        self._buf: dict[str, list] = {c: [] for c in COLUMNS}
        self._org: dict[str, pd.Series | None] = {}

    @_guarded
    def begin_table(self, table: str, df: pd.DataFrame, keys: pd.Series) -> None:
        """Register a source table's frame so organisational units resolve by record key."""
        if table not in _org_units():
            self._org[table] = None
            return
        org = pd.Series(org_of(table, df).values, index=pd.Index(keys.values))
        self._org[table] = org[~org.index.duplicated()]

    def _unit(self, table: str, keys: pd.Series) -> pd.Series:
        org = self._org.get(table)
        if org is None:
            return pd.Series(CLIENT_UNIT, index=keys.index)
        return keys.map(org).fillna(CLIENT_UNIT)

    def _basis(self, pid: str, provenance: str = "") -> tuple[str, bool]:
        p = catalogue()[pid]
        on_baseline = provenance == "target_baseline_config" or (
            self.config_basis == "baseline" and (p.family in CONFIG_FAMILIES or bool(p.reads)))
        return ("baseline" if on_baseline else "live"), (on_baseline or pid in self.floor_provisional)

    @_guarded
    def add(self, table: str, keys: Any, gap_type: str, target: str | None, severity: str, provenance: str,
            values: Any, detail: str = "") -> None:
        """One call per gap type and field: every failing record, never capped. ``values`` are the offending values
        (hashed, then dropped) or None."""
        pid = predictor_for_gap(gap_type, detail)
        if pid is None:
            return
        ks = pd.Series(list(keys) if not isinstance(keys, pd.Series) else keys.values, dtype="string")
        if ks.empty:
            return
        vals = None
        if values is not None:
            v = pd.Series(list(values) if not isinstance(values, pd.Series) else values.values, dtype="string")
            vals = digest_series(self.key, v) if len(v) == len(ks) else None
        t_table, _, t_field = (target or "").partition(".")
        if not _:  # a bare field (s4_load: the table is the rule's)
            t_table, t_field = (target or ""), ""
        basis, prov = self._basis(pid, provenance)
        n = len(ks)
        b = self._buf
        b["module"] += [self.module] * n
        b["source_table"] += [table] * n
        b["record_key"] += ks.tolist()
        b["target_table"] += [t_table] * n
        b["target_key"] += [None] * n
        b["target_field"] += [t_field] * n
        b["predictor"] += [pid] * n
        b["severity"] += [severity] * n
        b["basis"] += [basis] * n
        b["provisional"] += [prov] * n
        b["org_unit"] += self._unit(table, ks).tolist()
        b["value_digest"] += (vals.tolist() if vals is not None else [None] * n)
        self.rows += n
        if len(b["module"]) >= self._flush_rows:
            self._flush()

    @_guarded
    def add_predictions(self, module: str, preds: Iterable[Prediction]) -> int:
        """Predictions of the frame predictors. On the baseline a configuration based predictor is provisional."""
        n = 0
        b = self._buf
        for p in preds:
            basis, prov = p.basis, p.provisional or p.predictor in self.floor_provisional
            if p.basis != "learned" and self.config_basis == "baseline" and (
                    catalogue()[p.predictor].family in CONFIG_FAMILIES):
                basis, prov = "baseline", True
            for c, v in zip(COLUMNS, (module, p.source_table, p.record_key, p.target_table, p.target_key,
                                      p.target_field, p.predictor, p.severity, basis, prov, p.org_unit,
                                      p.value_digest)):
                b[c].append(v)
            n += 1
            if len(b["module"]) >= self._flush_rows:
                self._flush()
        self.rows += n
        return n

    def _flush(self) -> None:
        import pyarrow as pa
        import pyarrow.parquet as pq

        if not self._buf["module"]:
            return
        t = pa.table({c: pa.array(self._buf[c], type=pa.bool_() if c == "provisional" else pa.string())
                      for c in COLUMNS})
        if self._writer is None:
            self._writer = pq.ParquetWriter(self._path, t.schema)
        self._writer.write_table(t)
        self._buf = {c: [] for c in COLUMNS}

    def finish(self) -> Any:
        """Close the spill file and return its rows as a reader. Call ``cleanup`` when the reader is consumed."""
        import pyarrow as pa
        import pyarrow.parquet as pq

        self._flush()
        if self._writer is None:  # nothing predicted: an empty file with the schema
            schema = pa.schema([(c, pa.bool_() if c == "provisional" else pa.string()) for c in COLUMNS])
            self._writer = pq.ParquetWriter(self._path, schema)
        self._writer.close()
        self._writer = None
        pf = pq.ParquetFile(self._path)
        self._pf = pf
        return pa.RecordBatchReader.from_batches(pf.schema_arrow, pf.iter_batches(batch_size=FLUSH_ROWS))

    def cleanup(self) -> None:
        import shutil

        if self._writer is not None:
            self._writer.close()
            self._writer = None
        shutil.rmtree(self._dir, ignore_errors=True)


# ── frame predictors ─────────────────────────────────────────────────────────

def _col(df: pd.DataFrame, name: str) -> pd.Series:
    return df[name].astype("string").str.strip().fillna("") if name in df.columns else pd.Series("", index=df.index)


def _emit(table: str, df: pd.DataFrame, mask: pd.Series, pid: str, field: str, *, basis: str = "live",
          provisional: bool = False, severity: str | None = None, value: pd.Series | None = None,
          key: bytes | None = None) -> list[Prediction]:
    if not bool(mask.any()):
        return []
    p = catalogue()[pid]
    sel = df[mask]
    org = org_of(table, df)[mask]
    st = _col(sel, "SOURCE_TABLE") if "SOURCE_TABLE" in sel.columns else pd.Series(table, index=sel.index)
    dig = digest_series(key, value[mask]) if key is not None and value is not None else None
    return [Prediction("", s or table, r, table, None, field, pid, severity or p.severity, basis, provisional, o,
                       None if dig is None else dig.iloc[i])
            for i, (s, r, o) in enumerate(zip(st.tolist(), _col(sel, "SOURCE_RECORD").tolist(), org.tolist()))]


def _pad(v: str, width: int) -> str:
    return v.zfill(width) if v.isdigit() else v


def _inside(value: str, lo: str, hi: str) -> bool:
    """A number against an interval in internal form: numeric when all three are digits, else as text of equal
    length (checks.frames.internal_format pads ALPHA numbers to the field width)."""
    v, a, b = value.strip(), str(lo).strip(), str(hi).strip()
    if v.isdigit() and a.isdigit() and b.isdigit():
        return int(a) <= int(v) <= int(b)
    n = max(len(v), len(a), len(b))
    return len(v) == len(a) == len(b) and _pad(a, n) <= _pad(v, n) <= _pad(b, n)


def _free(row: dict) -> int | None:
    a, b, c = str(row.get("FROMNUMBER", "")).strip(), str(row.get("TONUMBER", "")).strip(), str(
        row.get("NRLEVEL", "")).strip()
    if not (a.isdigit() and b.isdigit()):
        return None
    return int(b) - max(int(c) if c.isdigit() else 0, int(a))


def number_ranges(load: dict[str, pd.DataFrame], config: dict[str, list[dict]], dictionary: Any,
                  override: dict | None = None) -> tuple[list[Prediction], list[NotEvaluated]]:
    """SL-NR-EXT, SL-NR-NONE, SL-NR-FULL, SL-NR-INT. The ``NRIV.OBJECT`` of each load object is data held in the
    catalogue file (and the tenant override of golden_keys); an object with no ``NRIV`` row makes the four
    predictors ``not_evaluated`` for it and yields no prediction."""
    from api.services import golden_keys

    spec = _raw()["number_range_objects"]
    names = golden_keys.range_objects(override)
    preds: list[Prediction] = []
    nev: list[NotEvaluated] = []
    for obj, s in spec.items():
        table, gfield = s["group_field"].split(".")
        df = load.get(table)
        if df is None or df.empty:
            continue
        numf = NUMBER_FIELD[obj]
        nrobj = names.get(GOLDEN_KEY.get(obj, obj), s["nr_object"])

        def skip(reason: str, tbl: str, obj=obj) -> None:
            nev.extend(NotEvaluated(p, f"{obj}: {reason}", tbl) for p in NR_IDS)

        if config.get("NRIV") is None:
            skip("NRIV was not read from the target", "NRIV")
            continue
        rows = [r for r in config["NRIV"] if str(r.get("OBJECT", "")).strip() == nrobj]
        if not rows:
            skip(f"number range object {nrobj} has no row in the target's NRIV", "NRIV")
            continue
        if config.get(s["group_table"]) is None:
            skip(f"{s['group_table']} was not read from the target", s["group_table"])
            continue
        groups = {str(r.get(s["group_key"], "")).strip(): r for r in config[s["group_table"]]}
        yearly = obj == "accounting_document"
        grp = _col(df, gfield)
        num = _col(df, numf)
        bukrs, gjahr = (_col(df, "BUKRS"), _col(df, "GJAHR")) if yearly else (None, None)
        record = _col(df, "SOURCE_RECORD")
        per_group: dict[tuple, list[int]] = {}
        for i, g in enumerate(grp.tolist()):
            per_group.setdefault((g, bukrs.iat[i], gjahr.iat[i]) if yearly and bukrs is not None and gjahr is not None else (g,), []).append(i)
        org = org_of(table, df)
        st = _col(df, "SOURCE_TABLE") if "SOURCE_TABLE" in df.columns else None

        def put(pid: str, i: int, basis_field: str = gfield) -> None:
            preds.append(Prediction("", st.iat[i] if st is not None and st.iat[i] else table, record.iat[i], table,
                                    None, basis_field, pid, catalogue()[pid].severity, "live", False, org.iat[i], None))

        for gk, idx in per_group.items():
            grow = groups.get(gk[0])
            nr_numbers = []  # the range numbers this group can be written under, external first
            if grow is not None:
                for f in (s.get("range_field_external"), s["range_field"]):
                    v = str(grow.get(f, "")).strip() if f else ""
                    if v:
                        nr_numbers.append(v)
            row = None
            for rn in nr_numbers:
                cand = [r for r in rows if str(r.get("NRRANGENR", "")).strip() == rn
                        and (not yearly or (str(r.get("SUBOBJECT", "")).strip() == gk[1]
                                            and str(r.get("TOYEAR", "")).strip() == gk[2]))]
                if cand:
                    row = cand[0]
                    break
            if row is None:
                for i in idx:
                    put("SL-NR-NONE", i)
                continue
            external = bool(str(row.get("EXTERNIND", "")).strip())
            if external:
                lo, hi = row.get("FROMNUMBER", ""), row.get("TONUMBER", "")
                for i in idx:
                    if num.iat[i] and not _inside(num.iat[i], lo, hi):
                        put("SL-NR-EXT", i, numf)
                continue
            free = _free(row)
            for i in idx:
                if num.iat[i]:
                    put("SL-NR-INT", i, numf)
            if free is not None and free < len(idx):
                for i in idx:
                    put("SL-NR-FULL", i, numf)
    return preds, nev


def field_status_group(load: dict[str, pd.DataFrame], config: dict[str, list[dict]],
                       dictionary: Any) -> tuple[list[Prediction], list[NotEvaluated]]:
    """SL-FS-GRP: the G/L account's ``SKB1.FSTAG`` has no ``T004F`` row under the company code's ``T001.FSTVA``.
    Only the existence of the group is judged; decoding the status strings is not in scope (spec open decision 2)."""
    df = load.get("SKB1")
    if df is None or df.empty:
        return [], []
    for t in ("T001", "T004F"):
        if config.get(t) is None:
            return [], [NotEvaluated("SL-FS-GRP", f"{t} was not read from the target", t)]
    variant = {str(r.get("BUKRS", "")).strip(): str(r.get("FSTVA", "")).strip() for r in config["T001"]}
    known = {(str(r.get("BUKRS", "")).strip(), str(r.get("FSTAG", "")).strip()) for r in config["T004F"]}
    co, grp = _col(df, "BUKRS"), _col(df, "FSTAG")
    var = co.map(variant).fillna("")
    mask = (grp != "") & (var != "") & ~pd.Series([(v, g) in known for v, g in zip(var, grp)], index=df.index)
    return _emit("SKB1", df, mask, "SL-FS-GRP", "FSTAG"), []


def _period_open(rows: list[dict], variant: str, kinds: tuple[str, ...], year: int, period: int) -> bool:
    for r in rows:
        if str(r.get("BUKRS", "")).strip() != variant or str(r.get("MKOAR", "")).strip() not in kinds:
            continue
        try:
            lo = (int(str(r.get("FRYE1", "")).strip() or 0), int(str(r.get("FRPE1", "")).strip() or 0))
            hi = (int(str(r.get("TOYE1", "")).strip() or 0), int(str(r.get("TOPE1", "")).strip() or 0))
        except ValueError:
            continue
        if lo <= (year, period) <= hi:
            return True
    return False


def posting_period(load: dict[str, pd.DataFrame], config: dict[str, list[dict]],
                   posting_date: date | None) -> tuple[list[Prediction], list[NotEvaluated]]:
    """SL-PERIOD: the planned posting date of an open item load falls in a period closed for the company code
    (``T001.OPVAR`` names the variant, ``T001B`` the open intervals). Without a posting date it is not evaluated.
    ponytail: the period is the calendar month of a calendar fiscal year (no ``T009`` read yet): a company on a
    shifted fiscal year variant needs the fiscal year variant table before this is exact."""
    tables = [(t, k) for t, k in (("BSID", "D"), ("BSIK", "K")) if load.get(t) is not None and not load[t].empty]
    if not tables:
        return [], []
    if posting_date is None:
        return [], [NotEvaluated("SL-PERIOD", "no planned posting date for the stage (wave_stage_plan.posting_date)",
                                 None)]
    for t in ("T001", "T001B"):
        if config.get(t) is None:
            return [], [NotEvaluated("SL-PERIOD", f"{t} was not read from the target", t)]
    opvar = {str(r.get("BUKRS", "")).strip(): str(r.get("OPVAR", "")).strip() for r in config["T001"]}
    out: list[Prediction] = []
    for t, kind in tables:
        df = load[t]
        closed = {co: not _period_open(config["T001B"], opvar.get(co, ""), ("+", kind), posting_date.year,
                                       posting_date.month) for co in set(_col(df, "BUKRS")) if opvar.get(co)}
        mask = _col(df, "BUKRS").map(closed).fillna(False).astype(bool)
        out += _emit(t, df, mask, "SL-PERIOD", "BUDAT")
    return out, []


def _plain_keys(keys: Iterable[str]) -> set[str]:
    """Record keys ``KUNNR=0000100`` as the bare value, for tables with a single key field."""
    return {k.split("=", 1)[1] if "=" in k and "|" not in k else k for k in keys}


def reference_sets(plan: Any, blocked: dict[str, set[str]], target_keys: dict[str, set[str]],
                   load: dict[str, pd.DataFrame]) -> list[Prediction]:
    """SL-REF: a record points, through a ``required`` edge of the load plan, at a record that is held back and is
    not in the target. ``blocked`` and ``target_keys`` are by the check table of the edge (the parent's table). With
    no target extract the parent's absence from the target is unknown: the prediction is then provisional."""
    out: list[Prediction] = []
    for e in getattr(plan, "edges", []):
        if e.kind != "required":
            continue
        for ev in e.evidence:
            if not ev.required or "." not in ev.field:
                continue
            ct = ev.check_table.upper()
            held = _plain_keys(blocked.get(ct, ()))
            if not held:
                continue
            table, fname = ev.field.split(".", 1)
            df = load.get(table)
            if df is None or fname not in df.columns:
                continue
            present = _plain_keys(target_keys.get(ct, ()))
            ref = _col(df, fname)
            mask = ref.isin(held) & ~ref.isin(present) & (ref != "")
            out += _emit(table, df, mask, "SL-REF", fname, provisional=not target_keys.get(ct))
    return out


def learned(load: dict[str, pd.DataFrame], rules: list[dict], key: bytes) -> list[Prediction]:
    """SL-LRN: a load record carries a value the target rejected in an earlier load (an active learned rule).
    A rule is provisional until a second load confirmed it (``rule['confirmed']``)."""
    by_field: dict[tuple[str, str], dict[bytes, bool]] = {}
    for r in rules:
        if r.get("status", "active") != "active":
            continue
        by_field.setdefault((r["target_table"], r["target_field"]), {})[bytes(r["value_digest"])] = bool(
            r.get("confirmed"))
    out: list[Prediction] = []
    for (table, fname), digests in by_field.items():
        df = load.get(table)
        if df is None or fname not in df.columns:
            continue
        col = _col(df, fname)
        hexes = {d.hex(): c for d, c in digests.items()}
        dig = digest_series(key, col.where(col != ""))
        if dig is None:
            continue
        hit = dig.map(lambda h: h in hexes if isinstance(h, str) else False).astype(bool)
        confirmed = dig.map(lambda h: hexes.get(h, False) if isinstance(h, str) else False).astype(bool)
        for conf in (True, False):
            out += _emit(table, df, hit & (confirmed == conf), "SL-LRN", fname, basis="learned",
                         provisional=not conf, value=col, key=key)
    return out


def with_module(preds: list[Prediction], module: str) -> list[Prediction]:
    return [replace(p, module=module) for p in preds]
