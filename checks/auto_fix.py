"""Deterministic auto-cleansing: a rule's ``auto_fix`` turns a failing record into a
corrected value with a confidence (docs/rules/auto-fix.md).

``propose(rule, record, refs)`` runs the rule's step pipeline on one record.
``proposals(...)`` runs it over a frame's failing rows and keeps only values the
rule itself accepts (the rule is re-evaluated on the corrected rows).
Legacy ``fix_value`` (scalar or map) is sugar for ``set`` / ``map``.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

import numpy as np
import pandas as pd

from checks.base import reraise_soft_limit

CONFIDENCE = ("high", "medium", "low")
LEGACY_CONFIDENCE = "medium"  # fix_value is a steward-authored default, never bulk auto-approved
BLANK, OTHER = "__blank__", "__other__"

# op -> {param: (type, required)}
OPS: dict[str, dict[str, tuple[type | tuple, bool]]] = {
    "strip": {}, "collapse_spaces": {}, "upper": {}, "lower": {}, "title": {},
    "pad_left": {"width": (int, True), "char": (str, False)},
    "strip_leading_zeros": {},
    "regex_replace": {"pattern": (str, True), "repl": (str, True)},
    "truncate": {"width": (int, True)},
    "map": {"values": (dict, True)},
    "set": {"value": ((str, int, float), True)},
    "copy": {"from": (str, True)},
    "lookup": {"table": (str, True), "match": (dict, True), "value": (str, True)},
    "date_format": {"to": (str, True)},
    "gtin_check_digit": {},
    # the country's standard postcode layout (api/services/contact_verify)
    "postcode": {"country_field": (str, True)},
    # the one allowed code equal to the value ignoring case and surrounding space,
    # else (digits only) ignoring SAP leading zeros (ALPHA conversion)
    "snap": {"values": (list, True)},
    # the first safe reshaping (case, inner spaces, separators, zero padding) matching the pattern
    "conform": {"pattern": (str, True)},
    # fill a blank with the value its peers sharing the determinant almost always hold
    "impute_peer": {"determinant": (str, True), "min_confidence": (float, False), "min_support": (int, False)},
}

# impute_peer floors, the same as house-rule mining (checks/house_rules.py): a dependency proposes a value
# only when it holds for at least 95% of the peers overall and inside the record's own group, and the
# group has at least 200 peers. At 99% and above on both the proposal is rated high, otherwise medium.
PEER_MIN_CONFIDENCE = 0.95
PEER_MIN_SUPPORT = 200
PEER_HIGH = 0.99
MAX_DETERMINANTS = 3  # a composite determinant names 2-3 columns; the single columns are the fallback
KEY_SEP = "|"  # joins the values of a composite determinant into a group key
DISPUTED = "__disputed__"
_PEERS = "__peers__"  # key in the refs passed to _apply that carries the peer statistics

# ponytail: per-rule cap on proposals computed in one run; raise with findings.record_fixes storage
MAX_PROPOSALS = 10_000

_COLUMN = re.compile(r"^[A-Za-z][A-Za-z0-9_/]*\.[A-Za-z][A-Za-z0-9_/]*$")
# quoted / backticked spans pass through; a bare TABLE.FIELD is backticked for df.eval
_GUARD_TOKEN = re.compile(r"('[^']*'|\"[^\"]*\"|`[^`]+`)|\b([A-Z][A-Z0-9_]*\.[A-Za-z][A-Za-z0-9_]*)\b")
_DATE_FORMATS = ("%Y%m%d", "%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y", "%Y/%m/%d", "%d-%m-%Y",
                 "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%SZ", "%d %b %Y", "%d %B %Y")
_SF_DATE = re.compile(r"^/Date\((-?\d+)(?:[+-]\d+)?\)/$")


def _spec(rule: dict) -> Optional[dict]:
    """The rule's auto_fix, with legacy fix_value desugared; None when it has neither."""
    if rule.get("auto_fix"):
        return rule["auto_fix"]
    fv = rule.get("fix_value")
    if fv is None:
        return _domain_snap(rule) or _regex_conform(rule) or _equal_copy(rule)
    step = {"op": "map", "values": fv} if isinstance(fv, dict) else {"op": "set", "value": fv}
    return {"steps": [step], "confidence": LEGACY_CONFIDENCE}


