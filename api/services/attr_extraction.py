"""Attributes from text (docs/phase2/W5-scale-aletheia-spec.md section 6).

Values for classification characteristics and structured material fields are found in free text. Sources are
MAKT.MAKTX, free-text fields of MARA and uploaded text (STXH and STXL are not in the dictionary, so no SAP long text
is read). Three stages work on distinct texts: an allowed-value and unit parser, a lexicon mined from the tenant's
own classified objects, and an optional on-premises model that only points at character offsets. Every value is a
proposal with its source span; nothing is written to SAP. Accepting creates a remediation item in a draft batch that
a second person approves.

Pure functions (parse, merge, confidence, lexicon entries) come first; the DuckDB pipeline and the Postgres writes
follow.
"""
from __future__ import annotations

import csv
import hashlib
import io
import itertools
import json
import logging
import re
import tempfile
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

import yaml  # type: ignore[import-untyped]
from sqlalchemy import text

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[2]
TABLES_DIR = ROOT / "sap/dictionaries/ecc6/tables"

# starting confidence by method (section 6.5); lexicon uses the entry's mined share
PRIOR = {"allowed_value": 0.95, "number_unit": 0.90, "pattern": 0.90, "model_span": 0.60}
METHOD_ORDER = ("allowed_value", "number_unit", "pattern", "lexicon", "model_span")
CLASSIFICATION = ("CABN", "CAWN", "AUSP", "KSSK", "KLAH", "INOB")
MIN_DECISIONS = 20  # decisions of a (target, method) pair before observed acceptance replaces the prior
LEXICON_MIN_SUPPORT, LEXICON_MIN_SHARE = 20, 0.95
EXPECT_MIN_OBJECTS, EXPECT_MIN_SHARE = 20, 0.05
MAX_OPEN_ROWS = 200_000
BULK_MAX = 200_000
CONTEXT_CHARS = 400
NUMERIC_FORMATS = ("NUM",)


class MissingTables(Exception):
    def __init__(self, names: list[str]):
        super().__init__("classification tables missing: " + ", ".join(names))
        self.names = names


# ── catalogue ────────────────────────────────────────────────────────────────


@lru_cache(maxsize=1)
def _catalogue() -> dict:
    sap = ROOT / "sap"
    return {"sources": yaml.safe_load((sap / "attr_sources.yaml").read_text())["modules"],
            "targets": yaml.safe_load((sap / "attr_targets.yaml").read_text()),
            "units": yaml.safe_load((sap / "attr_units.yaml").read_text())["dimensions"]}


def sources(module: str) -> list[dict]:
    mod = _catalogue()["sources"].get(module)
    return [dict(s) for s in mod["sources"]] if mod else []


@lru_cache(maxsize=1)
def units() -> dict:
    """``{"tokens": token -> (dimension, code, factor), "codes": code -> (dimension, factor)}``."""
    tokens: dict[str, tuple] = {}
    codes: dict[str, tuple] = {}
    for dim, d in _catalogue()["units"].items():
        for u in d["units"]:
            codes[u["code"]] = (dim, u["factor"])
            for t in u["tokens"]:
                tokens[str(t).lower()] = (dim, u["code"], u["factor"])
    return {"tokens": tokens, "codes": codes}


@lru_cache(maxsize=64)
def _ddic(table: str) -> dict[str, dict]:
    return {f["name"]: f for f in json.loads((TABLES_DIR / f"{table}.json").read_text())["fields"]}


def field_targets() -> list[dict]:
    cat = _catalogue()["targets"]
    out = []
    for f in cat["fields"]:
        d = _ddic(f["table"])[f["field"]]
        t = {"kind": "field", "id": f["id"], "name": f["id"], "table": f["table"], "field": f["field"],
             "method": f["method"], "format": d["type"], "length": d["length"], "decimals": d["decimals"],
             "single": True, "additional": False, "values": [], "ranges": [], "unit": None,
             "unit_field": f.get("unit_field"), "dimension": f.get("dimension")}
        if f["method"] == "pattern":
            p = cat["patterns"][f["pattern"]]
            rx = p["regex"].replace("{bodies}", "|".join(p.get("bodies", [])))
            t["pattern"], t["regex"] = f["pattern"], rx
        out.append(t)
    return out


# ── stage 1: parser ──────────────────────────────────────────────────────────


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().strip(".,;:").upper()


_NUM = re.compile(r"(?<![\w.,])(?P<num>\d+(?:[.,]\d+)*)\s?(?P<unit>°[A-Za-z]|[^\W\d_]+(?:\^?\d)?)(?![A-Za-z0-9])")


def _number(s: str) -> float:
    """Decimal comma and point are both read; a number with both is read by position, a repeated separator is a
    thousands separator and a single one is a decimal mark."""
    if "." in s and "," in s:
        dec = "." if s.rfind(".") > s.rfind(",") else ","
        s = s.replace("," if dec == "." else ".", "").replace(dec, ".")
    elif s.count(",") > 1 or s.count(".") > 1:
        s = s.replace(",", "").replace(".", "")
    else:
        s = s.replace(",", ".")
    return float(s)


def _fmt(v: float, decimals: int | None = None) -> str:
    d = Decimal(repr(round(v, decimals if decimals is not None else 6)))
    s = format(d.normalize(), "f")
    return "0" if s in ("-0", "") else s


def to_unit(value: float, src_code: str, tgt_code: str, u: dict) -> tuple[float | None, str | None]:
    """Convert between units of one dimension. ``(None, 'unit_unknown')`` when either unit is not in the table, the
    dimensions differ, or the dimension has no conversion (temperature)."""
    if src_code == tgt_code:
        return value, None
    a, b = u["codes"].get(src_code), u["codes"].get(tgt_code)
    if not a or not b or a[0] != b[0] or a[1] is None or b[1] is None:
        return None, "unit_unknown"
    return value * a[1] / b[1], None


def _allowed_re(target: dict):
    c = target.get("_re")
    if c is None:
        keyed = {_norm(v): v for v in target.get("values", []) if _norm(v)}
        alts = "|".join(r"\s+".join(re.escape(t) for t in k.split()) for k in sorted(keyed, key=len, reverse=True))
        c = target["_re"] = (re.compile(rf"(?<![0-9A-Za-z])(?:{alts})(?![0-9A-Za-z])", re.I) if alts else None, keyed)
    return c


def _allowed_value(text_: str, target: dict) -> list[dict]:
    rx, keyed = _allowed_re(target)
    if rx is None:
        return []
    return [{"value": keyed[_norm(m.group())], "value_num": None, "unit": None, "start": m.start(), "end": m.end(),
             "method": "allowed_value", "conf": PRIOR["allowed_value"], "outcome": None}
            for m in rx.finditer(text_) if _norm(m.group()) in keyed]


def _number_unit(text_: str, target: dict, u: dict) -> list[dict]:
    out = []
    tgt = (target.get("unit") or "").upper() or None
    for m in _NUM.finditer(text_):
        tok = m.group("unit").lower()
        num, known = _number(m.group("num")), u["tokens"].get(tok)
        base = {"start": m.start("num"), "end": m.end("unit"), "method": "number_unit", "conf": PRIOR["number_unit"]}
        if known is None:
            # ponytail: an unknown word after a number is only a unit candidate when it is short (<= 3 letters)
            if len(tok) <= 3 and tok != "x" and (tgt or target.get("unit_field")):
                out.append({**base, "value": m.group(), "value_num": num, "unit": tok.upper(), "outcome": "unit_unknown"})
            continue
        _dim, code, _f = known
        if tgt is None:
            if target.get("unit_field"):  # the record's own unit decides; converted at merge time
                out.append({**base, "value": _fmt(num), "value_num": num, "unit": code, "outcome": None})
            continue
        v, why = to_unit(num, code, tgt, u)
        src_dim, tgt_dim = u["codes"].get(code, (None,))[0], (u["codes"].get(tgt) or (None,))[0]
        if why and tgt_dim is not None and src_dim != tgt_dim:
            continue  # another dimension: not this target
        if why:
            out.append({**base, "value": m.group(), "value_num": num, "unit": code, "outcome": why})
            continue
        assert v is not None  # no reason given means the conversion produced a value
        v = round(v, target["decimals"]) if target.get("decimals") is not None and target["kind"] == "characteristic" else v
        out.append({**base, "value": _fmt(v, target.get("decimals")), "value_num": v, "unit": tgt, "outcome": None})
    return out


