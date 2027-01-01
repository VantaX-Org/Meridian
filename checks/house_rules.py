"""Learned house rules: implicit rules a tenant's own data follows for at least 95%
of records, mined deterministically chunk by chunk, proposed for human approval.

Kinds
  dependency  A decides B: every frequent A value maps to one B value.
  value_set   A limits B: every frequent A value maps to at most 5 B values.
  format      B's dominant shape (letter A, digit 9) as an anchored regex.
  range       numeric B per group A: [p2.5, p97.5] widened by 10% of the span.
  required    B is filled on at least 95% (and under 100%) of rows: null_check.
  unique      B is a candidate key: at least 95% of its filled rows hold a value no other
              row holds (and some do not): uniqueness_check.

A dependency or value set may also have two determinant columns (A, B decide C),
mined Apriori-style: only pairs whose columns each have a frequent group, and
whose single columns do not already decide C on the fit rows, are counted.

Every rule carries ``lift`` in its body: its confidence over the share of rows
that would pass by chance, ignoring the determinant (1.0 for a format rule,
which has no determinant).

Determinism: no sampling. Counts are summed over every chunk in file order;
fitted parameters come from the first FIT_ROWS rows; ties break on the
smallest value; outputs are sorted. See the plan
docs/superpowers/plans/2026-10-10-learned-rules-and-fix-back.md "Algorithms".
"""
from __future__ import annotations

import hashlib
import re
from collections import Counter
from dataclasses import dataclass, replace
from itertools import chain, groupby
from typing import Iterable, Literal

import numpy as np
import pandas as pd

from checks.base import is_blank, record_keys
from checks.profiling import MAX_PROFILE_ROWS, SHAPE_CAP, _is_code, _shapes, is_sensitive
from sap.ddic import Dictionary

MIN_CONFIDENCE = 0.95
MIN_GROUP_ROWS = 200
MIN_GROUP_SHARE = 0.005
MAX_SET = 5
CARD_MIN, CARD_MAX = 2, 200
MAX_DISTINCT_SHARE = 0.20
MAX_CANDIDATES = 30
MAX_PER_KIND = 50
FORMAT_MIN_ROWS = 1000
RANGE_Q = (0.025, 0.975)
RANGE_PAD = 0.10
SAMPLE_KEYS = 5
# ponytail: caps the composite (A, B) columns counted per frame; raise if wide tables miss rules.
MAX_PAIRS = 40
JOIN = "|"  # composite determinant value "a|b"; codes holding "|" collide, none in SAP code domains seen

MAX_UNIQUE = 5           # unique candidates per frame: each holds a value counter over every row
UNIQUE_MIN_SHARE = 0.99  # a unique candidate's head is at least this distinct

Kind = Literal["dependency", "value_set", "format", "range", "required", "unique"]
# ponytail: Python 3.11 has no `type` statement (PEP 695); plain alias instead.
Json = str | int | float | bool | None | list["Json"] | dict[str, "Json"]


@dataclass(frozen=True)
class Proposal:
    kind: Kind
    field: str
    determinant: str | None
    body: dict[str, Json]
    confidence: float
    support_rows: int
    violations: int
    sample_keys: tuple[str, ...] = ()

    @property
    def table(self) -> str:
        return self.field.split(".", 1)[0]

    @property
    def fingerprint(self) -> str:
        """Identity of the learned rule across runs: same kind, columns → same proposal row."""
        return hashlib.sha1(f"{self.kind}|{self.determinant or ''}|{self.field}".encode()).hexdigest()[:16]


def norm(s: pd.Series) -> pd.Series:
    """Stripped text; blanks (None, NaN, whitespace) as ''."""
    t = s.astype("string").str.strip().fillna("")
    return t.where(~is_blank(s), "")


class PairCounts:
    """(A value, B value) -> rows for ordered column pairs, summed over chunks (rows with A filled).
    A pair whose determinant passes CARD_MAX distinct values is dropped for good."""

    def __init__(self, pairs: list[tuple[str, str]]) -> None:
        self.counts: dict[tuple[str, str], Counter[tuple[str, str]]] = {p: Counter() for p in pairs}
        self.rows = 0

    def add(self, chunk: pd.DataFrame) -> None:
        self.rows += len(chunk)
        cols = sorted({c for p in self.counts for c in p})
        cache = {c: norm(chunk[c]) for c in cols if c in chunk}
        for p in list(self.counts):
            if p[0] not in cache or p[1] not in cache:
                continue
            a, b = cache[p[0]], cache[p[1]]
            filled = a != ""
            vc = pd.DataFrame({"a": a[filled], "b": b[filled]}).value_counts(sort=False)
            self.counts[p].update({(str(k[0]), str(k[1])): int(n) for k, n in vc.items()})
            if len({k[0] for k in self.counts[p]}) > CARD_MAX:
                del self.counts[p]