def _domain_snap(rule: dict) -> Optional[dict]:
    """Implicit fix for a domain or referential rule: snap a case, spacing or
    leading-zero variant onto its one allowed code."""
    live = rule.get("_live_reference")
    if rule.get("check_class") == "domain_value_check":
        allowed = live if live is not None else rule.get("allowed_values") or rule.get("_ddic_fixed")
    elif rule.get("check_class") == "referential_check" and rule.get("multi_value") != "chars":
        allowed = live if live is not None else rule.get("reference_values")
    else:
        return None
    if not allowed:
        return None
    return {"steps": [{"op": "snap", "values": sorted(str(v).strip() for v in allowed)}], "confidence": "high"}


def _regex_conform(rule: dict) -> Optional[dict]:
    """Implicit fix for a regex rule: reshape case, spacing, separators or zero padding to match."""
    if rule.get("check_class") != "regex_check" or not isinstance(rule.get("pattern"), str):
        return None
    return {"steps": [{"op": "conform", "pattern": rule["pattern"]}], "confidence": "medium"}


_NOT_EQUAL = re.compile(r"^\s*`([^`]+)`\s*!=\s*`([^`]+)`\s*$")


def _equal_copy(rule: dict) -> Optional[dict]:
    """Implicit fix for a cross-field rule that fails when the field differs from another column
    (`A` != `B`): propose the other column's value. Self-verification keeps it only where it passes."""
    if rule.get("check_class") != "cross_field_check" or not isinstance(rule.get("fail_when"), str):
        return None
    m = _NOT_EQUAL.match(rule["fail_when"])
    field = rule.get("field")
    if not m or field not in m.groups() or m.group(1) == m.group(2):
        return None
    other = m.group(2) if m.group(1) == field else m.group(1)
    return {"steps": [{"op": "copy", "from": other}], "confidence": "medium"} if _COLUMN.match(other) else None


_SEPARATORS = re.compile(r"[\s\-./_]+")


def _conform(pattern: str, v: str) -> Optional[str]:
    try:
        rx = re.compile(pattern)
    except re.error:
        return None
    v = v.strip()
    bases = list(dict.fromkeys([v, re.sub(r"\s+", "", v), _SEPARATORS.sub("", v)]))
    for b in bases:
        for c in (b, b.upper(), b.lower()):
            if c != v and rx.match(c):
                return c
    digits = _SEPARATORS.sub("", v)
    if digits.isdigit():
        for width in range(len(digits) + 1, 19):
            if rx.match(digits.zfill(width)):
                return digits.zfill(width)
    return None


def enabled(rule: dict) -> bool:
    return _spec(rule) is not None


# ── validation ───────────────────────────────────────────────────────────────


def _guard(expr: str) -> str:
    return _GUARD_TOKEN.sub(lambda m: m.group(1) or f"`{m.group(2)}`", expr)


def _guard_columns(expr: str) -> list[str]:
    return list(dict.fromkeys(re.findall(r"`([^`]+)`", _guard(expr))))


def columns(rule: dict) -> list[str]:
    """Record columns auto_fix reads besides the rule's field (guard, copy, lookup match)."""
    spec = _spec(rule) or {}
    cols: list[Any] = _guard_columns(spec["when"]) if isinstance(spec.get("when"), str) else []
    for s in spec.get("steps") or []:
        if isinstance(s, dict) and s.get("op") == "copy":
            cols.append(s.get("from"))
        if isinstance(s, dict) and s.get("op") == "lookup":
            cols += list((s.get("match") or {}).values())
        if isinstance(s, dict) and s.get("op") == "postcode":
            cols.append(s.get("country_field"))
        if isinstance(s, dict) and s.get("op") == "impute_peer":
            cols.extend(determinants(s))
    return [c for c in dict.fromkeys(cols) if isinstance(c, str) and _COLUMN.match(c)]