def _pattern(text_: str, target: dict) -> list[dict]:
    out = []
    for m in re.finditer(target["regex"], text_):
        if target["pattern"] == "standard_body_number":
            val = f"{m.group('body').upper()} {m.group('num')}"
        else:
            val = re.sub(r"\s", "", m.group()).replace("X", "x").replace("×", "x")
        if target.get("length") and len(val) > target["length"]:
            continue
        out.append({"value": val, "value_num": None, "unit": None, "start": m.start(), "end": m.end(),
                    "method": "pattern", "conf": PRIOR["pattern"], "outcome": None})
    return out


def valid(value: str, target: dict, value_num: float | None = None) -> bool:
    """A value must be one of the allowed values unless additional values are allowed; a number must fall in a
    range when ranges exist and fit the characteristic's length."""
    if target["kind"] == "characteristic" and target.get("format") in NUMERIC_FORMATS:
        if value_num is None:
            return False
        if target.get("length") and len(re.sub(r"\D", "", _fmt(abs(value_num)))) > target["length"]:
            return False
        if target.get("ranges") and not target.get("additional"):
            return any(lo <= value_num <= hi for lo, hi in target["ranges"])
        return True
    if target["kind"] == "characteristic":
        return bool(target.get("additional")) or _norm(value) in {_norm(v) for v in target.get("values", [])}
    return not target.get("length") or len(value) <= target["length"]


def parse(text_: str, target: dict, units: dict) -> list[dict]:
    """Stage 1 for one text and one target. Pure. Each hit has the half-open span ``[start, end)`` in ``text_``,
    a value, a unit, the method and its starting confidence. An invalid value is dropped; a unit the table does
    not know comes back with outcome ``unit_unknown`` and the raw span."""
    if not text_:
        return []
    if target["kind"] == "characteristic":
        found = (_allowed_value(text_, target) if target.get("format") == "CHAR"
                 else _number_unit(text_, target, units) if target.get("format") in NUMERIC_FORMATS else [])
    else:
        found = _pattern(text_, target) if target.get("method") == "pattern" else _number_unit(text_, target, units)
    return [c for c in found if c["outcome"] == "unit_unknown" or valid(c["value"], target, c["value_num"])]


# ── stage 2 and merge ────────────────────────────────────────────────────────


_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9./\-]*")


def tokens(text_: str) -> Iterable[tuple[str, int, int]]:
    for m in _TOKEN.finditer(text_):
        tok = m.group().rstrip(".-/")
        if tok:
            yield tok.upper(), m.start(), m.start() + len(tok)


def lexicon_entries(rows: Iterable[tuple]) -> list[dict]:
    """``rows``: ``(target, token, value, n)`` with n the objects holding that value whose text has the token. An
    entry needs at least 20 objects and 95% agreement on one value."""
    by: dict[tuple, dict[str, int]] = {}
    for tg, tok, val, n in rows:
        by.setdefault((tg, tok), {})[val] = by.setdefault((tg, tok), {}).get(val, 0) + int(n)
    out = []
    for (tg, tok), vals in by.items():
        total = sum(vals.values())
        val, top = max(vals.items(), key=lambda kv: kv[1])
        if total >= LEXICON_MIN_SUPPORT and top / total >= LEXICON_MIN_SHARE:
            out.append({"target": tg, "token": tok, "value": val, "support": total, "confidence": round(top / total, 4)})
    return out


def combine(a: float, b: float) -> float:
    return 1 - (1 - a) * (1 - b)


def merge(cands: list[dict], target: dict, existing: list[str] | None, unit_value: str | None, u: dict,
          auto: float, calib: dict | None = None) -> list[dict]:
    """The candidates one object has for one target become proposals. Same value from two methods raises the
    confidence; two values for a single-value target are both ``ambiguous``; a stored value that differs is a
    ``conflict``; a stored value that matches means nothing to propose. ``outcome`` is ``proposed`` at or above
    ``auto`` confidence, else ``review``."""
    calib = calib or {}
    existing = [e for e in (existing or []) if e not in (None, "")]
    rows: list[dict] = []
    byval: dict[str, dict] = {}
    for c in cands:
        c = dict(c)
        if target["kind"] == "field" and target.get("unit_field") and c["outcome"] is None and c.get("unit"):
            if not unit_value:
                c["outcome"] = "unit_unknown"  # no unit on the record: a steward decides
            else:
                v, why = to_unit(c["value_num"], c["unit"], unit_value.upper(), u)
                if why or v is None:
                    c["outcome"] = why or "unit_unknown"
                else:
                    c.update(value=_fmt(v, target.get("decimals")), value_num=v, unit=unit_value.upper())
        c["conf"] = calib.get((target["id"], c["method"]), c["conf"])
        if c["outcome"] == "unit_unknown":
            rows.append(c)
            continue
        cur = byval.get(_norm(c["value"]))
        if cur is None:
            byval[_norm(c["value"])] = c
        else:
            cur["conf"] = combine(cur["conf"], c["conf"])
            if METHOD_ORDER.index(c["method"]) < METHOD_ORDER.index(cur["method"]):
                cur.update({k: c[k] for k in ("method", "start", "end", "source", "language", "text") if k in c})
    same = {_norm(e) for e in existing}
    if same & set(byval) or (target["kind"] == "field" and target["format"] in ("QUAN", "DEC", "CURR", "FLTP")
                             and any(_same_num(e, v["value_num"]) for e in existing for v in byval.values())):
        byval = {}  # the text agrees with what is stored
    vals = list(byval.values())
    single = target.get("single")
    for c in vals:
        if single and len(vals) > 1:
            c["outcome"] = "ambiguous"
        elif single and existing:
            c["outcome"] = "conflict"
        else:
            c["outcome"] = "proposed" if c["conf"] >= auto else "review"
        c["existing_value"] = "|".join(existing) or None
    for c in rows:
        c["existing_value"] = "|".join(existing) or None
    return rows + vals


def _same_num(stored: str, num: float | None) -> bool:
    try:
        return num is not None and abs(float(stored) - num) < 1e-9
    except (TypeError, ValueError):
        return False


# ── DuckDB pipeline ──────────────────────────────────────────────────────────


def extract_settings(session, tenant_id: str) -> dict[str, list[str] | None]:
    """The tenant's ``extract.text_languages`` and ``extract.class_types`` (None where not set), checked again on the way
    out: a stored value that no longer passes the check is treated as not set."""
    from sap.extraction_registry import clean_codes

    out: dict[str, list[str] | None] = {"text_languages": None, "class_types": None}
    for name, kind in (("text_languages", "language"), ("class_types", "class type")):
        row = session.execute(text("SELECT value FROM tenant_settings WHERE tenant_id = CAST(:t AS uuid) AND key = :k"),
                              {"t": tenant_id, "k": f"extract.{name}"}).fetchone()
        try:
            out[name] = clean_codes(json.loads(row[0]) if row and isinstance(row[0], str) else (row[0] if row else None), kind) if row else None
        except ValueError:
            out[name] = None
    return out


def _class_types(session=None, tenant_id: str | None = None) -> list[str]:
    """The tenant's class types when it set them, else ``MERIDIAN_ATTR_CLASS_TYPES``."""
    from api.config import settings

    if session is not None and tenant_id:
        if mine := extract_settings(session, tenant_id)["class_types"]:
            return mine
    return [x.strip() for x in settings.attr_class_types.split(",") if x.strip()] or ["001"]


def _q(v: str) -> str:
    return "'" + v.replace("'", "''") + "'"


def _languages(session, tenant_id: str) -> list[str]:
    """``attr.languages``, else the tenant's ``extract.text_languages``, else English (``E``)."""
    row = session.execute(text("SELECT value FROM tenant_settings WHERE tenant_id = CAST(:t AS uuid) AND key = 'attr.languages'"),
                          {"t": tenant_id}).fetchone()
    raw = row[0] if row else None
    raw = raw if isinstance(raw, str) else (json.dumps(raw) if raw is not None else "")
    langs = [x.strip().strip('"[]') for x in raw.split(",") if x.strip().strip('"[]')]
    return langs or extract_settings(session, tenant_id)["text_languages"] or ["E"]


def _register(con, session, tenant_id: str, version_id: str, module: str) -> dict[str, str]:
    """Views over the sealed tables; ``MissingTables`` names every classification table that is not sealed."""
    from api.services import columnar, snapshot_store

    have = snapshot_store.current_objects(session, tenant_id, version_id)
    missing = [t for t in CLASSIFICATION if t not in have]
    if missing:
        raise MissingTables(missing)
    names = {t: columnar.table_view(con, session, tenant_id, version_id, t, view=f"attr_{t.lower()}", bare=True)
             for t in (*CLASSIFICATION, "MARA", "MAKT") if t in have}
    return names