def _message(kind: Kind, field: str, determinant: str | None) -> str:
    return {
        "dependency": f"{field} does not follow {determinant} the way the rest of your data does",
        "value_set": f"{field} holds a value not normally used with this {determinant}",
        "format": f"{field} does not match the format almost every other record uses",
        "range": f"{field} is outside the usual range for this {determinant}",
        "required": f"{field} is blank, though almost every other record fills it",
        "unique": f"{field} repeats a value, though almost every other record holds its own",
    }[kind]


def value_set_rule(counts: Counter[tuple[str, str]], rows: int, det: str, dep: str) -> Proposal | None:
    """Shortest set of B values covering at least 95% of each frequent A value's rows."""
    by_a: dict[str, list[tuple[str, int]]] = {}
    for (a, b), n in counts.items():
        by_a.setdefault(a, []).append((b, n))
    floor = max(MIN_GROUP_ROWS, MIN_GROUP_SHARE * rows)
    allowed: dict[str, list[str]] = {}
    inside = total = 0
    for a in sorted(by_a):
        bs = sorted(by_a[a], key=lambda x: (-x[1], x[0]))
        n_a = sum(n for _, n in bs)
        if n_a < floor:
            continue
        cum, keep = 0, []
        for b, n in bs:
            keep.append(b)
            cum += n
            if cum >= MIN_CONFIDENCE * n_a:
                break
        if len(keep) > MAX_SET:
            return None
        allowed[a] = sorted(keep)
        inside, total = inside + cum, total + n_a
    if not allowed or len({tuple(v) for v in allowed.values()}) == 1:
        return None
    conf = inside / total
    if conf < MIN_CONFIDENCE or conf >= 1.0:
        return None
    # Lift: rows inside the allowed sets over the rows expected there if B ignored A.
    marginal: Counter[str] = Counter()
    for (_, b), n in counts.items():
        marginal[b] += n
    seen = sum(marginal.values())
    expected = sum(sum(n for _, n in by_a[a]) * sum(marginal[b] for b in bs) / seen for a, bs in allowed.items())
    kind: Kind = "dependency" if all(len(v) == 1 for v in allowed.values()) else "value_set"
    body: dict[str, Json] = {"check_class": "dependency_check", "determinant": det, "field": dep,
                             "allowed": {k: list(v) for k, v in allowed.items()},
                             "grain": dep.split(".", 1)[0], "dimension": "consistency",
                             "lift": round(inside / expected, 4), "message": _message(kind, dep, det)}
    return Proposal(kind, dep, det, body, conf, total, total - inside)


_TOKEN = {"A": r"[^\W\d_]", "9": r"\d"}


def shape_regex(shape: str) -> str:
    """'AA-9999' → '^[^\\W\\d_]{2}\\-\\d{4}$' (letters, digits, literal rest)."""
    out = []
    for ch, run in ((k, len(list(g))) for k, g in groupby(shape)):
        tok = _TOKEN.get(ch, re.escape(ch))
        out.append(tok if run == 1 else f"{tok}{{{run}}}")
    return "^" + "".join(out) + "$"


class ShapeCounts:
    """Shape -> filled rows per text column, summed over chunks."""

    def __init__(self, cols: list[str]) -> None:
        self.counts: dict[str, Counter[str]] = {c: Counter() for c in cols}

    def add(self, chunk: pd.DataFrame) -> None:
        for c, ctr in self.counts.items():
            if c in chunk:
                v = norm(chunk[c])
                ctr.update({str(k): int(n) for k, n in _shapes(v[v != ""]).value_counts(sort=False).items()})


def format_rule(shapes: Counter[str], field: str) -> Proposal | None:
    filled = sum(shapes.values())
    if filled < FORMAT_MIN_ROWS:
        return None
    shape, n = min(shapes.items(), key=lambda x: (-x[1], x[0]))
    conf = n / filled
    if conf < MIN_CONFIDENCE or conf >= 1.0 or len(shape) >= SHAPE_CAP:
        return None
    body: dict[str, Json] = {"check_class": "regex_check", "field": field, "pattern": shape_regex(shape),
                             "dimension": "validity", "lift": 1.0, "message": _message("format", field, None)}
    return Proposal("format", field, None, body, conf, filled, filled - n)


def _numbers(s: pd.Series) -> pd.Series:
    return pd.to_numeric(s.astype("string").str.strip(), errors="coerce")