def determinants(step: dict) -> list[str]:
    """The TABLE.FIELD columns of an impute_peer step's determinant: one, or a comma-separated composite."""
    det = step.get("determinant")
    return [d.strip() for d in det.split(",")] if isinstance(det, str) else []


def reference_columns(rule: dict) -> list[str]:
    """Reference-table columns ``lookup`` reads (kept by extraction column pruning)."""
    out = []
    for s in (rule.get("auto_fix") or {}).get("steps") or []:
        if isinstance(s, dict) and s.get("op") == "lookup" and isinstance(s.get("match"), dict):
            out += [f"{s.get('table')}.{f}" for f in [*s["match"], s.get("value")]]
    return out


def validate_auto_fix(rule: dict) -> list[str]:
    """Errors in the rule's ``auto_fix`` block; [] when valid or absent."""
    spec = rule.get("auto_fix")
    if spec is None:
        return []
    rid = rule.get("id", "?")
    if not isinstance(spec, dict):
        return [f"{rid}: auto_fix must be a mapping"]
    errors = [f"{rid}: auto_fix: unknown key '{k}'" for k in spec if k not in ("when", "steps", "confidence")]
    if rule.get("fix_value") is not None:
        errors.append(f"{rid}: auto_fix and fix_value are exclusive (fix_value is sugar for auto_fix)")
    if not rule.get("field"):
        errors.append(f"{rid}: auto_fix needs the rule's field")
    if spec.get("confidence") not in CONFIDENCE:
        errors.append(f"{rid}: auto_fix.confidence must be one of {', '.join(CONFIDENCE)}")
    if "when" in spec:
        if not isinstance(spec["when"], str) or not spec["when"].strip():
            errors.append(f"{rid}: auto_fix.when must be a non-empty expression")
        else:
            cols = _guard_columns(spec["when"])
            try:
                pd.DataFrame({c: pd.Series(dtype="string") for c in cols}).eval(_guard(spec["when"]), engine="python")
            except Exception as e:
                errors.append(f"{rid}: auto_fix.when does not parse: {e}")
    steps = spec.get("steps")
    if not isinstance(steps, list) or not steps:
        return errors + [f"{rid}: auto_fix.steps must be a non-empty list"]
    for n, step in enumerate(steps, 1):
        where = f"{rid}: auto_fix.steps[{n}]"
        if not isinstance(step, dict) or step.get("op") not in OPS:
            errors.append(f"{where}: unknown op {step.get('op') if isinstance(step, dict) else step!r}")
            continue
        params = OPS[step["op"]]
        errors += [f"{where}: {step['op']} has unknown parameter '{k}'" for k in step if k != "op" and k not in params]
        for k, (typ, required) in params.items():
            if k not in step:
                if required:
                    errors.append(f"{where}: {step['op']} needs '{k}'")
            elif not isinstance(step[k], typ) or isinstance(step[k], bool):
                errors.append(f"{where}: {step['op']}.{k} has the wrong type")
        if step["op"] in ("pad_left", "truncate") and isinstance(step.get("width"), int) and step["width"] <= 0:
            errors.append(f"{where}: width must be positive")
        if step["op"] == "pad_left" and len(step.get("char", "0")) != 1:
            errors.append(f"{where}: pad_left.char must be one character")
        if step["op"] == "regex_replace" and isinstance(step.get("pattern"), str):
            try:
                re.compile(step["pattern"])
            except re.error as e:
                errors.append(f"{where}: bad pattern: {e}")
        if step["op"] == "copy" and isinstance(step.get("from"), str) and not _COLUMN.match(step["from"]):
            errors.append(f"{where}: copy.from must be TABLE.FIELD")
        if step["op"] == "impute_peer":
            dets = determinants(step)
            if dets and not (len(dets) <= MAX_DETERMINANTS and all(_COLUMN.match(d) for d in dets)):
                errors.append(f"{where}: impute_peer.determinant must be TABLE.FIELD, or up to {MAX_DETERMINANTS} "
                              "of them separated by commas")
            if isinstance(step.get("min_confidence"), float) and not 0.5 < step["min_confidence"] <= 1.0:
                errors.append(f"{where}: impute_peer.min_confidence must be above 0.5 and at most 1")
            if isinstance(step.get("min_support"), int) and step["min_support"] < 1:
                errors.append(f"{where}: impute_peer.min_support must be positive")
        if step["op"] == "lookup" and isinstance(step.get("match"), dict):
            if not step["match"] or not all(isinstance(v, str) and _COLUMN.match(v) for v in step["match"].values()):
                errors.append(f"{where}: lookup.match must map lookup fields to record TABLE.FIELD columns")
        if step["op"] == "date_format" and isinstance(step.get("to"), str):
            try:
                datetime(2000, 1, 2).strftime(step["to"])
            except ValueError as e:
                errors.append(f"{where}: bad date format: {e}")
    return errors