def _build_sql_views(con, module: str, langs: list[str], classes: list[str], upload_view: str | None) -> None:
    """Views over the registered tables: class objects, existing values, expected characteristics, texts."""
    kl = ",".join(_q(c) for c in classes)
    ll = ",".join(_q(x) for x in langs)
    con.execute(f"""
        CREATE OR REPLACE TEMP VIEW attr_cls_obj AS
        SELECT TRIM(k.OBJEK) AS raw, TRIM(COALESCE(i.OBJEK, k.OBJEK)) AS object_key, k.CLINT, k.KLART
          FROM attr_kssk k LEFT JOIN attr_inob i ON TRIM(i.CUOBJ) = TRIM(k.OBJEK) AND i.OBTAB = 'MARA' AND i.KLART = k.KLART
         WHERE k.KLART IN ({kl}) AND k.MAFID = 'O'""")
    con.execute(f"""
        CREATE OR REPLACE TEMP VIEW attr_exist AS
        SELECT TRIM(OBJEK) AS raw, ATINN,
               CASE WHEN TRIM(COALESCE(ATWRT, '')) <> '' THEN TRIM(ATWRT)
                    WHEN COALESCE(TRY_CAST(ATFLV AS DOUBLE), 0) <> 0 THEN CAST(TRY_CAST(ATFLV AS DOUBLE) AS VARCHAR) END AS val
          FROM attr_ausp WHERE KLART IN ({kl}) AND MAFID = 'O'""")
    con.execute(f"""
        CREATE OR REPLACE TEMP VIEW attr_expected AS
        WITH size AS (SELECT CLINT, COUNT(DISTINCT raw) AS n FROM attr_cls_obj GROUP BY CLINT),
             held AS (SELECT c.CLINT, e.ATINN, COUNT(DISTINCT c.raw) AS k
                        FROM attr_cls_obj c JOIN attr_exist e ON e.raw = c.raw WHERE e.val IS NOT NULL
                       GROUP BY c.CLINT, e.ATINN)
        SELECT h.CLINT, h.ATINN FROM held h JOIN size s USING (CLINT)
         WHERE h.k >= {EXPECT_MIN_OBJECTS} AND h.k >= {EXPECT_MIN_SHARE} * s.n""")
    # MARA and MAKT are optional: a version may not hold them, or may hold MARA without a configured field.
    parts = []
    if _columns(con, "attr_makt"):
        parts.append(f"SELECT TRIM(MATNR) AS object_key, SPRAS AS language, 'MAKT.MAKTX' AS source, MAKTX AS text FROM attr_makt "
                     f"WHERE SPRAS IN ({ll}) AND TRIM(COALESCE(MAKTX, '')) <> ''")
    mara = _columns(con, "attr_mara")
    for s in sources(module):
        if s["kind"] == "field" and s["table"] == "MARA":
            for f in s["fields"]:
                if f in mara:
                    parts.append(f"SELECT TRIM(MATNR), NULL, 'MARA.{f}', {f} FROM attr_mara WHERE TRIM(COALESCE({f}, '')) <> ''")
    if upload_view:
        parts.append(f"SELECT TRIM(OBJECT_KEY), LANGUAGE, 'UPLOAD.' || COALESCE(TEXT_ID, ''), TEXT FROM {upload_view} "
                     f"WHERE TRIM(COALESCE(TEXT, '')) <> ''")
    if not parts:
        parts.append("SELECT CAST(NULL AS VARCHAR) AS object_key, CAST(NULL AS VARCHAR) AS language, "
                     "CAST(NULL AS VARCHAR) AS source, CAST(NULL AS VARCHAR) AS text WHERE FALSE")
    con.execute("CREATE OR REPLACE TEMP VIEW attr_texts AS " + " UNION ALL ".join(parts))


def targets(con, session, tenant_id: str, version_id: str, module: str) -> list[dict]:
    """Characteristics that objects of a class usually hold (at least 5% of the class and at least 20 objects), with
    their allowed values, plus the structured fields of ``sap/attr_targets.yaml``."""
    _register(con, session, tenant_id, version_id, module)
    _build_sql_views(con, module, _languages(session, tenant_id), _class_types(session, tenant_id), None)
    have = {r[0] for r in con.execute("DESCRIBE attr_cabn").fetchall()}
    # A CABN extracted before a field was in the registry lacks it (never a failed run). The cautious reading stands
    # in: single-value when ATEIN is not held, so a second value is ambiguous and never proposed beside a stored one.
    cabn = ", ".join(f"c.{f}" if f in have else ("'X'" if f == "ATEIN" else "NULL") + f" AS {f}"
                     for f in ("ATINN", "ATNAM", "ATFOR", "ANZST", "ANZDZ", "MSEHI", "ATEIN", "ATSON", "ATINT"))
    rows = con.execute(f"SELECT {cabn} FROM attr_cabn c WHERE c.ATINN IN (SELECT ATINN FROM attr_expected)").fetchall()
    out = []
    flag = lambda v: str(v or "").strip().upper() in ("X", "1", "Y", "TRUE")  # noqa: E731
    vals: dict[str, list] = {}
    for atinn, atwrt, flv, flb in con.execute(
            "SELECT ATINN, ATWRT, TRY_CAST(ATFLV AS DOUBLE), TRY_CAST(ATFLB AS DOUBLE) FROM attr_cawn WHERE ATINN IN (SELECT ATINN FROM attr_expected)").fetchall():
        vals.setdefault(atinn, []).append((atwrt, flv, flb))
    for atinn, atnam, atfor, anzst, anzdz, msehi, atein, atson, atint in rows:
        v = vals.get(atinn, [])
        ranges = []
        for _w, lo, hi in v:
            if lo is not None and (float(lo) or float(hi or 0)):
                ranges.append((float(lo), float(hi) if hi is not None and float(hi) > float(lo) else float(lo)))
        out.append({"kind": "characteristic", "id": str(atinn).strip(), "name": str(atnam or "").strip(),
                    "format": str(atfor or "").strip().upper(), "length": int(anzst or 0), "decimals": int(anzdz or 0),
                    "unit": (str(msehi).strip() or None) if msehi else None, "single": flag(atein),
                    "additional": flag(atson), "intervals": flag(atint),
                    "values": [str(w).strip() for w, _a, _b in v if w and str(w).strip()], "ranges": ranges})
    return out + field_targets()


def mine_lexicon(con, session, tenant_id: str, version_id: str, module: str) -> int:
    """Token to value pairs from objects that already hold a value: at least 20 objects and 95% agreement."""
    _register(con, session, tenant_id, version_id, module)
    _build_sql_views(con, module, _languages(session, tenant_id), _class_types(session, tenant_id), None)
    rows = con.execute("""
        WITH tok AS (SELECT DISTINCT object_key, UNNEST(regexp_extract_all(UPPER(text), '[A-Z0-9][A-Z0-9./-]*')) AS token
                       FROM attr_texts),
             held AS (SELECT DISTINCT c.object_key, e.ATINN, e.val
                        FROM attr_cls_obj c JOIN attr_exist e ON e.raw = c.raw
                        JOIN attr_expected x ON x.ATINN = e.ATINN AND x.CLINT = c.CLINT WHERE e.val IS NOT NULL)
        SELECT h.ATINN, t.token, h.val, COUNT(*) FROM tok t JOIN held h USING (object_key)
         GROUP BY h.ATINN, t.token, h.val""").fetchall()
    entries = lexicon_entries((str(a).strip(), t.rstrip(".-/"), v, n) for a, t, v, n in rows)
    for e in entries:
        session.execute(text("""
            INSERT INTO attr_lexicon (tenant_id, module, target, token, value, support, confidence, source)
            VALUES (CAST(:t AS uuid), :m, :tg, :tok, :v, :s, :c, 'mined')
            ON CONFLICT (tenant_id, module, target, token) DO UPDATE
               SET value = EXCLUDED.value, support = EXCLUDED.support, confidence = EXCLUDED.confidence, updated_at = now()
             WHERE attr_lexicon.source = 'mined'"""),
                        {"t": tenant_id, "m": module, "tg": e["target"], "tok": e["token"], "v": e["value"],
                         "s": e["support"], "c": e["confidence"]})
    return len(entries)