def fit_ranges(head: pd.DataFrame, group: str, num: str) -> dict[str, list[float]]:
    """Per group with at least MIN_GROUP_ROWS numeric rows: nearest-rank p2.5/p97.5, padded by 10% of the span."""
    g, x = norm(head[group]), _numbers(head[num])
    ok = (g != "") & x.notna()
    out: dict[str, list[float]] = {}
    for key, vals in x[ok].groupby(g[ok], sort=True):
        if len(vals) < MIN_GROUP_ROWS:
            continue
        lo, hi = (float(v) for v in np.quantile(vals.to_numpy(), RANGE_Q, method="nearest"))
        span = hi - lo
        if span > 0:
            out[str(key)] = [lo - RANGE_PAD * span, hi + RANGE_PAD * span]
    return out


class RangeCounts:
    """In-scope rows and violations per (group, numeric) pair with fitted ranges, summed over chunks."""

    def __init__(self, fitted: dict[tuple[str, str], dict[str, list[float]]]) -> None:
        self.fitted = fitted
        self.scope: dict[tuple[str, str], int] = {k: 0 for k in fitted}
        self.violations: dict[tuple[str, str], int] = {k: 0 for k in fitted}

    def add(self, chunk: pd.DataFrame) -> None:
        for (g, n), ranges in self.fitted.items():
            if g not in chunk or n not in chunk:
                continue
            grp, x = norm(chunk[g]), _numbers(chunk[n])
            lo = grp.map({k: v[0] for k, v in ranges.items()})
            hi = grp.map({k: v[1] for k, v in ranges.items()})
            scope = lo.notna() & x.notna()
            self.scope[(g, n)] += int(scope.sum())
            self.violations[(g, n)] += int((scope & ((x < lo) | (x > hi))).sum())


def range_base(head: pd.DataFrame, group: str, num: str, ranges: dict[str, list[float]]) -> float:
    """Share of the fit rows' values that would land inside their group's range if the group were
    ignored: each group's range applied to every value of the column, weighted by the group's rows."""
    g, x = norm(head[group]), _numbers(head[num])
    pooled = np.sort(x.dropna().to_numpy(dtype=float))
    sizes = g[x.notna()].value_counts()
    num_, den = 0.0, 0
    for key, (lo, hi) in ranges.items():
        n = int(sizes.get(key, 0))
        inside = np.searchsorted(pooled, hi, side="right") - np.searchsorted(pooled, lo, side="left")
        num_, den = num_ + n * inside / max(len(pooled), 1), den + n
    return num_ / den if den else 1.0


def range_rule(group: str, num: str, ranges: dict[str, list[float]], scope: int, violations: int,
               base: float = 1.0) -> Proposal | None:
    if not ranges or scope == 0:
        return None
    conf = (scope - violations) / scope
    if conf < MIN_CONFIDENCE or conf >= 1.0:
        return None
    body: dict[str, Json] = {"check_class": "group_range_check", "group_by": group, "field": num,
                             "ranges": {k: [round(v[0], 6), round(v[1], 6)] for k, v in sorted(ranges.items())},
                             "grain": num.split(".", 1)[0], "dimension": "validity",
                             "lift": round(conf / base, 4) if base > 0 else 1.0,
                             "message": _message("range", num, group)}
    return Proposal("range", num, group, body, conf, scope, violations)


class FillCounts:
    """Filled rows per column and every value's rows for the unique candidates, summed over chunks."""

    def __init__(self, cols: list[str], unique_cols: list[str]) -> None:
        self.filled: dict[str, int] = {c: 0 for c in cols}
        self.values: dict[str, Counter[str]] = {c: Counter() for c in unique_cols}
        self.rows = 0

    def add(self, chunk: pd.DataFrame) -> None:
        self.rows += len(chunk)
        for c in self.filled:
            if c in chunk:
                v = norm(chunk[c])
                self.filled[c] += int((v != "").sum())
                if c in self.values:
                    self.values[c].update(v[v != ""].tolist())


def required_rule(field: str, filled: int, rows: int) -> Proposal | None:
    """null_check when the field is filled on 95% to under 100% of at least FORMAT_MIN_ROWS rows."""
    if rows < FORMAT_MIN_ROWS:
        return None
    conf = filled / rows
    if conf < MIN_CONFIDENCE or conf >= 1.0:
        return None
    body: dict[str, Json] = {"check_class": "null_check", "field": field, "dimension": "completeness",
                             "message": _message("required", field, None)}
    return Proposal("required", field, None, body, conf, rows, rows - filled)