# ── ops ──────────────────────────────────────────────────────────────────────


def _text(v: Any) -> Optional[str]:
    if v is None or (not isinstance(v, str) and pd.isna(v)):
        return None
    return str(v)


def _map(values: dict, cur: str) -> Optional[str]:
    key = cur.strip()
    hit = values[BLANK] if key == "" and BLANK in values else values.get(key, values.get(OTHER))
    return _text(hit)


def _date(v: str, to: str) -> Optional[str]:
    v = v.strip()
    if v in ("", "00000000"):
        return None
    sf = _SF_DATE.match(v)
    if sf:
        return (datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(milliseconds=int(sf.group(1)))).strftime(to)
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(v, fmt).strftime(to)
        except ValueError:
            continue
    return None


def gtin_check_digit(v: str) -> Optional[str]:
    """``v`` with its GS1 mod-10 check digit recomputed (EAN-8, UPC-12, EAN-13, GTIN-14)."""
    v = v.strip()
    if not v.isdigit() or len(v) not in (8, 12, 13, 14):
        return None
    body = v[:-1]
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body)))
    return body + str((10 - total % 10) % 10)


_INDEX: dict[tuple, tuple[pd.DataFrame, dict]] = {}


def _lookup(step: dict, record: dict, refs: dict) -> Optional[str]:
    table = step["table"]
    ref = (refs or {}).get(table)
    if ref is None:
        return None
    fields = [f"{table}.{f}" for f in step["match"]]
    target = f"{table}.{step['value']}"
    if any(c not in ref.columns for c in fields + [target]):
        return None
    ck = (table, tuple(fields), target)
    cached = _INDEX.get(ck)
    if cached is None or cached[0] is not ref:  # rebuilt when the reference frame changes
        rows = ref[fields + [target]].astype("string").apply(lambda s: s.str.strip()).dropna()
        idx: dict[tuple, set] = {}
        for *k, val in rows.itertuples(index=False):
            idx.setdefault(tuple(k), set()).add(val)
        if len(_INDEX) > 64:
            _INDEX.clear()
        _INDEX[ck] = cached = (ref, idx)
    key = tuple((_text(record.get(c)) or "").strip() for c in step["match"].values())
    vals = cached[1].get(key, set())
    return next(iter(vals)) if len(vals) == 1 else None  # absent or ambiguous: no proposal


def _snap_index(step: dict) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """Casefold and digits-without-leading-zeros indexes of a snap step's codes, built once per step."""
    if "_index" not in step:
        exact: dict[str, set[str]] = {}
        zero: dict[str, set[str]] = {}
        for a in step["values"]:
            exact.setdefault(a.casefold(), set()).add(a)
            if a.isdigit():
                zero.setdefault(a.lstrip("0"), set()).add(a)
        step["_index"] = (exact, zero)
    return step["_index"]