def _index(tgts: list[dict]) -> dict:
    """Which characteristic can a text hold: those whose first allowed-value token occurs in it. Numeric and pattern
    targets are tried on every text. Only prunes work; ``parse`` decides."""
    first: dict[str, list[dict]] = {}
    always = []
    for t in tgts:
        if t["kind"] == "characteristic" and t["format"] == "CHAR":
            for tok in {next(iter(tokens(v)), ("", 0, 0))[0] for v in t["values"]}:
                if tok:
                    first.setdefault(tok, []).append(t)
        else:
            always.append(t)
    return {"first": first, "always": always, "by_id": {t["id"]: t for t in tgts}}


def _parse_text(text_: str, source: str, idx: dict, lex: dict, u: dict) -> list[dict]:
    """Stages 1 and 2 for one distinct text, once, whatever number of objects share it."""
    cand: dict[str, dict] = {}
    for tok, _a, _b in tokens(text_):
        for t in idx["first"].get(tok, ()):
            cand[t["id"]] = t
    cand.update({t["id"]: t for t in idx["always"]})
    out = []
    for t in cand.values():
        if t["kind"] == "field" and t["id"] == source:
            continue  # a field is not read from itself
        out += [{**c, "target": t["id"]} for c in parse(text_, t, u)]
    for tok, a, b in tokens(text_):
        for tg, val, conf in lex.get(tok, ()):
            t = idx["by_id"].get(tg)
            if t and valid(val, t):
                out.append({"target": tg, "value": val, "value_num": None, "unit": None, "start": a, "end": b,
                            "method": "lexicon", "conf": conf, "outcome": None})
    return out


def _model_stage(texts: list[dict], idx: dict, u: dict, tenant_id: str, cap: int, counts: dict) -> list[dict]:
    """Stage 3. ``texts``: ``{source, text, gap_targets}`` for texts where stages 1 and 2 found nothing for a gap. The
    model points at spans; each span goes through the stage 1 parser and is dropped unless it yields a valid value."""
    from api.services import aletheia_extract

    if aletheia_extract.target() is None:
        return []
    todo = sorted((x for x in texts if x["gap_targets"]), key=lambda x: -len(x["text"]))[:cap]
    out = []
    for lo in range(0, len(todo), aletheia_extract.BATCH):
        chunk = todo[lo:lo + aletheia_extract.BATCH]
        ids = sorted({t for x in chunk for t in x["gap_targets"] if t in idx["by_id"]})[:aletheia_extract.MAX_TARGETS_PER_TEXT]
        cands = [{"id": t, "name": idx["by_id"][t]["name"], "format": idx["by_id"][t]["format"],
                  "unit": idx["by_id"][t]["unit"], "values": idx["by_id"][t]["values"]} for t in ids]
        res = aletheia_extract.spans([{"text": x["text"], "field": x["source"] if "." in x["source"] else None} for x in chunk],
                                     cands, tenant_id)
        counts["model_sent"] += len(chunk)
        for x, found in zip(chunk, res):
            for r in found:
                got = parse(x["text"][r["start"]:r["end"]], idx["by_id"][r["target"]], u)
                if not got:
                    counts["model_rejected"] += 1
                    continue
                c = got[0]
                out.append({**c, "target": r["target"], "source": x["source"], "text": x["text"],
                            "start": r["start"] + c["start"], "end": r["start"] + c["end"], "method": "model_span",
                            "conf": PRIOR["model_span"]})
    return out


def _load_calibration(session, tenant_id: str, module: str) -> dict:
    return {(c["target"], c["method"]): c["confidence"] for c in calibration(session, tenant_id, module)
            if c["basis"] == "observed"}