def unique_rule(field: str, values: Counter[str]) -> Proposal | None:
    """uniqueness_check when 95% to under 100% of the filled rows hold a value no other row holds."""
    filled = sum(values.values())
    if filled < FORMAT_MIN_ROWS:
        return None
    repeated = sum(n for n in values.values() if n > 1)
    conf = (filled - repeated) / filled
    if conf < MIN_CONFIDENCE or conf >= 1.0:
        return None
    body: dict[str, Json] = {"check_class": "uniqueness_check", "field": field, "grain": field.split(".", 1)[0],
                             "dimension": "uniqueness", "message": _message("unique", field, None)}
    return Proposal("unique", field, None, body, conf, filled, repeated)


def presence_candidates(head: pd.DataFrame, dictionary: Dictionary | None,
                        key_cols: list[str]) -> tuple[list[str], list[str]]:
    """(required, unique) candidate columns: fields the dictionary knows, not keys, not sensitive, not one-character
    indicators (blank means "no" there). Unique also needs CHAR and a head at least 99% distinct."""
    if dictionary is None:
        return [], []
    keys = set(key_cols)
    req, uniq = [], []
    for col in sorted(c for c in head.columns if "." in c and c not in keys):
        table, _, name = col.partition(".")
        f = dictionary.field(table, name)
        # a table generated from SF $metadata (sap/sf_tables.py) is not mined: its fields had length 0 until MaxLength
        # was kept, and the target rules (sap/sf_target_rules.py) own their required and unique checks
        if f is None or f.key or f.length <= 1 or f.provenance == "generated:successfactors" \
                or is_sensitive(table, name, f.data_element):
            continue
        req.append(col)
        if f.type == "CHAR":
            v = norm(head[col])
            v = v[v != ""]
            if len(v) >= FORMAT_MIN_ROWS and v.nunique() >= UNIQUE_MIN_SHARE * len(v):
                uniq.append(col)
    return req, uniq[:MAX_UNIQUE]


FIT_ROWS = MAX_PROFILE_ROWS
NUMERIC_TYPES = {"CURR", "QUAN", "DEC", "FLTP", "INT1", "INT2", "INT4", "INT8"}


def _ddic(dictionary: Dictionary | None, col: str) -> tuple[str | None, bool]:
    """(DDIC type, sensitive) of a TABLE.FIELD column."""
    table, _, name = col.partition(".")
    f = dictionary.field(table, name) if dictionary is not None else None
    return (f.type if f else None), is_sensitive(table, name, f.data_element if f else None)


def candidates(head: pd.DataFrame, dictionary: Dictionary | None) -> tuple[list[str], list[str], list[str]]:
    """(code, numeric, text) columns, each sorted by name and capped."""
    codes, nums, texts = [], [], []
    for col in sorted(c for c in head.columns if "." in c):
        typ, sensitive = _ddic(dictionary, col)
        if sensitive:
            continue
        if typ in NUMERIC_TYPES:
            nums.append(col)
            continue
        if typ == "CHAR":
            texts.append(col)
        if _is_code(dictionary, col):
            s = norm(head[col])
            filled = s[s != ""]
            k = filled.nunique()
            if CARD_MIN <= k <= CARD_MAX and k <= MAX_DISTINCT_SHARE * len(filled):
                codes.append(col)
    return codes[:MAX_CANDIDATES], nums[:MAX_CANDIDATES], texts


def _rank(props: list[Proposal]) -> list[Proposal]:
    out: list[Proposal] = []
    for kind in ("dependency", "value_set", "format", "range", "required", "unique"):
        mine = sorted((p for p in props if p.kind == kind),
                      key=lambda p: (-p.support_rows, -p.confidence, p.determinant or "", p.field))
        out += mine[:MAX_PER_KIND]
    return out


def _with_samples(p: Proposal, head: pd.DataFrame, key_cols: list[str]) -> Proposal:
    from checks.runner import REGISTRY

    ev = REGISTRY[str(p.body["check_class"])]({**p.body, "id": "LR-PREVIEW"}).evaluate(head)
    keys = record_keys(head, [k for k in key_cols if k in head])[ev.failing.to_numpy(dtype=bool)]
    return replace(p, sample_keys=tuple(keys.head(SAMPLE_KEYS).tolist()))


def _decided(counts: Counter[tuple[str, str]], rows: int) -> bool:
    """A decides B at the threshold: the top B value of each frequent A group covers 95% of those rows.
    Also true when A has no frequent group, since then A cannot help B either."""
    floor = max(MIN_GROUP_ROWS, MIN_GROUP_SHARE * rows)
    by_a: dict[str, list[int]] = {}
    for (a, _), n in counts.items():
        by_a.setdefault(a, []).append(n)
    groups = [ns for ns in by_a.values() if sum(ns) >= floor]
    total = sum(sum(ns) for ns in groups)
    return not total or sum(max(ns) for ns in groups) >= MIN_CONFIDENCE * total