def _apply(step: dict, v: str, record: dict, refs: dict) -> Optional[str]:
    op = step["op"]
    if op == "strip":
        return v.strip()
    if op == "collapse_spaces":
        return re.sub(r"\s+", " ", v)
    if op in ("upper", "lower", "title"):
        return getattr(v, op)()
    if op == "pad_left":
        return v.rjust(step["width"], step.get("char", "0"))
    if op == "strip_leading_zeros":
        return v.lstrip("0")
    if op == "regex_replace":
        return re.sub(step["pattern"], step["repl"], v)
    if op == "truncate":
        return v[: step["width"]]
    if op == "map":
        return _map(step["values"], v)
    if op == "set":
        return _text(step["value"])
    if op == "copy":
        return _text(record.get(step["from"]))
    if op == "lookup":
        return _lookup(step, record, refs)
    if op == "date_format":
        return _date(v, step["to"])
    if op == "gtin_check_digit":
        return gtin_check_digit(v)
    if op == "conform":
        return _conform(step["pattern"], v)
    if op == "snap":
        exact, zero = _snap_index(step)
        key = v.strip().casefold()
        hits = exact.get(key) or (zero.get(key.lstrip("0")) if key.isdigit() else None) or ()
        return next(iter(hits)) if len(hits) == 1 else None  # unknown or ambiguous: no proposal
    if op == "impute_peer":
        if v.strip():
            return None  # only a blank is imputed; a filled value is a person's call
        peer = _peer_for(step, record, refs)
        return peer["value"] if peer else None  # no peers (single record), weak dependency or disagreement
    if op == "postcode":
        from api.services import contact_verify as cv

        return cv.postcode(v, _text(record.get(step["country_field"])))[1]
    raise ValueError(f"unknown auto_fix op '{op}'")


def _steps(spec: dict, field: str, record: dict, refs: dict) -> Optional[tuple[str, str]]:
    current = _text(record.get(field))
    v = current or ""
    for step in spec["steps"]:
        out = _apply(step, v, record, refs)
        if out is None or (out == "" and v != ""):
            return None  # a step that cannot produce a value: no proposal
        v = out
    if v == "" or v == current:
        return None
    return v, spec.get("confidence", LEGACY_CONFIDENCE)


def _peer_key(values: list[Any]) -> Optional[str]:
    """The group key of a record's determinant values; None when any is blank."""
    vals = [(_text(v) or "").strip() for v in values]
    return KEY_SEP.join(vals) if all(vals) else None


def _peer_for(step: dict, record: dict, refs: dict) -> Optional[dict]:
    """The peer group a record falls in: the composite determinant's group when it holds, else the first single
    column whose group holds. A composite group that exists but disagrees is final: its peers contradict the
    coarser value, so nothing is proposed."""
    peers = (refs or {}).get(_PEERS, {})
    cols = determinants(step)
    for det in ([step["determinant"]] if len(cols) > 1 else []) + cols:
        stats = peers.get(det) or {}
        key = _peer_key([record.get(c) for c in determinants({"determinant": det})])
        if key is None:
            continue
        if key in stats.get(DISPUTED, ()):
            return None
        if key in stats:
            return stats[key]
    return None