def _context(text_: str, a: int, b: int) -> str:
    if len(text_) <= CONTEXT_CHARS:
        return text_
    lo = max(0, min(a - (CONTEXT_CHARS - (b - a)) // 2, len(text_) - CONTEXT_CHARS))
    return text_[lo:lo + CONTEXT_CHARS]


def _upload_views(con, session, tenant_id: str, module: str) -> str | None:
    import pyarrow.dataset as ds

    from api.config import settings
    from api.services import columnar

    files = session.execute(text("SELECT file_id::text FROM attr_sources WHERE tenant_id = CAST(:t AS uuid) AND module = :m"),
                            {"t": tenant_id, "m": module}).fetchall()
    if not files:
        return None
    parts = []
    for i, (fid,) in enumerate(files):
        try:
            dataset = ds.dataset(f"{settings.minio_bucket_uploads}/staging/{tenant_id}/{fid}.parquet", format="parquet",
                                 filesystem=columnar.filesystem())
        except Exception:  # noqa: BLE001 - one missing upload must not stop the run
            logger.warning("attribute upload source %s not readable", fid)
            continue
        con.register(f"attr_up_{i}", dataset)
        cols = {c.upper(): c for c in dataset.schema.names}
        parts.append(f"SELECT {cols.get('OBJECT_KEY', 'NULL')} AS OBJECT_KEY, {cols.get('LANGUAGE', 'NULL')} AS LANGUAGE, "
                     f"{cols.get('TEXT_ID', 'NULL')} AS TEXT_ID, {cols.get('TEXT', 'NULL')} AS TEXT FROM attr_up_{i}")
    if not parts:
        return None
    con.execute("CREATE OR REPLACE TEMP VIEW attr_upload AS " + " UNION ALL ".join(parts))
    return "attr_upload"


ARTEFACT_COLUMNS = ("object_key", "target_kind", "target", "target_name", "value", "value_num", "unit", "source",
                    "language", "span_start", "span_end", "span_text", "method", "confidence", "outcome", "existing_value")


def run(session, tenant_id: str, run_id: str) -> dict:
    """The whole pipeline for one queued run. Writes the Parquet artefact and the rows a person must see."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    from api.config import settings
    from api.services import columnar, storage

    r = session.execute(text("SELECT version_id::text, module FROM attr_extraction_runs WHERE id = CAST(:r AS uuid)"),
                        {"r": run_id}).fetchone()
    if r is None:
        raise LookupError(run_id)
    version_id, module = r
    session.execute(text("UPDATE attr_extraction_runs SET status = 'running' WHERE id = CAST(:r AS uuid)"), {"r": run_id})
    session.commit()
    counts: dict[str, Any] = {"texts": 0, "distinct_texts": 0, "gaps": 0, "proposed": 0, "review": 0, "conflict": 0, "ambiguous": 0,
              "unit_unknown": 0, "model_sent": 0, "model_rejected": 0, "by_method": {}, "left_in_artefact": 0}
    try:
        from api.services import aletheia_extract

        mt = aletheia_extract.target()
        auto = settings.attr_auto_confidence
        u = units()
        calib = _load_calibration(session, tenant_id, module)
        with columnar.connect(slot=True) as con:
            tgts = targets(con, session, tenant_id, version_id, module)
            mine_lexicon(con, session, tenant_id, version_id, module)
            session.commit()
            up = _upload_views(con, session, tenant_id, module)
            _build_sql_views(con, module, _languages(session, tenant_id), _class_types(session, tenant_id), up)
            idx = _index(tgts)
            lex: dict[str, list] = {}
            for tg, tok, val, conf in session.execute(text(
                    "SELECT target, token, value, confidence::float FROM attr_lexicon WHERE tenant_id = CAST(:t AS uuid) "
                    "AND module = :m AND enabled"), {"t": tenant_id, "m": module}).fetchall():
                lex.setdefault(tok.upper(), []).append((tg, val, conf))
            _pairs(con, tgts)
            counts["texts"] = (con.execute("SELECT COUNT(*) FROM attr_texts").fetchone() or (0,))[0]
            counts["gaps"] = (con.execute("SELECT COUNT(*) FROM attr_pairs WHERE existing IS NULL").fetchone() or (0,))[0]
            distinct = _distinct(con)
            counts["distinct_texts"] = len(distinct)
            parsed = _parse_all(distinct, idx, lex, u)
            if mt:
                _model_into(con, parsed, distinct, idx, u, tenant_id, counts)
            review: list[dict] = []
            with tempfile.NamedTemporaryFile(suffix=".parquet") as tmp:
                writer = pq.ParquetWriter(tmp.name, _artefact_schema())
                buf: list[dict] = []
                for obj, t, m in _merged(con, parsed, idx, u, auto, calib):
                    row = _artefact_row(obj, t, m)
                    counts[row["outcome"] if row["outcome"] in counts else "review"] += 1
                    counts["by_method"][row["method"]] = counts["by_method"].get(row["method"], 0) + 1
                    buf.append(row)
                    if row["outcome"] != "proposed":
                        ctx = _context(m["text"], m["start"], m["end"]) if row["span_text"] else None
                        review.append({**row, "context_text": ctx})
                    if len(buf) >= 50_000:
                        writer.write_table(pa.Table.from_pylist(buf, schema=_artefact_schema()))
                        buf = []
                if buf:
                    writer.write_table(pa.Table.from_pylist(buf, schema=_artefact_schema()))
                writer.close()
                data = Path(tmp.name).read_bytes()
        key = f"attrs/{tenant_id}/{run_id}/proposals.parquet"
        storage.upload_file(settings.minio_bucket_uploads, key, data, "application/octet-stream", suppress=False)
        sha = hashlib.sha256(data).hexdigest()
        review.sort(key=lambda x: -(x["confidence"] or 0))
        counts["left_in_artefact"] = max(0, len(review) - MAX_OPEN_ROWS)
        _insert_review(session, tenant_id, run_id, module, review[:MAX_OPEN_ROWS])
        session.execute(text("""UPDATE attr_extraction_runs SET status = 'done', counts = CAST(:c AS jsonb), object_key = :k,
                                sha256 = :s, model_kind = :mk, model_name = :mn, finished_at = now()
                                WHERE id = CAST(:r AS uuid)"""),
                        {"c": json.dumps(counts), "k": key, "s": sha, "r": run_id, "mk": mt["kind"] if mt else None,
                         "mn": mt["model"] if mt else None})
        session.commit()
        return {"status": "done", "counts": counts, "object_key": key}
    except Exception as e:  # noqa: BLE001
        session.rollback()
        session.execute(text("UPDATE attr_extraction_runs SET status = 'failed', error = :e, finished_at = now() "
                             "WHERE id = CAST(:r AS uuid)"), {"e": f"{type(e).__name__}: {str(e)[:300]}", "r": run_id})
        session.commit()
        raise


def _merged(con, parsed: list[dict], idx: dict, u: dict, auto: float, calib: dict):
    """Join parsed distinct texts back to the objects that have a pair to fill and merge per (object, target).
    Yields ``(object_key, target, merged candidate)``; streams, so the objects are never all in memory."""
    import pyarrow as pa

    from api.services import columnar

    con.register("attr_parsed", pa.Table.from_pylist(parsed, schema=_parsed_schema()))
    reader = columnar.stream(con, """
        SELECT p.object_key, p.target, p.existing, p.unit_value, t.language, d.source, d.text, d.value,
               d.value_num, d.unit, d."start" AS start, d."end" AS "end", d.method, d.conf, d.outcome
          FROM attr_pairs p JOIN attr_texts t ON t.object_key = p.object_key
          JOIN attr_parsed d ON d.source = t.source AND d.text = t.text AND d.target = p.target
         WHERE d.source <> p.target ORDER BY p.object_key, p.target""")
    rows = (row for batch in reader for row in batch.to_pylist())
    for (obj, tg), grp_it in itertools.groupby(rows, key=lambda x: (x["object_key"], x["target"])):
        grp = list(grp_it)
        t = idx["by_id"][tg]
        existing = [e for e in (grp[0]["existing"] or "").split("|") if e]
        cands = [{"value": g["value"], "value_num": g["value_num"], "unit": g["unit"], "start": g["start"], "end": g["end"],
                  "method": g["method"], "conf": g["conf"], "outcome": g["outcome"], "source": g["source"],
                  "language": g["language"], "text": g["text"]} for g in grp]
        for m in merge(cands, t, existing, grp[0]["unit_value"], u, auto, calib):
            yield obj, t, m


def _distinct(con) -> list[tuple]:
    """Distinct (source, text) of the objects that have a pair to fill: a text shared by 400 objects is one row."""
    return con.execute("""SELECT DISTINCT t.source, t.text FROM attr_texts t
                           WHERE t.object_key IN (SELECT object_key FROM attr_pairs)""").fetchall()


def _parse_all(distinct: list[tuple], idx: dict, lex: dict, u: dict) -> list[dict]:
    out: list[dict] = []
    for source, tx in distinct:
        out += [{**c, "source": source, "text": tx} for c in _parse_text(tx, source, idx, lex, u)]
    return out


def _parsed_schema():
    import pyarrow as pa

    return pa.schema([("source", pa.string()), ("text", pa.string()), ("target", pa.string()), ("value", pa.string()),
                      ("value_num", pa.float64()), ("unit", pa.string()), ("start", pa.int32()), ("end", pa.int32()),
                      ("method", pa.string()), ("conf", pa.float64()), ("outcome", pa.string())])


def _artefact_schema():
    import pyarrow as pa

    s, i, f = pa.string(), pa.int32(), pa.float64()
    return pa.schema([("object_key", s), ("target_kind", s), ("target", s), ("target_name", s), ("value", s),
                      ("value_num", f), ("unit", s), ("source", s), ("language", s), ("span_start", i), ("span_end", i),
                      ("span_text", s), ("method", s), ("confidence", f), ("outcome", s), ("existing_value", s)])


def _artefact_row(obj: str, t: dict, m: dict) -> dict:
    from checks.profiling import is_sensitive

    src = m.get("source") or ""
    hide = "." in src and src.split(".", 1)[0] != "UPLOAD" and is_sensitive(*src.split(".", 1))
    return {"object_key": obj, "target_kind": t["kind"], "target": t["id"], "target_name": t["name"], "value": m["value"],
            "value_num": m.get("value_num"), "unit": m.get("unit"), "source": src, "language": m.get("language"),
            "span_start": m["start"], "span_end": m["end"],
            "span_text": None if hide else m["text"][m["start"]:m["end"]], "method": m["method"],
            "confidence": round(m["conf"], 4), "outcome": m["outcome"], "existing_value": m.get("existing_value")}


def _columns(con, view: str) -> set[str]:
    """Columns of a registered view; empty when the version does not hold the table."""
    if not con.execute("SELECT 1 FROM duckdb_views() WHERE view_name = ?", [view]).fetchone():
        return set()
    return {r[0] for r in con.execute(f"DESCRIBE {view}").fetchall()}


def _pairs(con, tgts: list[dict]) -> None:
    """(object, target, stored value, record unit) for every expected characteristic of an object's classes and every
    structured field."""
    parts = ["""SELECT DISTINCT c.object_key, TRIM(e.ATINN) AS target, string_agg(DISTINCT x.val, '|') AS existing,
                      CAST(NULL AS VARCHAR) AS unit_value
                 FROM attr_cls_obj c JOIN attr_expected e ON e.CLINT = c.CLINT
                 LEFT JOIN attr_exist x ON x.raw = c.raw AND x.ATINN = e.ATINN
                GROUP BY c.object_key, e.ATINN"""]
    mara = _columns(con, "attr_mara")
    for t in tgts:
        if t["kind"] != "field" or t["field"] not in mara:
            continue
        f = t["field"]
        num = t["format"] in ("QUAN", "DEC", "CURR", "FLTP")
        ex = (f"CASE WHEN COALESCE(TRY_CAST({f} AS DOUBLE), 0) = 0 THEN NULL ELSE CAST(CAST({f} AS DOUBLE) AS VARCHAR) END"
              if num else f"NULLIF(TRIM(COALESCE({f}, '')), '')")
        un = f"NULLIF(TRIM({t['unit_field']}), '')" if t.get("unit_field") in mara else "NULL"
        parts.append(f"SELECT TRIM(MATNR), '{t['id']}', {ex}, {un} FROM attr_mara")
    con.execute("CREATE OR REPLACE TEMP TABLE attr_pairs AS " + " UNION ALL ".join(parts))


def _model_into(con, parsed: list[dict], distinct: list, idx: dict, u: dict, tenant_id: str, counts: dict) -> None:
    from api.config import settings

    have = {(p["source"], p["text"], p["target"]) for p in parsed}
    rows = con.execute("""
        SELECT t.source, t.text, list(DISTINCT p.target) FROM attr_texts t JOIN attr_pairs p USING (object_key)
         WHERE p.existing IS NULL AND p.target NOT LIKE '%.%' GROUP BY t.source, t.text""").fetchall()
    todo = [{"source": s, "text": tx, "gap_targets": sorted(g for g in gt if (s, tx, g) not in have)} for s, tx, gt in rows]
    parsed += _model_stage(todo, idx, u, tenant_id, settings.attr_model_max_texts, counts)


def _insert_review(session, tenant_id: str, run_id: str, module: str, rows: list[dict]) -> None:
    for lo in range(0, len(rows), 1000):
        chunk = [{k: r.get(k) for k in ("object_key", "target_kind", "target", "target_name", "value", "unit", "source",
                                         "language", "span_start", "span_end", "span_text", "context_text", "method",
                                         "confidence", "outcome", "existing_value")} for r in rows[lo:lo + 1000]]
        session.execute(text("""
            INSERT INTO attr_extractions (tenant_id, run_id, module, object_key, key_hash, target_kind, target, target_name,
                   value, unit, source, language, span_start, span_end, span_text, context_text, method, confidence,
                   outcome, existing_value)
            SELECT CAST(:t AS uuid), CAST(:r AS uuid), :m, x->>'object_key',
                   ledger_key_hash(CAST(:t AS uuid), :m, x->>'object_key'), x->>'target_kind', x->>'target',
                   x->>'target_name', x->>'value', x->>'unit', x->>'source', x->>'language',
                   (x->>'span_start')::int, (x->>'span_end')::int, x->>'span_text', x->>'context_text', x->>'method',
                   (x->>'confidence')::numeric, x->>'outcome', x->>'existing_value'
              FROM jsonb_array_elements(CAST(:rows AS jsonb)) x"""),
                        {"t": tenant_id, "r": run_id, "m": module, "rows": json.dumps(chunk)})


# ── reading ──────────────────────────────────────────────────────────────────


def calibration(session, tenant_id: str, module: str) -> list[dict]:
    """Per (target, method): the steward decisions and the confidence in use. Once there are 20 decisions it is the
    observed acceptance rate, Laplace smoothed (accepted + 1) / (decisions + 2); before that the prior."""
    rows = session.execute(text("""
        SELECT target, method,
               COUNT(*) FILTER (WHERE status IN ('accepted','corrected','rejected')) AS n,
               COUNT(*) FILTER (WHERE status = 'accepted') AS ok
          FROM attr_extractions WHERE tenant_id = CAST(:t AS uuid) AND module = :m GROUP BY target, method"""),
                           {"t": tenant_id, "m": module}).fetchall()
    out = []
    for tg, method, n, ok in rows:
        observed = n >= MIN_DECISIONS
        out.append({"target": tg, "method": method, "decisions": int(n), "accepted": int(ok),
                    "confidence": round((ok + 1) / (n + 2), 4) if observed else PRIOR.get(method),
                    "basis": "observed" if observed else "prior"})
    return out


_ITEM = ("id", "object_key", "target_kind", "target", "target_name", "value", "unit", "source", "language", "span_start",
         "span_end", "span_text", "context_text", "method", "confidence", "outcome", "existing_value", "status")


def _item(r: dict, basis: dict) -> dict:
    d = {k: r.get(k) for k in _ITEM}
    d["id"] = str(d["id"]) if d["id"] else None
    d["confidence"] = float(d["confidence"]) if d["confidence"] is not None else None
    d["confidence_basis"] = basis.get((d["target"], d["method"]), "prior")
    return d


def page(session, tenant_id: str, run_id: str, *, status="open", target=None, outcome=None, limit=50, after=None) -> dict:
    where = "tenant_id = CAST(:t AS uuid) AND run_id = CAST(:r AS uuid)"
    p: dict[str, Any] = {"t": tenant_id, "r": run_id}
    for col, v in (("status", status), ("target", target), ("outcome", outcome)):
        if v:
            where += f" AND {col} = :{col}"
            p[col] = v
    total = session.execute(text(f"SELECT COUNT(*) FROM attr_extractions WHERE {where}"), p).scalar()
    if after:
        c, i = after.split(":", 1)
        where += " AND (confidence < :ac OR (confidence = :ac AND id > CAST(:ai AS uuid)))"
        p.update(ac=c, ai=i)
    limit = max(1, min(limit, 200))
    rows = session.execute(text(f"SELECT {', '.join(_ITEM)} FROM attr_extractions WHERE {where} "
                                f"ORDER BY confidence DESC, id LIMIT {limit + 1}"), p).mappings().all()
    run_row = session.execute(text("SELECT module FROM attr_extraction_runs WHERE id = CAST(:r AS uuid)"), {"r": run_id}).fetchone()
    basis = {(c["target"], c["method"]): c["basis"] for c in calibration(session, tenant_id, run_row[0])} if run_row else {}
    items = [_item(dict(r), basis) for r in rows[:limit]]
    nxt = f"{rows[limit - 1]['confidence']}:{rows[limit - 1]['id']}" if len(rows) > limit else None
    return {"items": items, "next": nxt, "total": int(total)}


def for_object(session, tenant_id: str, module: str, object_key: str) -> list[dict]:
    """Rows a person must see or has decided, plus the proposed values in the newest run's artefact."""
    rows = session.execute(text(f"SELECT {', '.join(_ITEM)} FROM attr_extractions WHERE tenant_id = CAST(:t AS uuid) "
                                "AND module = :m AND object_key = :o ORDER BY created_at DESC"),
                           {"t": tenant_id, "m": module, "o": object_key}).mappings().all()
    basis = {(c["target"], c["method"]): c["basis"] for c in calibration(session, tenant_id, module)}
    out = [_item(dict(r), basis) for r in rows]
    run_row = session.execute(text("SELECT object_key FROM attr_extraction_runs WHERE tenant_id = CAST(:t AS uuid) AND module = :m "
                                   "AND status = 'done' AND object_key IS NOT NULL ORDER BY created_at DESC LIMIT 1"),
                              {"t": tenant_id, "m": module}).fetchone()
    if run_row:
        try:
            import pyarrow.dataset as ds

            from api.config import settings
            from api.services import columnar

            tbl = ds.dataset(f"{settings.minio_bucket_uploads}/{run_row[0]}", format="parquet", filesystem=columnar.filesystem()
                             ).to_table(filter=(ds.field("object_key") == object_key) & (ds.field("outcome") == "proposed"))
            out += [_item({**r, "id": None, "status": "open"}, basis) for r in tbl.to_pylist()]
        except Exception:  # noqa: BLE001 - the artefact is an aid; the rows above still answer
            logger.warning("attribute artefact not readable for %s", module)
    return out


# ── decisions ────────────────────────────────────────────────────────────────


def _stamp(conf: float | None) -> str:
    return "high" if (conf or 0) >= 0.9 else "medium" if (conf or 0) >= 0.7 else "low"


def remediation_item(module: str, r: dict, value: str, *, method_label: str | None = None, klart: str | None = None) -> dict:
    """The remediation item for one extraction. A characteristic is keyed like its AUSP row (object, characteristic
    internal number, class type) and writes ATWRT, or ATFLV for a number; a field is ``TABLE.FIELD`` of the object."""
    span = f' from "{r["span_text"]}"' if r.get("span_text") else ""
    basis = f'Extracted{span} by {r["method"]}, confidence {float(r.get("confidence") or 0):.2f}'
    if r["target_kind"] == "field":
        table, fld = r["target"].split(".", 1)
        key, field, check = f"MATNR={r['object_key']}", r["target"], f"ATTR:{r['target']}"
    else:
        num = str(value).replace(".", "", 1).replace("-", "", 1).isdigit() and r.get("unit") is not None
        table, fld = "AUSP", "ATFLV" if num else "ATWRT"
        key = f"OBJEK={r['object_key']}|ATINN={r['target']}|KLART={klart or _class_types()[0]}"
        field, check = f"AUSP.{fld}", f"ATTR:{r['target']}"
    return {"issue_id": None, "scope": "attribute_extraction", "module": module, "check_id": check, "record_key": key,
            "grain": table, "field": field, "current_value": r.get("existing_value"), "proposed_value": value,
            "proposal_source": "attribute_extraction", "confidence": _stamp(r.get("confidence")), "basis": basis}


def _allowed_values(session, tenant_id: str, run_id: str, atinn: str) -> list[str] | None:
    """Allowed values of one characteristic in the run's version, None when the table cannot be read."""
    try:
        from api.services import columnar

        v = session.execute(text("SELECT version_id::text FROM attr_extraction_runs WHERE id = CAST(:r AS uuid)"),
                            {"r": run_id}).scalar()
        with columnar.connect() as con:
            view = columnar.table_view(con, session, tenant_id, v, "CAWN", view="attr_cawn", bare=True)
            return [str(x[0]).strip() for x in con.execute(f"SELECT ATWRT FROM {view} WHERE TRIM(ATINN) = ?", [atinn]).fetchall() if x[0]]
    except Exception:  # noqa: BLE001
        return None


def _correction_ok(session, tenant_id: str, row: dict, corrected: dict) -> str | None:
    """A reason when a corrected value is refused. A characteristic value must be an allowed one."""
    v = str(corrected.get("value") or "").strip()
    if not v:
        return "empty_value"
    if row["target_kind"] == "field":
        t = next((x for x in field_targets() if x["id"] == row["target"]), None)
        return None if t is None or len(v) <= (t["length"] or 10**6) else "too_long"
    allowed_vals = _allowed_values(session, tenant_id, str(row["run_id"]), row["target"])
    if allowed_vals is None:
        return "cannot_validate"
    return None if not allowed_vals or _norm(v) in {_norm(a) for a in allowed_vals} else "not_allowed_value"


def decide(session, tenant_id: str, ids: list[str], action: str, corrected: dict | None, actor) -> dict:
    """accept | correct | reject. Accept and correct create items in one draft batch; a second person approves the
    batch (the Wave 1 capture trigger then writes the ledger row). Nothing is written to SAP."""
    from api.services import remediation

    if action not in ("accept", "correct", "reject"):
        raise ValueError("action")
    if action == "correct" and not (corrected and corrected.get("value")):
        raise ValueError("corrected value required")
    rows = {str(r["id"]): dict(r) for r in session.execute(text(
        "SELECT * FROM attr_extractions WHERE tenant_id = CAST(:t AS uuid) AND id = ANY(CAST(:ids AS uuid[]))"),
        {"t": tenant_id, "ids": ids}).mappings().all()}
    skipped: list[dict] = []
    items: list = []
    klart = _class_types(session, tenant_id)[0]
    done: list[tuple[dict, str | None]] = []
    seen: set[tuple] = set()
    for i in ids:
        r = rows.get(i)
        if r is None:
            skipped.append({"id": i, "reason": "not_found"})
        elif r["status"] != "open":
            skipped.append({"id": i, "reason": "already_decided"})
        elif action == "reject":
            done.append((r, None))
        elif (r["run_id"], r["object_key"], r["target"]) in seen:
            skipped.append({"id": i, "reason": "duplicate_target"})
        else:
            if action == "correct":
                assert corrected is not None  # checked at the top
                why = _correction_ok(session, tenant_id, r, corrected)
                if why:
                    skipped.append({"id": i, "reason": why})
                    continue
            seen.add((r["run_id"], r["object_key"], r["target"]))
            value = str((corrected or {})["value"]).strip() if action == "correct" else r["value"]
            done.append((r, value))
            items.append(remediation_item(r["module"], {**r, "unit": (corrected or {}).get("unit", r["unit"]) if action == "correct" else r["unit"]}, value,
                                         klart=klart))
    batch_id = None
    if items:
        b = remediation.store_batch(session, tenant_id, "Attribute extraction", json.dumps({"source": "attribute_extraction"}),
                                    items, getattr(actor, "id", None), getattr(actor, "label", None))
        batch_id = b["id"]
    status = {"accept": "accepted", "correct": "corrected", "reject": "rejected"}[action]
    for r, value in done:
        session.execute(text("""UPDATE attr_extractions SET status = :s, corrected_value = :cv, decided_by = CAST(:u AS uuid),
                                decided_by_label = :l, decided_at = now(),
                                item_id = (SELECT id FROM remediation_items WHERE batch_id = CAST(:b AS uuid)
                                            AND check_id = :ck AND record_key = :rk)
                                WHERE id = CAST(:id AS uuid)"""),
                        {"s": status, "cv": value if action == "correct" else None, "u": getattr(actor, "id", None),
                         "l": getattr(actor, "label", None), "id": str(r["id"]), "b": batch_id,
                         "ck": f"ATTR:{r['target']}", "rk": _record_key(r, klart)})
        if action != "reject":
            session.execute(text("""UPDATE attr_extractions SET status = 'superseded' WHERE tenant_id = CAST(:t AS uuid)
                                    AND run_id = CAST(:run AS uuid) AND key_hash = :kh AND target = :tg AND status = 'open'"""),
                            {"t": tenant_id, "run": str(r["run_id"]), "kh": r["key_hash"], "tg": r["target"]})
        if action == "correct" and value is not None:
            _learn(session, tenant_id, r, value)
    return {"updated": len(done), "skipped": skipped, "batch_id": batch_id}


def _record_key(r: dict, klart: str | None = None) -> str:
    return (f"MATNR={r['object_key']}" if r["target_kind"] == "field"
            else f"OBJEK={r['object_key']}|ATINN={r['target']}|KLART={klart or _class_types()[0]}")


def _learn(session, tenant_id: str, r: dict, value: str) -> None:
    """A corrected value that is itself a token of the text becomes a steward lexicon entry."""
    ctx = r.get("context_text") or ""
    if r["target_kind"] != "characteristic" or not ctx:
        return
    hit = next((t for t, _a, _b in tokens(ctx) if t == _norm(value)), None)
    if hit:
        session.execute(text("""
            INSERT INTO attr_lexicon (tenant_id, module, target, token, value, support, confidence, source)
            VALUES (CAST(:t AS uuid), :m, :tg, :tok, :v, 1, 0.95, 'steward')
            ON CONFLICT (tenant_id, module, target, token) DO UPDATE
               SET value = EXCLUDED.value, source = 'steward', enabled = true, updated_at = now()"""),
                        {"t": tenant_id, "m": r["module"], "tg": r["target"], "tok": hit, "v": value})


def accept_bulk(session, tenant_id: str, run_id: str, target: str, method: str, actor) -> dict:
    """Accept every proposed value of one (target, method) pair. Goes through the precision gate with source
    ``extractor``; ``rule_gate.GateRequired`` (route: 409 ``sample_review_required``) until a steward has judged a
    sample of 30 proposed values."""
    import pyarrow.dataset as ds

    from api.config import settings
    from api.services import columnar, remediation, rule_gate

    run_row = session.execute(text("SELECT module, object_key, sha256 FROM attr_extraction_runs "
                                   "WHERE id = CAST(:r AS uuid) AND status = 'done'"), {"r": run_id}).fetchone()
    if run_row is None or not run_row[1]:
        raise LookupError(run_id)
    module, key, sha = run_row
    rule_gate.require(session, tenant_id, rule_gate.Candidate(
        source="extractor", source_ref=f"{run_id}:{target}:{method}", module=module, rule_id=None,
        body={"kind": "attribute_bulk", "run_id": run_id, "target": target, "method": method, "artefact_sha256": sha}))
    tbl = ds.dataset(f"{settings.minio_bucket_uploads}/{key}", format="parquet", filesystem=columnar.filesystem()).to_table(
        filter=(ds.field("target") == target) & (ds.field("method") == method) & (ds.field("outcome") == "proposed"))
    if tbl.num_rows > BULK_MAX:
        return {"accepted": 0, "batch_id": None, "error": "too_many", "count": tbl.num_rows}
    rows = tbl.to_pylist()
    for lo in range(0, len(rows), 1000):  # a value already decided (or superseded) is not accepted again
        chunk = rows[lo:lo + 1000]
        done = {(o, tg) for o, tg in session.execute(text("""
            SELECT DISTINCT x->>'object_key', x->>'target'
              FROM jsonb_array_elements(CAST(:rows AS jsonb)) x
              JOIN attr_extractions e ON e.tenant_id = CAST(:t AS uuid) AND e.run_id = CAST(:r AS uuid)
               AND e.key_hash = ledger_key_hash(CAST(:t AS uuid), :m, x->>'object_key') AND e.target = x->>'target'
               AND e.status <> 'open'"""), {"rows": json.dumps([{"object_key": r["object_key"], "target": r["target"]} for r in chunk]),
                                            "t": tenant_id, "r": run_id, "m": module}).fetchall()}
        for r in chunk:
            r["_skip"] = (r["object_key"], r["target"]) in done
    rows = [r for r in rows if not r.pop("_skip")]
    klart = _class_types(session, tenant_id)[0]
    items = [remediation_item(module, {**r, "run_id": run_id}, r["value"], klart=klart) for r in rows]
    if not items:
        return {"accepted": 0, "decided": 0, "batch_id": None}
    b = remediation.store_batch(session, tenant_id, f"Attribute extraction, {target}", json.dumps({"source": "attribute_extraction"}),
                                items, getattr(actor, "id", None), getattr(actor, "label", None))
    decided = 0
    for lo in range(0, len(rows), 1000):
        decided += _decide_bulk(session, tenant_id, run_id, module, b["id"], rows[lo:lo + 1000], items[lo:lo + 1000], actor)
    return {"accepted": len(items), "decided": decided, "batch_id": b["id"]}


def _decide_bulk(session, tenant_id: str, run_id: str, module: str, batch_id: str, rows: list[dict], items: list[dict],
                 actor) -> int:
    """Decision rows for one chunk of a bulk accept, as ``decide`` writes them for one: an open row of the same value is
    accepted, a value that exists only in the artefact is inserted accepted, and the other open proposals for the same
    object and target become superseded. Linked to the remediation item the batch created for the value."""
    payload = json.dumps([{**{k: r.get(k) for k in ("object_key", "target_kind", "target", "target_name", "value", "unit", "source",
                                                      "language", "span_start", "span_end", "span_text", "method", "confidence",
                                                      "existing_value")},
                           "ck": it["check_id"], "rk": it["record_key"]} for r, it in zip(rows, items)])
    p = {"t": tenant_id, "r": run_id, "m": module, "b": batch_id, "rows": payload, "u": getattr(actor, "id", None),
         "l": getattr(actor, "label", None)}
    item = ("(SELECT id FROM remediation_items i WHERE i.batch_id = CAST(:b AS uuid) AND i.check_id = x->>'ck' "
            "AND i.record_key = x->>'rk' LIMIT 1)")
    n = session.execute(text(f"""
        UPDATE attr_extractions e SET status = 'accepted', decided_by = CAST(:u AS uuid), decided_by_label = :l,
               decided_at = now(), item_id = {item}
          FROM jsonb_array_elements(CAST(:rows AS jsonb)) x
         WHERE e.tenant_id = CAST(:t AS uuid) AND e.run_id = CAST(:r AS uuid) AND e.status = 'open'
           AND e.key_hash = ledger_key_hash(CAST(:t AS uuid), :m, x->>'object_key') AND e.target = x->>'target'
           AND e.method = x->>'method' AND e.value IS NOT DISTINCT FROM x->>'value'"""), p).rowcount
    n += session.execute(text(f"""
        INSERT INTO attr_extractions (tenant_id, run_id, module, object_key, key_hash, target_kind, target, target_name, value,
               unit, source, language, span_start, span_end, span_text, method, confidence, outcome, existing_value, status,
               decided_by, decided_by_label, decided_at, item_id)
        SELECT CAST(:t AS uuid), CAST(:r AS uuid), :m, x->>'object_key', ledger_key_hash(CAST(:t AS uuid), :m, x->>'object_key'),
               x->>'target_kind', x->>'target', x->>'target_name', x->>'value', x->>'unit', x->>'source', x->>'language',
               (x->>'span_start')::int, (x->>'span_end')::int, x->>'span_text', x->>'method', (x->>'confidence')::numeric,
               'review', x->>'existing_value', 'accepted', CAST(:u AS uuid), :l, now(), {item}
          FROM jsonb_array_elements(CAST(:rows AS jsonb)) x
         WHERE NOT EXISTS (SELECT 1 FROM attr_extractions e WHERE e.tenant_id = CAST(:t AS uuid) AND e.run_id = CAST(:r AS uuid)
               AND e.key_hash = ledger_key_hash(CAST(:t AS uuid), :m, x->>'object_key') AND e.target = x->>'target'
               AND e.method = x->>'method' AND e.value IS NOT DISTINCT FROM x->>'value')"""), p).rowcount
    session.execute(text("""
        UPDATE attr_extractions e SET status = 'superseded'
          FROM jsonb_array_elements(CAST(:rows AS jsonb)) x
         WHERE e.tenant_id = CAST(:t AS uuid) AND e.run_id = CAST(:r AS uuid) AND e.status = 'open'
           AND e.key_hash = ledger_key_hash(CAST(:t AS uuid), :m, x->>'object_key') AND e.target = x->>'target'"""), p)
    return n


def export(session, tenant_id: str, run_id: str) -> bytes:
    """Classification load file: the accepted and corrected characteristic values of a run."""
    rows = session.execute(text("""SELECT object_key, target, target_name, COALESCE(corrected_value, value) AS v, unit, decided_by_label
                                   FROM attr_extractions WHERE tenant_id = CAST(:t AS uuid) AND run_id = CAST(:r AS uuid)
                                   AND target_kind = 'characteristic' AND status IN ('accepted','corrected')
                                   ORDER BY object_key, target"""), {"t": tenant_id, "r": run_id}).fetchall()
    klart = _class_types(session, tenant_id)[0]
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["OBJECT_KEY", "KLART", "ATINN", "ATNAM", "VALUE", "UNIT", "DECIDED_BY"])
    for ok, tg, nm, v, un, by in rows:
        w.writerow([ok, klart, tg, nm, v, un or "", by or ""])
    return out.getvalue().encode("utf-8")


def _object_keys(record_keys: list[str]) -> set[str]:
    """The object keys an erasure names: a key as given, and the ``MATNR`` or ``OBJEK`` value of a ``FIELD=value|...`` key."""
    out = set(record_keys)
    for k in record_keys:
        for part in k.split("|"):
            f, _, v = part.partition("=")
            if v and f.strip().upper() in ("MATNR", "OBJEK"):
                out.add(v.strip())
    return out


def _erase_artefacts(session, tenant_id: str, keys: set[str]) -> int:
    """Rewrite each run artefact of the tenant that holds one of ``keys`` without those rows, replace the object, and update
    the run's sha256 and counts. A storage or Parquet failure propagates: the erasure fails, it is never reported done.
    A gate review that sampled the old file keeps its answers; its ``artefact_sha256`` no longer matches the run's.

    ponytail: each artefact is read whole (up to BULK_MAX-scale rows); stream by row group if a run outgrows memory."""
    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.parquet as pq

    from api.config import settings
    from api.services import storage

    n = 0
    for run_id, key in session.execute(text(
            "SELECT id::text, object_key FROM attr_extraction_runs WHERE tenant_id = CAST(:t AS uuid) "
            "AND object_key IS NOT NULL AND status = 'done'"), {"t": tenant_id}).fetchall():
        tbl = pq.read_table(io.BytesIO(storage.download_file(settings.minio_bucket_uploads, key)))
        hit = pc.is_in(tbl["object_key"], value_set=pa.array(sorted(keys), type=pa.string()))
        removed = int(pc.sum(hit.cast(pa.int64())).as_py() or 0)
        if not removed:
            continue
        kept = tbl.filter(pc.invert(hit))
        buf = io.BytesIO()
        pq.write_table(kept, buf)
        data = buf.getvalue()
        storage.upload_file(settings.minio_bucket_uploads, key, data, "application/octet-stream", suppress=False)
        by_method: dict[str, int] = {}
        for m in kept["method"].to_pylist():
            by_method[m] = by_method.get(m, 0) + 1
        outcomes = {o: 0 for o in ("proposed", "review", "conflict", "ambiguous", "unit_unknown")}
        for o in kept["outcome"].to_pylist():
            outcomes[o if o in outcomes else "review"] += 1
        session.execute(text("""UPDATE attr_extraction_runs SET sha256 = :s,
                                counts = counts || CAST(:c AS jsonb) WHERE id = CAST(:r AS uuid)"""),
                        {"s": hashlib.sha256(data).hexdigest(), "r": run_id,
                         "c": json.dumps({**outcomes, "by_method": by_method, "artefact_rows": kept.num_rows})})
        n += removed
    return n


def erase_subject(session, tenant_id: str, record_keys: list[str]) -> int:
    """Null the keys and texts of rows about the subject's records (the keys are matched by keyed hash), and remove the
    subject's rows from every stored run artefact. Returns the number of review rows nulled."""
    mods = [m for (m,) in session.execute(text("SELECT DISTINCT module FROM attr_extractions WHERE tenant_id = CAST(:t AS uuid)"),
                                          {"t": tenant_id}).fetchall()]
    n = 0
    for m in mods:
        for k in record_keys:
            n += session.execute(text("""UPDATE attr_extractions SET object_key = NULL, span_text = NULL, context_text = NULL,
                                         existing_value = NULL WHERE tenant_id = CAST(:t AS uuid) AND module = :m
                                         AND key_hash = ledger_key_hash(CAST(:t AS uuid), :m, :k)"""),
                                 {"t": tenant_id, "m": m, "k": k}).rowcount
    _erase_artefacts(session, tenant_id, _object_keys(record_keys))
    return n