def _composite(chunk: pd.DataFrame, a: str, b: str) -> pd.Series:
    x, y = norm(chunk[a]), norm(chunk[b])
    return (x + JOIN + y).where((x != "") & (y != ""), "")


def pair_triples(head: pd.DataFrame, codes: list[str]) -> list[tuple[str, str, str]]:
    """(A, B, C) worth counting, pruned on the fit rows. A and B must each have a frequent group
    (Apriori: a frequent (a, b) group needs both), must not decide each other (else A+B is just A),
    and no single column may decide C on its own (else A+B → C repeats a simpler rule)."""
    single = PairCounts([(a, b) for a in codes for b in codes if a != b])
    single.add(head)
    rows = len(head)

    def decided(a: str, b: str) -> bool:
        return (a, b) in single.counts and _decided(single.counts[(a, b)], rows)

    floor = max(MIN_GROUP_ROWS, MIN_GROUP_SHARE * rows)
    open_ = [c for c in codes if not any(decided(x, c) for x in codes if x != c)]
    frequent = [c for c in codes if (norm(head[c]).loc[lambda s: s != ""].value_counts() >= floor).any()]
    out: list[tuple[str, str, str]] = []
    pairs = 0
    for i, a in enumerate(frequent):
        for b in frequent[i + 1:]:
            if decided(a, b) or decided(b, a) or pairs >= MAX_PAIRS:
                continue
            comp = _composite(head, a, b)
            if comp[comp != ""].nunique() > CARD_MAX:
                continue
            targets = [(a, b, c) for c in open_ if c not in (a, b)]
            pairs += bool(targets)
            out += targets
    return out


def mine_frame(chunks: Iterable[pd.DataFrame], dictionary: Dictionary | None, key_cols: list[str]) -> list[Proposal]:
    """Every learned rule of one frame (a flat upload, or one bundle table with its parent's codes).
    Candidates and ranges come from the first FIT_ROWS rows; counts from every row."""
    it = iter(chunks)
    buffered: list[pd.DataFrame] = []
    seen = 0
    for chunk in it:
        buffered.append(chunk)
        seen += len(chunk)
        if seen >= FIT_ROWS:
            break
    if not buffered:
        return []
    head = pd.concat(buffered, ignore_index=True).iloc[:FIT_ROWS]
    codes, nums, texts = candidates(head, dictionary)
    pairs = PairCounts([(a, b) for a in codes for b in codes if a != b])
    triples = pair_triples(head, codes)
    comps = sorted({(a, b) for a, b, _ in triples})
    pairs2 = PairCounts([(f"{a}+{b}", c) for a, b, c in triples])
    shapes = ShapeCounts(texts)
    fitted = {(g, n): r for g in codes for n in nums if (r := fit_ranges(head, g, n))}
    ranges = RangeCounts(fitted)
    fills = FillCounts(*presence_candidates(head, dictionary, key_cols))
    for chunk in chain(buffered, it):
        pairs.add(chunk)
        if comps:
            pairs2.add(pd.concat([chunk] + [_composite(chunk, a, b).rename(f"{a}+{b}") for a, b in comps], axis=1))
        shapes.add(chunk)
        ranges.add(chunk)
        fills.add(chunk)
    props = [p for (a, b), c in sorted(pairs.counts.items()) if (p := value_set_rule(c, pairs.rows, a, b))]
    decided_fields = {p.field for p in props if p.kind == "dependency"}
    for (ab, c), cnt in sorted(pairs2.counts.items()):
        a, b = ab.split("+")
        # The full counts can still show a single column deciding C (the fit rows did not): keep that one.
        if c in decided_fields or not (p := value_set_rule(cnt, pairs2.rows, ab, c)):
            continue
        props.append(replace(p, body={**p.body, "determinant": [a, b]}))
    props += [p for col, c in sorted(shapes.counts.items()) if (p := format_rule(c, col))]
    props += [p for (g, n), r in sorted(fitted.items())
              if (p := range_rule(g, n, r, ranges.scope[(g, n)], ranges.violations[(g, n)], range_base(head, g, n, r)))]
    props += [p for col, n in sorted(fills.filled.items()) if (p := required_rule(col, n, fills.rows))]
    props += [p for col, c in sorted(fills.values.items()) if (p := unique_rule(col, c))]
    return [_with_samples(p, head, key_cols) for p in _rank(props)]