def peer_groups(df: pd.DataFrame, determinant: str, field: str, min_confidence: float = PEER_MIN_CONFIDENCE,
                min_support: int = PEER_MIN_SUPPORT, disputed: Optional[set] = None) -> dict[str, dict]:
    """For each determinant value whose peers agree on ``field``: the value they hold and the evidence.

    Peers are the records with both columns filled. A group qualifies when it has at least ``min_support``
    peers and one value (a strict mode, no tie) covers at least ``min_confidence`` of them; the dependency
    as a whole must also hold at ``min_confidence`` across every group large enough to count, otherwise no
    group qualifies. Each entry carries value, count, peers, share (the peer agreement), the overall confidence,
    a high/medium label and the basis sentence shown to the steward.

    ``determinant`` may be a comma-separated composite of up to MAX_DETERMINANTS columns; its key is the values
    joined by KEY_SEP and every value must be filled. ``disputed``, when given, collects the keys of groups that
    have the support but whose peers disagree."""
    dets = determinants({"determinant": determinant})
    if not dets or field not in df.columns or any(d not in df.columns for d in dets):
        return {}
    a = df[dets[0]].astype("string").str.strip()
    for d in dets[1:]:
        a = a.str.cat(df[d].astype("string").str.strip(), sep=KEY_SEP)
    b = df[field].astype("string").str.strip()
    both = a.notna() & b.notna() & (a != "") & (b != "")
    if not both.any():
        return {}
    counts = pd.DataFrame({"a": a[both], "b": b[both]}).value_counts()
    groups: dict[str, dict] = {}
    for key, sub in counts.groupby(level=0, sort=False):
        n = int(sub.sum())
        if n < min_support:
            continue
        top = sub.sort_values(ascending=False)
        tie = len(top) > 1 and int(top.iloc[1]) == int(top.iloc[0])
        groups[str(key)] = {"value": None if tie else str(top.index[0][1]), "count": int(top.iloc[0]), "peers": n}
    total = sum(g["peers"] for g in groups.values())
    overall = sum(g["count"] for g in groups.values()) / total if total else 0.0
    if overall < min_confidence:
        return {}  # the dependency is too weak to impute from
    det = ",".join(d.split(".", 1)[-1] for d in dets)
    dep = field.split(".", 1)[-1]
    out = {}
    for key, g in groups.items():
        share = g["count"] / g["peers"]
        if g["value"] is None or share < min_confidence:
            if disputed is not None:
                disputed.add(key)
            continue  # this group's peers disagree
        out[key] = {**g, "share": share, "overall": overall,
                    "confidence": "high" if min(share, overall) >= PEER_HIGH else "medium",
                    "basis": f"{det}={key.replace(KEY_SEP, '/')} -> {dep} {g['value']} in {g['count']:,} of {g['peers']:,} peers"}
    return out


def _copy_basis(src: str, source_value: str, value: str) -> str:
    """The evidence sentence of a value taken from another column of the same record."""
    if source_value.strip() == value:
        return f"Taken from {src} ({value}) on the same record"
    return f"Derived from {src} ({source_value.strip()}): {value}"


def _peer_refs(spec: dict, field: str, df: pd.DataFrame, refs: dict) -> dict:
    """``refs`` plus the peer statistics of every impute_peer step, computed over the whole frame."""
    steps = [s for s in spec["steps"] if isinstance(s, dict) and s.get("op") == "impute_peer"]
    if not steps:
        return refs
    peers: dict[str, dict] = {}
    for s in steps:
        lo, sup = float(s.get("min_confidence", PEER_MIN_CONFIDENCE)), int(s.get("min_support", PEER_MIN_SUPPORT))
        cols = determinants(s)
        for det in dict.fromkeys([s["determinant"], *cols]):  # the composite first, then each single fallback
            if det in peers:
                continue
            off: set = set()
            peers[det] = peer_groups(df, det, field, lo, sup, off)
            peers[det][DISPUTED] = off  # type: ignore[assignment]
    return {**refs, _PEERS: peers}


def _guard_mask(expr: str, df: pd.DataFrame) -> pd.Series:
    from checks.types.cross_field_check import typed
    cols = _guard_columns(expr)
    if any(c not in df.columns for c in cols):
        return pd.Series(False, index=df.index)  # guard column not extracted: never fires
    out = typed(df, cols).eval(_guard(expr), engine="python")
    out = out if isinstance(out, pd.Series) else pd.Series(out, index=df.index)
    return out.astype("boolean").fillna(False).astype(bool)


# ── public API ───────────────────────────────────────────────────────────────


def propose(rule: dict, record: dict, refs: dict | None = None) -> Optional[tuple[str, str]]:
    """``(proposed value, confidence)`` for one record (``{"TABLE.FIELD": value}``), or None.

    ``refs`` maps table name to its frame (``TableFrames.frames``) for ``lookup``."""
    spec, field = _spec(rule), rule.get("field")
    if spec is None or not field:
        return None
    if spec.get("when") and not _guard_mask(spec["when"], pd.DataFrame([record])).iloc[0]:
        return None
    return _steps(spec, field, record, refs or {})


def proposals(rule: dict, df: pd.DataFrame, rows: pd.Series, refs: dict | None = None,
              evaluate: Callable[[pd.DataFrame], Any] | None = None,
              basis: dict[int, str] | None = None,
              agreement: dict[int, float] | None = None) -> dict[int, tuple[str, str]]:
    """Self-verified proposals for ``df``'s ``rows`` (bool mask): ``{position: (value, confidence)}``.

    ``evaluate`` is the rule's check (``BaseCheck.evaluate``); the corrected frame is
    re-evaluated and any proposal whose row still fails is dropped. Without
    ``evaluate`` proposals are unverified. When ``basis`` is a dict it is filled with
    the evidence sentence for each proposal that has one (impute_peer), by position;
    an imputed proposal takes its confidence from the peer evidence, not the spec. When ``agreement`` is a dict
    it is filled with the peer agreement share (0..1) of each imputed proposal, the figure
    ``fix_calibration.score_for`` turns into a score."""
    spec, field = _spec(rule), rule.get("field")
    if spec is None or not field or field not in df.columns:
        return {}
    refs = _peer_refs(spec, field, df, refs or {})
    peer_steps = [s for s in spec["steps"] if isinstance(s, dict) and s.get("op") == "impute_peer"]
    pos = np.flatnonzero(np.asarray(rows, dtype=bool))[:MAX_PROPOSALS]
    sub = df.iloc[pos]
    guard = _guard_mask(spec["when"], sub).to_numpy() if spec.get("when") else np.ones(len(sub), bool)
    out = {}
    # only the columns _steps reads: a record of every scoped column cost seconds per rule
    read = {field} | {c for st in spec["steps"] for c in
                      [st.get("from"), st.get("country_field"), *determinants(st),
                       *(st.get("match") or {}).values()]}
    why: dict[int, str] = {}
    shares: dict[int, float] = {}
    for p, ok, rec in zip(pos, guard, sub[[c for c in sub.columns if c in read]].to_dict("records")):
        hit = _steps(spec, field, rec, refs) if ok else None
        if hit and not peer_steps:
            src = next((st["from"] for st in spec["steps"] if st.get("op") == "copy"), None)
            if src:
                why[int(p)] = _copy_basis(src, _text(rec.get(src)) or "", hit[0])
        if hit and peer_steps:
            g = _peer_for(peer_steps[-1], rec, refs)
            if g:
                hit, why[int(p)] = (hit[0], g["confidence"]), g["basis"]
                shares[int(p)] = g["share"]
        if hit:
            out[int(p)] = hit
    if not out or evaluate is None:
        if basis is not None:
            basis.update(why)
        if agreement is not None:
            agreement.update(shares)
        return out
    fixed = df[field].astype(object).to_numpy(copy=True)
    for p, (v, _) in out.items():
        fixed[p] = v
    try:
        ev = evaluate(df.assign(**{field: fixed}))
    except Exception as e:
        reraise_soft_limit(e)
        return {}  # cannot verify: never propose blind
    if ev is None:
        return {}
    still = np.asarray(ev.failing, dtype=bool)
    kept = {p: v for p, v in out.items() if not still[p]}
    if basis is not None:
        basis.update({p: why[p] for p in kept if p in why})
    if agreement is not None:
        agreement.update({p: shares[p] for p in kept if p in shares})
    return kept
