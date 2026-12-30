"""Prove a rule: find one record it fails and one it passes, then re-run those
two alone and require exactly (population 2, failing 1). A rule that cannot
fail tests nothing; one that cannot pass condemns every record.

Candidate values per column come from the rule itself (allowed/reference
values, applies_when values, literals in its expression, a string generated
from its regex) plus typed SAP probes (blank, 0, X, dates old/today/future).
"""

from __future__ import annotations

import itertools
import re
try:  # Python ≥ 3.11 moved the regex parser
    from re import _constants as sre_constants, _parser as sre_parse
except ImportError:  # pragma: no cover
    import sre_constants
    import sre_parse

from functools import partial

import pandas as pd

from checks.base import as_of_time
from checks.frames import TableFrames, _graph, internal_format, tables_of
from checks.runner import rule_columns, run_rule

# The engine's own clock (as_of_time: now, tz-naive UTC), so `@today` and these probes
# always fall on the same calendar day whatever the machine's local timezone.
_NOW = as_of_time()
TODAY = _NOW.strftime("%Y%m%d")
NOW = _NOW.strftime("%Y-%m-%dT%H:%M:%S")
# every proof runs at the instant the probes were built, or applies_when and target_when
# fall back to the wall clock and a run crossing UTC midnight misjudges date-relative rules
run_rule = partial(run_rule, as_of=_NOW)
CUR_YEAR = _NOW.strftime("%Y")
_PROBES = {
    "date": ["", "20000101", TODAY, "20991231", "99991231", NOW],
    "num": ["", "0", "1", "-1", "100", "1000000", CUR_YEAR],
    "char": ["", "X", "A", "1", "ZZ", "§§§"],
    "timestamp": ["", "20000101000000", NOW.replace("-", "").replace("T", "").replace(":", ""), "0"],
}
_DATE_TYPES = {"DATS", "DATE", "DATETIME", "TIMS"}
_NUM_TYPES = {"NUMC", "DEC", "CURR", "QUAN", "INT1", "INT2", "INT4", "INT8", "FLTP", "DECIMAL", "INTEGER",
              "DF16_DEC", "DF34_DEC"}
MAX_ROWS = 3000


def sample_regex(pattern: str) -> str | None:
    """One string matching ``pattern`` (anchored like re.match), or None."""
    try:
        tree = sre_parse.parse(pattern)
    except Exception:
        return None

    def gen(items) -> str:
        out = []
        for op, av in items:
            if op is sre_constants.LITERAL:
                out.append(chr(av))
            elif op is sre_constants.NOT_LITERAL:
                out.append("A" if av != ord("A") else "B")
            elif op is sre_constants.ANY:
                out.append("A")
            elif op is sre_constants.IN:
                out.append(_in(av))
            elif op in (sre_constants.MAX_REPEAT, sre_constants.MIN_REPEAT):
                lo, hi, sub = av
                out.append(gen(sub) * max(lo, 1 if hi and hi >= 1 else 0))
            elif op is sre_constants.SUBPATTERN:
                out.append(gen(av[-1]))
            elif op is sre_constants.BRANCH:
                out.append(gen(av[1][0]))
            elif op in (sre_constants.AT, sre_constants.ASSERT, sre_constants.ASSERT_NOT):
                continue
            elif op is sre_constants.GROUPREF:
                out.append("")
            else:
                raise ValueError(op)
        return "".join(out)

    def _in(items) -> str:
        for op, av in items:
            if op is sre_constants.NEGATE:
                return "A"
            if op is sre_constants.LITERAL:
                return chr(av)
            if op is sre_constants.RANGE:
                return chr(av[0])
            if op is sre_constants.CATEGORY:
                return {"CATEGORY_DIGIT": "1", "CATEGORY_WORD": "A", "CATEGORY_SPACE": " "}.get(str(av).split(".")[-1], "A")
        return "A"

    try:
        s = gen(tree)
    except Exception:
        return None
    return s if re.match(pattern, s) else None


def sample_regex_violation(pattern: str) -> str | None:
    """One string that trips ``pattern``'s first negative lookahead (e.g. ``(?!.*\\.\\.)``),
    i.e. a value the pattern is designed to reject. None if there is no such lookahead,
    or embedding its forbidden content does not actually break the match."""
    try:
        tree = sre_parse.parse(pattern)
    except Exception:
        return None
    hit = []

    def gen(items) -> str:
        out = []
        for op, av in items:
            if op is sre_constants.LITERAL:
                out.append(chr(av))
            elif op is sre_constants.NOT_LITERAL:
                out.append("A" if av != ord("A") else "B")
            elif op is sre_constants.ANY:
                out.append("A")
            elif op is sre_constants.IN:
                out.append(_in(av))
            elif op in (sre_constants.MAX_REPEAT, sre_constants.MIN_REPEAT):
                lo, hi, sub = av
                out.append(gen(sub) * max(lo, 0 if minimal else 1 if hi and hi >= 1 else 0))
            elif op is sre_constants.SUBPATTERN:
                out.append(gen(av[-1]))
            elif op is sre_constants.BRANCH:
                out.append(gen(av[1][0]))
            elif op is sre_constants.ASSERT_NOT:
                if not hit:
                    hit.append(True)
                    out.append(gen(av[1]))  # embed exactly what the lookahead forbids
            elif op in (sre_constants.AT, sre_constants.ASSERT):
                continue
            elif op is sre_constants.GROUPREF:
                out.append("")
            else:
                raise ValueError(op)
        return "".join(out)

    def _in(items) -> str:
        for op, av in items:
            if op is sre_constants.NEGATE:
                return "A"
            if op is sre_constants.LITERAL:
                return chr(av)
            if op is sre_constants.RANGE:
                return chr(av[0])
            if op is sre_constants.CATEGORY:
                name = str(av).split(".")[-1]
                forbidden = {"CATEGORY_NOT_SPACE": " ", "CATEGORY_NOT_DIGIT": "1", "CATEGORY_NOT_WORD": "!"}
                if not hit and name in forbidden:
                    hit.append(True)
                    return forbidden[name]  # embed what a negated class (\S, \D, \W) forbids
                return {"CATEGORY_DIGIT": "1", "CATEGORY_WORD": "A", "CATEGORY_SPACE": " "}.get(name, "A")
        return "A"

    # a second try with optional repeats left empty: ".*" as "A" glued to a \b-bounded word
    # (e.g. (?!.*\b(OBSOLETE)\b)) would keep the word from matching the lookahead
    for minimal in (False, True):
        hit.clear()
        try:
            s = gen(tree)
        except Exception:
            return None
        if hit and not s.strip():
            s = f"A{s}A"  # whitespace-only violation reads as blank; pad so it stays populated
        if hit and not re.match(pattern, s):
            return s
    return None


def sample_regex_overflow(pattern: str) -> str | None:
    """One string one char longer than a bounded ``{m,n}``/``{n}`` repeat allows, e.g. for a
    length-only pattern like ``^.{1,32}$`` that has no negative lookahead for
    sample_regex_violation to embed. None if the pattern has no finite-max repeat."""
    try:
        tree = sre_parse.parse(pattern)
    except Exception:
        return None
    bumped = []

    def gen(items) -> str:
        out = []
        for op, av in items:
            if op is sre_constants.LITERAL:
                out.append(chr(av))
            elif op is sre_constants.NOT_LITERAL:
                out.append("A" if av != ord("A") else "B")
            elif op is sre_constants.ANY:
                out.append("A")
            elif op is sre_constants.IN:
                out.append(_in(av))
            elif op in (sre_constants.MAX_REPEAT, sre_constants.MIN_REPEAT):
                lo, hi, sub = av
                n = max(lo, 1 if hi and hi >= 1 else 0)
                if not bumped and hi is not None and hi < sre_constants.MAXREPEAT:
                    bumped.append(True)
                    n = hi + 1  # one more than the pattern allows
                out.append(gen(sub) * n)
            elif op is sre_constants.SUBPATTERN:
                out.append(gen(av[-1]))
            elif op is sre_constants.BRANCH:
                out.append(gen(av[1][0]))
            elif op in (sre_constants.AT, sre_constants.ASSERT, sre_constants.ASSERT_NOT):
                continue
            elif op is sre_constants.GROUPREF:
                out.append("")
            else:
                raise ValueError(op)
        return "".join(out)

    def _in(items) -> str:
        for op, av in items:
            if op is sre_constants.NEGATE:
                return "A"
            if op is sre_constants.LITERAL:
                return chr(av)
            if op is sre_constants.RANGE:
                return chr(av[0])
            if op is sre_constants.CATEGORY:
                return {"CATEGORY_DIGIT": "1", "CATEGORY_WORD": "A", "CATEGORY_SPACE": " "}.get(str(av).split(".")[-1], "A")
        return "A"

    try:
        s = gen(tree)
    except Exception:
        return None
    return s if bumped and not re.match(pattern, s) else None


def _kind(dictionary, col: str) -> str:
    f = dictionary.resolve(col)
    t = (f.type or "").upper() if f else ""
    if f is not None and any(k in f"{f.data_element}{f.domain}".upper() for k in ("TSTMP", "TIMESTAMP")):
        return "timestamp"
    return "date" if t in _DATE_TYPES else "num" if t in _NUM_TYPES else "char"


_PLACEMENT_SAMPLES = {"misplaced": ["ap@example.co.za", "www.acme.com", "0115551234", "GB82WEST12345698765432", "Acme"], "placeholder": ["N/A", "Acme"],
                      "swap": ["2196", "JOHANNESBURG"], "status_text": ["DO NOT USE", "Acme"],
                      "date_range": ["20991231", "19650101", "20200101"], "change_before_create": ["20200101", "20210101"],
                      "vat_checksum": ["DE136695977", "DE136695976", "AU", "51824753557", "51824753556"]}
# a valid and a wrong-check-digit specimen per (country, tax-number field) of the tax_checkdigit family
_TAX_ID_SAMPLES = {k: [k[0], *v] for k, v in {
    ("ES", "STCD1"): ["12345678Z", "12345678A"], ("IT", "STCD1"): ["RSSMRA85T10A562S", "RSSMRA85T10A562T"],
    ("IT", "STCD2"): ["00743110157", "00743110158"], ("PT", "STCD1"): ["501964843", "501964844"],
    ("AR", "STCD1"): ["20172543597", "20172543598"], ("CL", "STCD1"): ["760864285", "760864286"],
    ("CO", "STCD1"): ["8001972684", "8001972685"], ("PE", "STCD1"): ["20100066603", "20100066604"],
    ("RU", "STCD1"): ["7707083893", "7707083894"], ("BR", "STCD2"): ["11144477735", "11144477736"]}.items()}
_FORMAT_SAMPLES = {"gtin": "4006381333931", "ean": "4006381333931", "iban": "GB82WEST12345698765432",
                   "luhn": "4539148803436467", "eu_vat": "DE136695976", "email": "ap@example.co.za", "date": TODAY,
                   # national-identifier specimens (checks/types/format_check.py self-check)
                   "ca_sin": "046454286", "nl_bsn": "111222333", "br_cpf": "11144477735", "es_dni": "12345678Z",
                   "cn_rid": "11010519491231002X", "it_cf": "RSSMRA85T10A562S", "fr_nir": "255081416802538",
                   "au_tfn": "123456782", "mx_curp": "HEGG560427MVZRRL04", "sg_nric": "S1234567D",
                   "in_national": "234123412346", "se_pnr": "811218-9876", "no_fnr": "01010101006",
                   "fi_hetu": "131052-308T", "pl_pesel": "44051401359", "be_nn": "85073003328",
                   "tr_tckn": "10000000146", "cl_rut": "12345678-5", "ch_ahv": "7569217076985",
                   "ie_ppsn": "1234567T", "ro_cnp": "1800101221144", "jp_mynumber": "123456789018",
                   "nz_ird": "49091850", "at_svnr": "1237010180", "cz_rc": "7103192745",
                   "th_pid": "1101700207030", "hr_oib": "69435151530", "bg_egn": "7523169263"}
_NID_BY_COUNTRY = {"POL": "44051401359", "ROU": "1800101221144", "CHN": "11010519491231002X",
                   "SWE": "811218-9876", "NOR": "01010101006", "FIN": "131052-308T", "BEL": "85073003328",
                   "ITA": "RSSMRA85T10A562S", "MEX": "HEGG560427MVZRRL04", "FRA": "255081416802538",
                   "KOR": "850730-1234567", "DNK": "300785-1231", "CZE": "7103192745", "SVK": "7103192745",
                   "BGR": "8507301206", "GRC": "30078512345", "AUT": "1237010180",
                   "NAM": ["00010110012", "85010110012"]}  # 000101 = the 20000101 date probe; 850101 mismatches it
# a cross_field_check comparing a slice of a column (IBAN prefix at [0:2], or a BIC/SWIFT
# country code at [4:6], etc.) mapped through ``@iso_alpha3`` (an alpha-2 -> alpha-3 country
# map, checks/types/cross_field_check.py) to a plain Country-FO field: neither generic char
# probes nor the paired-column "@=" hint can produce a row where the mapped side resolves to
# a real value (the map only has real alpha-2 keys) or one where it equals the other side
# (different code spaces) — so without this, such a rule is unprovable (never_fails). The
# slice bounds are captured so the candidate places "GB" at the actual sliced position
# (e.g. characters 4-6 of a BIC), not just the start of the string.
_ISO_ALPHA3_MAP_BEFORE = re.compile(
    r"`([^`]+)`(?:\.str\.slice\((\d+),\s*(\d+)\))?[^`]*\.map\(@iso_alpha3\)\s*(?:==|!=)\s*`([^`]+)`")
_ISO_ALPHA3_MAP_AFTER = re.compile(
    r"`([^`]+)`\s*(?:==|!=)\s*`([^`]+)`(?:\.str\.slice\((\d+),\s*(\d+)\))?[^`]*\.map\(@iso_alpha3\)")


def _iso_alpha3_pair(expr: str) -> tuple[str, str, int, int] | None:
    """(mapped_column, other_column, slice_start, slice_end), or None — see the comment above."""
    m = _ISO_ALPHA3_MAP_BEFORE.search(expr)
    if m:
        start, end = m.group(2), m.group(3)
        return m.group(1), m.group(4), int(start or 0), int(end) if end else int(start or 0) + 2
    m = _ISO_ALPHA3_MAP_AFTER.search(expr)
    if m:
        start, end = m.group(3), m.group(4)
        return m.group(2), m.group(1), int(start or 0), int(end) if end else int(start or 0) + 2
    return None


def _inequality_cols(expr: str) -> set[str]:
    """Columns appearing in a magnitude comparison (<, <=, >, >=) anywhere in ``expr``,
    e.g. both sides of ``ANNUAL_SALARY < (PAY_RANGE_MIN * 0.5)``. Equality-only columns
    (==, !=) are excluded: those are satisfied by the "@=" same-value pairing instead."""
    cols: set[str] = set()
    for seg in re.split(r"\band\b|\bor\b", expr):
        if re.search(r"(?<![<>=])[<>](?!=)|<=|>=", seg):
            cols |= set(re.findall(r"`([^`]+)`", seg))
    return cols


_CONTACT_SAMPLES = {
    "email": ["a@example.com", "a@@b"],
    "disposable": ["a@example.com", "a@mailinator.com"],
    "phone": ["+49 30 1234567", "12"],
    "postcode": ["10115", "ABC"],
}


def candidates(rule: dict, dictionary) -> dict[str, list[str]]:
    cols = rule_columns(rule)
    expr = rule.get("fail_when") or rule.get("condition") or ""
    iso_pair = _iso_alpha3_pair(expr)
    literals = [a or b for a, b in re.findall(r"'([^']*)'|\"([^\"]*)\"", expr)]
    # columns compared with each other: also try "the same value as the other side"
    paired: dict[str, list[str]] = {}
    for a, b in re.findall(r"`([^`]+)`\s*(?:==|!=|<=|>=|<|>)\s*`([^`]+)`", expr):
        paired.setdefault(a, []).append(f"@={b}")
        paired.setdefault(b, []).append(f"@={a}")
    numbers = re.findall(r"(?<![\w.`])(-?\d+(?:\.\d+)?(?:e\d+)?)(?![\w`])", expr)
    # a literal boundary alone (e.g. "-1" in `X` < -1) never satisfies a strict </>: offer values
    # just past each boundary, and the midpoint between adjacent boundaries (e.g. 0 and 1 -> 0.5)
    # for an open interval like `0 < X < 1`. Digits inside a quoted string (e.g. an embedded regex
    # like '[1-9][0-9]{2}') aren't magnitude-comparison boundaries at all: strip quotes first, or
    # they flood the per-column candidate cap and evict the probe values other rules rely on
    # (asset_accounting AA204/AA214).
    _n = sorted(set(float(x) for x in re.findall(
        r"(?<![\w.`])(-?\d+(?:\.\d+)?(?:e\d+)?)(?![\w`])", re.sub(r"'[^']*'|\"[^\"]*\"", "", expr))))

    def _fmt(v: float) -> str:
        return str(int(v)) if v == int(v) else str(round(v, 3))

    # midpoints first: an open-interval check (`0 < X < 1`) needs one to ever fail at all,
    # while a single-boundary check (`X < -1`) only needs the +/-1 offsets that follow.
    number_variants = [_fmt((a + b) / 2) for a, b in zip(_n, _n[1:])]
    # a column that is some table's own key, or a cross-table join key, must keep its
    # identity-default ("K{i}" from _rows(), propagated across the join) rather than collapse
    # onto one of a handful of probe values shared by every generated record (sd_sales_orders
    # SDSO232 etc: VBAP.MATNR is the join key to MARC/MARA; giving it e.g. "X" for every row
    # made every row join the same material, so none of them stayed out of scope).
    _tables = set(tables_of(cols))
    _edges, _ = _graph()
    _key_or_joined = {f"{t}.{k}" for t in _tables for k in dictionary.keys(t)} | \
        {f"{e.child}.{jc}" for e in _edges if e.parent in _tables and e.child in _tables for jc, _ in e.on} | \
        {f"{e.parent}.{jp}" for e in _edges if e.parent in _tables and e.child in _tables for _, jp in e.on}
    number_variants += [_fmt(v + 1) for v in _n] + [_fmt(v - 1) for v in _n]
    out = {}
    for c in cols:
        if c in (rule.get("group_by") or []):
            continue  # a group key (document number): each generated record is its own group
        if c == rule.get("time_field"):
            out[c] = ["000000"]  # freshness time-of-day: one value, so the date probes stay inside MAX_ROWS
            continue
        vals: list[str] = []
        if (c == rule.get("field") and expr and f"`{c}`" not in expr
                and not (rule.get("applies_when") or {}).get(c)
                and c in _key_or_joined):
            continue  # a cross-field rule's anchor that is itself a key/join column: keep the
            # record id, or giving it a probe value collapses distinct rows onto the same join
            # (sd_sales_orders SDSO232 etc). A non-key, non-join anchor (e.g. COMP143's SALARY,
            # flagged but absent from fail_when) still needs a value, since _rows() only
            # defaults key/join columns to "K{i}".
        if rule.get("check_class") == "value_placement_check" and c in (rule.get("fields") or [rule["field"]]):
            vals += _PLACEMENT_SAMPLES[rule["family"]] if rule["family"] != "tax_checkdigit" else \
                _TAX_ID_SAMPLES[rule["applies_when"][rule["fields"][1]][0], rule["field"].split(".")[1]]
        if rule.get("check_class") == "contact_check":
            # one value contact_verify accepts and one it rejects, per kind; country and dial
            # fields get the matching country so the phone and postcode layouts apply
            if c == rule["field"]:
                vals += _CONTACT_SAMPLES[rule["kind"]]
            elif c == rule.get("country_field"):
                vals.append("DE")
            elif c == rule.get("dial_field"):
                vals.append("49")
        if c == rule.get("split_field"):
            vals += [str(v) for v in rule["left_values"][:1] + rule["right_values"][:1]]
        if c == rule.get("field"):
            # a national ID compared with the birth date (cross_field_check): a well-formed
            # specimen for the rule's country, or no generated record ever parses as a date
            for cc in (rule.get("applies_when") or {}).get("PERINFO.NATIONAL_ID_COUNTRY") or []:
                nid = _NID_BY_COUNTRY.get(cc, [])
                vals += [nid] if isinstance(nid, str) else nid
            vals += [str(v) for v in (rule.get("allowed_values") or [])][:4]
            vals += [str(v) for v in (rule.get("reference_values") or [])][:4]
            if rule.get("format"):
                vals += [_FORMAT_SAMPLES.get(str(rule["format"]).lower(), "")]
                # an impossible calendar date (month 13) so a date-format rule has a failing record
                vals += ["20251301"] if str(rule["format"]).lower() == "date" else []
            if rule.get("_live_value"):
                vals.insert(0, rule["_live_value"])
            overflow = None
            if rule.get("pattern"):
                s = sample_regex(rule["pattern"])
                vals += [s] if s is not None else []
                bad = sample_regex_violation(rule["pattern"])
                vals += [bad] if bad is not None else []
                # a negated class with no lookahead (^[^a-z]+$ case rule, ^[^\x00-\x1f]*$ control
                # characters): sample_regex_violation only embeds lookaheads, so probe the usual
                # rejected content directly
                if bad is None and s is not None:
                    vals += next(([p] for p in (s.lower(), f"{s}\x01{s}")
                                  if not re.match(rule["pattern"], p)), [])
                overflow = sample_regex_overflow(rule["pattern"])
            f = dictionary.resolve(c)
            vals += sorted(f.allowed_values())[:3] if f is not None and f.allowed_values() else []
        aw = (rule.get("applies_when") or {}).get(c)
        if isinstance(aw, list):
            vals += [str(v) for v in aw[:3]]
        elif isinstance(aw, dict):
            vals += [str(v) for v in (aw.get("contains_any") or [])[:2]]
            if "gt" in aw:
                vals.append(str(float(aw["gt"]) + 1))
            in_scope = {"date": TODAY, "num": "1", "timestamp": TODAY + "000000"}.get(_kind(dictionary, c), "X")
            in_scope = "99991231" if aw.get("open_ended") else in_scope  # TODAY is a closed end date
            vals += [""] if aw.get("blank") else ["N0"] if "not_in" in aw or "not_contains" in aw else [in_scope]  # inside the scope
            vals += [f"{p}1" for p in (aw.get("startswith") or [])[:2]]
            if "older_than_days" in aw or "within_days" in aw:
                vals += ["20000101", TODAY]
            if "older_than_days" in aw:
                vals.insert(0, "20000101")  # first candidate: in scope for the proof rows
        if iso_pair and c == iso_pair[0]:
            start, end = iso_pair[2], iso_pair[3]
            # pad so the sliced region [start:end] is exactly "GB", a real iso_alpha3 key
            vals.insert(0, "A" * start + "GB" + "A" * max(0, (end - start) - 2))
        elif iso_pair and c == iso_pair[1]:
            vals.insert(0, "GBR")  # the matching alpha-3 value: makes an equal (passing) pair
        if c == rule.get("field") and overflow is not None:
            # Appended after allowed_values/reference_values/applies_when probes (not before,
            # as it was in round 2) so the 10-item cap below evicts this candidate first
            # instead of evicting a higher-priority probe value.
            vals += [overflow]
        for op, n in re.findall(rf"`{re.escape(c)}`\.str\.len\(\)\s*(>=|>)\s*(\d+)", expr):
            vals.append("1" * (int(n) + (op == ">")))  # a value long enough to trip a minimum-length rule
        if f"`{c}`" in expr:
            vals += literals[:4] + numbers[:4] + number_variants[:4]
            if re.search(rf"`{re.escape(c)}`[^`]*\.str\.islower\(\)", expr):
                vals.append("a")  # case-check rule: a lowercase-first candidate to trip it
            if ".round(" in expr:
                vals.append("1.004")  # a value whose cents aren't a whole number, for precision/rounding checks
            col = re.escape(c)
            prefix = re.search(rf"`{col}`\.str\.startswith\('([^']*)'\)", expr)
            length = re.search(rf"`{col}`\.str\.len\(\)\s*==\s*(\d+)", expr)
            if prefix and length and int(length.group(1)) > len(prefix.group(1)):
                # a fixed-length coded value (an IBAN): its prefix padded to the exact length, so the
                # rule's slices of it reach the comparison instead of stopping at the length gate
                vals.insert(0, prefix.group(1).ljust(int(length.group(1)), "0"))
        vals += paired.get(c, [])[:1] + _PROBES[_kind(dictionary, c)]
        if _kind(dictionary, c) == "date" and f"`{c}`.dt." in expr:
            vals.insert(0, "20000101")  # date parts are compared: a real date ahead of the expression's literals
        out[c] = list(dict.fromkeys(vals))[:10]
    return out


def _rows(rule: dict, dictionary, values: list[dict[str, str]]) -> pd.DataFrame:
    """Rows with every key/join field of the tables involved set to a per-row id."""
    cols = rule_columns(rule)
    tables = set(tables_of(cols))
    edges, _ = _graph()
    tf = TableFrames({t: pd.DataFrame() for t in tables | {x for e in edges for x in (e.parent, e.child)}},
                     dictionary, module=rule.get("module"))
    tables |= tf.path_tables(cols, grain=rule.get("grain")) or set()
    joined = {f"{e.child}.{c}" for e in edges if e.parent in tables and e.child in tables for c, _ in e.on} | \
             {f"{e.parent}.{p}" for e in edges if e.parent in tables and e.child in tables for _, p in e.on}
    recs = []
    for i, v in enumerate(values):
        r = {f"{t}.{k}": f"K{i}" for t in tables for k in dictionary.keys(t)}
        for e in edges:
            if e.parent in tables and e.child in tables:
                for c, p in e.on:
                    r[f"{e.child}.{c}"] = r[f"{e.parent}.{p}"] = r.get(f"{e.parent}.{p}", f"K{i}")
                for f, fv in e.filter + e.prefer:
                    r[f"{e.child}.{f}"] = fv
        same = {k: x[2:] for k, x in v.items() if isinstance(x, str) and x.startswith("@=")}
        v = {k: x for k, x in v.items() if k not in same}
        live_vals = rule.get("_live_value")
        live_vals = live_vals if isinstance(live_vals, (set, frozenset, list, tuple)) else {live_vals}
        for k, x in v.items():  # a join field keeps its partner in step, so records still link
            if x and k in joined and x not in live_vals:  # the live code must stay as the reference has it
                x = f"{x}{i}"
            r[k] = x
            for e in edges:
                if e.parent in tables and e.child in tables:
                    for c, p in e.on:
                        if k == f"{e.child}.{c}":
                            r[f"{e.parent}.{p}"] = x
                        elif k == f"{e.parent}.{p}":
                            r[f"{e.child}.{c}"] = x
        for k, other in same.items():  # "the same value as the other side", after every other value is set
            x = r[k] = r.get(other, "")
            # k may itself be a join key (e.g. REC077's ONBOARDINGCANDIDATEINFO.USERID, linked
            # to EMPEMPLOYMENT.USERID): keep its join partner in step too, or the two tables'
            # frames silently fail to join and the record drops out of the evaluated population
            # instead of landing in pass/fail.
            for e in edges:
                if e.parent in tables and e.child in tables:
                    for c, p in e.on:
                        if k == f"{e.child}.{c}":
                            r[f"{e.parent}.{p}"] = x
                        elif k == f"{e.parent}.{p}":
                            r[f"{e.child}.{c}"] = x
        recs.append(r)
    return pd.DataFrame(recs)


def _failing_rows(result, df: pd.DataFrame, dictionary) -> set[int]:
    failing = set(result.failing_record_keys or [])
    keys = [k for k in (result.details or {}).get("record_key_fields") or [] if k in df.columns]
    if not keys:
        return {int(m) for k in failing for m in re.findall(r"K(\d+)", k)[:1]}
    # engine builds record_key_fields from the internal (ALPHA/MATN1 zero-padded)
    # form (checks/frames.py:internal_format); mirror that so a purely-numeric
    # key literal (e.g. an AUFNR-style field) matches the padded failing key.
    rk = internal_format(df[keys], dictionary)[keys].astype("string").fillna("").apply(lambda s: s.str.strip())
    strings = rk.apply(lambda r: "|".join(f"{c.split('.')[-1]}={r[c]}" for c in keys), axis=1)
    return {i for i, v in strings.items() if v in failing}


def prove(rule: dict, dictionary) -> tuple[str, str]:
    """(verdict, detail): proven | never_fails | never_passes | not_applicable | error."""
    # evaluate `@today` at the instant the date probes (TODAY, NOW) were built from: a long
    # run that crosses UTC midnight otherwise proves "expires within N days of today" rules
    # against yesterday's specimen and they never fail
    rule = {"_as_of": _NOW.isoformat(), **rule}
    live = {}
    if rule.get("check_class") in ("referential_check", "domain_value_check") and not (
            rule.get("allowed_values") or rule.get("reference_values") or rule.get("format")):
        from checks.runner import _with_reference
        key = _with_reference(rule, dictionary, {}).get("_reference_key")
        if key:
            live = {key: {"LV1", "L", "V", "1"}}  # single characters for multi-value code lists
            rule = {**rule, "_live_value": "LV1"}
    cand = candidates(rule, dictionary)
    cols = list(cand)
    if rule.get("check_class") == "uniqueness_check":
        aw = rule.get("applies_when") or {}
        across = rule.get("unique_across")
        dup = {c: cand[c][0] if c in aw else (cand[c][1] if len(cand[c]) > 1 else "X") for c in cols}
        # an exact-literal gate on the rule's own field: its DDIC values (e.g. XFELD '', 'X')
        # sort ahead of the gate's literals in the candidates, so pin the gate's first literal
        dup.update({c: str(g[0]) for c, g in aw.items() if c in dup and isinstance(g, list) and g
                    and dup[c] not in [str(v) for v in g]})
        # two records sharing the value but differing elsewhere (not a repeated flat row)
        grain = tables_of(cols)[0]
        other = next((f"{grain}.{f.name}" for f in dictionary.table(grain).fields.values()
                      if f.name not in dictionary.keys(grain) and f"{grain}.{f.name}" not in cols
                      and f"{grain}.{f.name}" != across), None)
        a, b = dict(dup), dict(dup)
        if other:
            a[other], b[other] = "D1", "D2"
        # a field gated by an exact-literal applies_when (a list) or a value-shaped dict
        # operator (blank/contains_any/not_contains/not_in/gt/startswith/older_than_days/within_days) must
        # keep the candidate's gating value to stay in scope; only a pure 'populated: true'
        # dict gate has no required value (any distinct non-blank value satisfies it), so the
        # unique row can take its own value there instead of colliding with the duplicate pair
        def _needs_literal(gate):
            if isinstance(gate, list):
                return True
            if isinstance(gate, dict):
                return not (set(gate) <= {"populated"} and gate.get("populated"))
            return False
        first = {c: dup[c] if _needs_literal(aw.get(c)) else f"U{c[-3:]}" for c in cols}
        if other:
            first[other] = "D3"
        if across:
            # the unique row and 'a' share one owner (own effective-dated history, not a
            # duplicate); 'b' is a second, distinct owner — a genuine cross-owner collision
            first[across] = a[across] = "OWN1"
            b[across] = "OWN2"
        rows = [first, a, b]
        # the duplicated field may itself be a join key reachable from the rule's table (e.g. a
        # Foundation-Object EXTERNAL_CODE); keep its shared value intact so the two rows still collide
        rule = {**rule, "_live_value": set(dup.values()) | set(rule.get("_live_value") or ())}
        return _verify(rule, dictionary, rows, (3, 2), live)
    if rule.get("check_class") == "interval_check":
        g = {**{c: cand[c][0] for c in cand if c in (rule.get("applies_when") or {})}, **{c: "G1" for c in rule["group_by"]}}  # inside the scope
        s, e = rule["start"], rule["end"]
        if rule.get("mode") == "open_ended_only":
            # overlap/gap checks are skipped in this mode; only the group's last (latest-start)
            # row is checked for reaching the open-ended sentinel. Two rows, same group, both
            # non-overlapping (so overlap logic — if it ran — wouldn't matter): the later one
            # is end-dated, not open, which is the only thing this mode flags.
            rows = [{**g, s: "20200101", e: "20201231"}, {**g, s: "20210101", e: "20211231"}]
            rule = {**rule, "_live_value": "G1"}
            return _verify(rule, dictionary, rows, (2, 1), live)
        # one group: two adjoining periods, then a third starting inside the first
        rows = [{**g, s: "20200101", e: "20201231"}, {**g, s: "20210101", e: "99991231"},
                {**g, s: "20200601", e: "20200630"}]
        # a group_by column may also be a cross-table join key (e.g. USERID): keep "G1" intact
        # across all three rows, or _rows() suffixes it per-row and silently splits the group
        rule = {**rule, "_live_value": "G1"}
        return _verify(rule, dictionary, rows, (3, 1), live)
    if rule.get("check_class") == "aggregate_check":
        return _prove_aggregate(rule, dictionary, cand, live)

    if rule.get("check_class") == "reconciliation_check":
        return _prove_reconciliation(rule, dictionary, cand, live)
    if rule.get("check_class") == "exists_check":
        return _prove_exists(rule, dictionary, cand, live)
    if rule.get("check_class") == "hierarchy_check":
        # A and B report to each other, C reports to A (expected: 3 in scope, 2 failing)
        i, f = rule["id_field"], rule["field"]
        rows = [{i: "H1", f: "H2"}, {i: "H3", f: "H1"}, {i: "H2", f: "H1"}]
        same = {k: "P1" for k in [rule.get("scope_field")] + list(rule.get("id_qualifiers") or []) + list(rule.get("parent_qualifiers") or []) if k}
        # inside the rule's scope, or applies_when filters every proof row out
        same = {**{c: cand[c][0] for c in cand if c in (rule.get("applies_when") or {})}, **same}
        rows = [{**r, **same} for r in rows]
        # the node ids may be join keys too (KNVH.KUNNR to KNA1): keep them unsuffixed so the links hold
        rule = {**rule, "_live_value": {"H1", "H2", "H3"} | {f"C{k}" for k in range(int(rule.get("max_depth") or 0) + 3)}}
        if rule.get("max_depth") is not None:
            # a loop plus a long chain: the loop pair fails, so does the head of the chain (expected: 8 in scope)
            n = int(rule["max_depth"]) + 2
            chain = [{i: f"C{k}", f: f"C{k + 1}"} for k in range(n)]
            chain = [{**r, **same} for r in chain]
            return _verify(rule, dictionary, rows + chain, (3 + n, 2 + 2), live)
        return _verify(rule, dictionary, rows, (3, 2), live)
    if rule.get("check_class") == "group_sum_check":
        return _prove_group_sum(rule, dictionary, cand, live)
    if rule.get("check_class") == "all_children_check":
        return _prove_all_children(rule, dictionary, live)
    if rule.get("check_class") == "count_per_parent_check":
        # parent P1 breaks the bound, parent P2 meets it; sibling rows differ in the rest of the key
        when = rule.get("count_when") or {rule["field"]: ["X"]}
        flagged = {c: str(v[0]) for c, v in when.items()}
        grain = tables_of(cols)[0]
        spare = [f"{grain}.{k}" for k in dictionary.keys(grain) if f"{grain}.{k}" not in rule["parent_keys"]]
        if rule.get("max") is not None:
            n1, n2, filler, failing = int(rule["max"]) + 1, int(rule["max"]), 0, int(rule["max"]) + 1
        else:  # min only: P2 is short by one (a filler row keeps it in scope when it is short of all)
            n1, n2, filler, failing = int(rule["min"]), int(rule["min"]) - 1, 1, int(rule["min"])
        rows = []
        for p, n, extra in (("P1", n1, 0), ("P2", n2, filler)):
            for j in range(n + extra):
                row = {c: p for c in rule["parent_keys"]}
                row.update({c: (flagged[c] if c in flagged and j < n else "Z0") for c in cols if c in when or c == rule["field"]})
                row.update({c: f"{p}K{j}" for c in spare})
                rows.append(row)
        rule = {**rule, "_live_value": {"P1", "P2"}}
        return _verify(rule, dictionary, rows, (len(rows), failing), live)
    if rule.get("check_class") == "extension_delta":
        # one record extended three times in one allowed_by group: two agree, one differs
        # (expected: 3 in scope, 1 failing, for must_match and majority alike)
        base = {c: str(g[0]) if isinstance(g, list) else cand[c][0]
                for c, g in (rule.get("applies_when") or {}).items() if c in cand}
        base.update({c: "P1" for c in rule["record_key"]})
        base.update({c: "A1" for c in rule.get("allowed_by") or []})
        if rule.get("deleted_field"):
            base[rule["deleted_field"]] = ""
        rows = [{**base, rule["field"]: v} for v in ("V1", "V1", "V2")]
        rule = {**rule, "_live_value": {"P1", "A1"}}
        return _verify(rule, dictionary, rows, (3, 1), live)
    if rule.get("check_class") == "similarity_check" and rule.get("compare_to"):
        # one record whose two names share their words, one whose names share none (2 in scope, 1 failing)
        scope = {c: cand[c][0] for c in cand if c in (rule.get("applies_when") or {})}
        a, b = rule["field"], rule["compare_to"]
        rows = [{**scope, a: "PRODUCT SUPPORT REP", b: "PRODUCT SUPPORT REPRESENTATIVE"},
                {**scope, a: "HEAVY EQUIPMENT MECHANIC", b: "FIELD SERVICE"}]
        return _verify(rule, dictionary, rows, (2, 1), live)
    if rule.get("check_class") == "similarity_check":
        # one block: a typo'd near-duplicate pair and an unrelated name (expected: 3 in scope, 2 failing)
        block = {c: "B1" for c in rule.get("block_by") or []}
        rows = [{**block, rule["field"]: n} for n in ("ACME ENGINEERING WORKS", "ACME ENGINERING WORKS",
                                                       "ZULU FREIGHT SERVICES")]
        return _verify(rule, dictionary, rows, (3, 2), live)
    # the scope's own values first: with many conditions, MAX_ROWS would never reach a second checked value
    aw = rule.get("applies_when") or {}
    cand = {c: v[:2] if c in aw and c != rule.get("field") and len(cols) > 5 else v for c, v in cand.items()}
    verdict = _prove_generic(rule, dictionary, cand, cols, live)
    if verdict[0] != "proven" and rule.get("field") in cols[:-1]:
        # retry with the checked field varying fastest: with several scope conditions the first MAX_ROWS
        # combinations may otherwise never reach a second value of it
        verdict = _prove_generic(rule, dictionary, cand, sorted(cols, key=lambda c: c == rule["field"]), live)
    if verdict[0] != "proven":
        # a two-column magnitude comparison (e.g. SALARY < RANGE_MIN * 0.5) needs both sides to
        # vary together: move every column on either side of a <, <=, >, >= to the fastest-varying
        # tail (nested), or one side sits frozen at its first candidate for the whole MAX_ROWS budget
        priority = _inequality_cols(rule.get("fail_when") or rule.get("condition") or "") & set(cols)
        if priority - {rule.get("field")}:
            verdict = _prove_generic(rule, dictionary, cand, sorted(cols, key=lambda c: c in priority), live)
    if verdict[0] != "proven" and rule.get("check_class") == "dependency_check" and not rule.get("allowed"):
        # a multi-column determinant rarely lands two in-scope records in one group within
        # MAX_ROWS: build the group directly, two records agreeing and one outlier (3 in scope, 1 failing)
        dets = rule["determinant"] if isinstance(rule["determinant"], list) else [rule["determinant"]]
        g = {**{c: cand[c][0] for c in cand if c in aw}, **{d: "G1" for d in dets}}
        rows = [{**g, rule["field"]: "V1"}, {**g, rule["field"]: "V1"}, {**g, rule["field"]: "V2"}]
        verdict = _verify({**rule, "_live_value": "G1"}, dictionary, rows, (3, 1), live)
    return verdict


def _prove_generic(rule, dictionary, cand, cols, live) -> tuple[str, str]:
    combos = itertools.product(*(cand[c] for c in cols))
    values = [dict(zip(cols, combo)) for combo in itertools.islice(combos, MAX_ROWS)]
    # a column that is some table's whole primary key must still identify one record per
    # candidate row here; two unrelated combos sharing a literal (e.g. both probing USER_ID="X")
    # would otherwise collide into a single synthetic record and corrupt the pass/fail screening
    # below (tests/checks/test_rule_proofs.py EC392). The "@=" paired-value marker is resolved
    # against the *other* column's final value inside _rows(), so suffixing here still lets two
    # fields land equal when a candidate is deliberately probing for that.
    # the rule's own tested field(s) are excluded: suffixing them would change the literal
    # a probe is specifically chosen for (e.g. a str.len() check on a whole-key column would
    # never see its short literal again once an index is appended) (CNU036).
    own_fields = {rule["field"]} if rule.get("field") else set(rule.get("fields") or ())
    whole_keys = {f"{t}.{k}" for t in tables_of(cols) for k in dictionary.keys(t)
                  if tuple(dictionary.keys(t)) == (k,)} - own_fields
    for i, v in enumerate(values):
        for c in whole_keys & v.keys():
            if v[c] and not str(v[c]).startswith("@="):
                v[c] = f"{v[c]}{i}"
    df = _rows(rule, dictionary, values)
    frames = TableFrames.from_flat(df, dictionary, module=rule.get("module"))
    _, result = run_rule(rule, frames, live)
    if result is None:
        return "not_applicable", "no result on generated records"
    if result.error:
        return "error", result.error
    failing = _failing_rows(result, df, dictionary)
    if not failing:
        return "never_fails", f"no candidate record fails ({len(values)} tried)"
    must_blank = {c for c, a in (rule.get("applies_when") or {}).items() if isinstance(a, dict) and a.get("blank")}
    # populated records first (a blank the rule's scope requires does not count)
    blanks = lambda i: sum(1 for c, x in values[i].items() if x == "" and c not in must_blank)  # noqa: E731
    passing = sorted((i for i in range(len(values)) if i not in failing), key=blanks)
    # whole-key suffixing (above) makes every row's key literal unique, so rows that are
    # otherwise identical (same non-key fields, e.g. all out of the rule's applies_when scope)
    # no longer collapse into one candidate; a large block of such look-alikes can crowd the
    # front of `passing` and push the one genuinely-distinct good record past the [:600] cap
    # below (PS070). Dedup on the non-key fields first so the cap sees distinct candidates.
    # Two known ceilings in this dedup (tracked, not fixed -- no behaviour change needed
    # while every shipped rule's pass/fail distinction lives in a non-whole-key column):
    #   1. The dedup signature excludes whole-key columns entirely, so two candidates that
    #      differ only in a whole-key value collapse to one. If a future rule's pass/fail
    #      distinction depends on a whole-key column that isn't in its own field/fields, the
    #      good candidate can be dropped here.
    #   2. `whole_keys` only recognizes single-column keys (`dictionary.keys(t) == (k,)`);
    #      composite-key tables are never added to it, so a composite-key table can hit the
    #      original look-alike-collision class this block exists to prevent.
    seen: set = set()
    passing = [i for i in passing
               if (sig := tuple(sorted((c, v) for c, v in values[i].items() if c not in whole_keys)))
               not in seen and not seen.add(sig)]
    bad = sorted(failing, key=blanks)
    for tries, p in enumerate(passing[:600]):
        for f in bad[: 1 if tries >= 50 else 4]:  # the first failing record may sit outside the population
            verdict = _verify(rule, dictionary, [values[p], values[f]], (2, 1), live)
            if verdict[0] == "proven":
                return verdict
    return ("never_passes" if len(failing) >= result.total_count else "not_applicable",
            f"{len(failing)}/{result.total_count} fail; no passing record in the population")


def _verify(rule, dictionary, rows, expected, live=None) -> tuple[str, str]:
    frames = TableFrames.from_flat(_rows(rule, dictionary, rows), dictionary, module=rule.get("module"))
    _, r = run_rule(rule, frames, live or {})
    if r is None:
        return "not_applicable", "no result on the proof records"
    if r.error:
        return "error", r.error
    got = (r.total_count, r.affected_count)
    return ("proven", f"good={rows[0]} bad={rows[-1]}") if got == expected else ("unproven", f"{got} != {expected}")


def _prove_aggregate(rule, dictionary, cand, live) -> tuple[str, str]:
    """Two groups in the rule's scope: one whose totals agree, one whose totals differ
    the way the rule looks for (expected: 2 groups, 1 failing)."""
    aw = rule.get("applies_when") or {}
    row = {c: cand[c][0] for c in cand if c in aw}
    if rule.get("sign_field"):
        row[rule["sign_field"]] = rule.get("debit_value", "S")
    left, right, amt = rule["left_values"][0], rule["right_values"][0], rule["amount"]
    off = "16" if rule.get("compare") == "right_gt_left" else "4"
    rows = [{**row, rule["split_field"]: left, amt: "10"}, {**row, rule["split_field"]: right, amt: "10"},
            {**row, rule["split_field"]: left, amt: "10"}, {**row, rule["split_field"]: right, amt: off}]
    df = _rows(rule, dictionary, rows)
    edges, _ = _graph()
    for c in rule["group_by"]:  # each pair of rows is one group, on both sides of every join
        same, grown = {c}, True
        while grown:  # follow the join keys transitively (EKBE.EBELN -> EKPO.EBELN -> EKKO.EBELN)
            more = {f"{e.parent}.{p}" for e in edges for ch, p in e.on if f"{e.child}.{ch}" in same} | \
                   {f"{e.child}.{ch}" for e in edges for ch, p in e.on if f"{e.parent}.{p}" in same}
            grown = not more <= same
            same |= more
        for col in same & set(df.columns):
            df[col] = ["G1", "G1", "G2", "G2"]
    _, r = run_rule(rule, TableFrames.from_flat(df, dictionary, module=rule.get("module")), live or {})
    if r is None:
        return "not_applicable", "no result on the proof records"
    if r.error:
        return "error", r.error
    got = (r.total_count, r.affected_count)
    return ("proven", f"groups={rows}") if got == (2, 1) else ("unproven", f"{got} != (2, 1)")


def _prove_reconciliation(rule, dictionary, cand, live) -> tuple[str, str]:
    """The source total must agree with the target's. One run agrees, one does not (expected:
    2 rows in scope, 1 failing - the whole population is one group, so every row carries it).

    The target table is put into the frames as the real runner sees it, and the RAW rule goes
    to run_rule: since the wiring fix (checks/runner.py, the branch that sat unreachable inside
    the exists_check case) the runner resolves `_target_total` itself through _with_target_sums.
    Injecting the total here — which this function did while the branch was dead, precisely so
    the proof could route around it — is now re-resolved and replaced by the frame's real sum,
    so the proof runs the ship path instead of around it.
    """
    aw = rule.get("applies_when") or {}
    row = {c: cand[c][0] for c in cand if c in aw}
    field = rule["field"]
    rows = [{**row, field: "10"}, {**row, field: "10"}]
    df = _rows(rule, dictionary, rows)
    tol = float(rule.get("tolerance", 0.01))

    def _run(target_amounts: list[str]):
        tf = TableFrames.from_flat(df, dictionary, module=rule.get("module"))
        t = rule["target_table"]
        tf.frames[t] = pd.DataFrame({f"{t}.{rule['target_field']}": target_amounts})
        _, r = run_rule(dict(rule), tf, live or {})
        return r

    agree = _run(["20.0"])                          # 10 + 10 == 20
    differ = _run([str(20.0 + max(tol * 100, 50))])  # comfortably outside tolerance
    if agree is None or differ is None:
        return "not_applicable", "no result on the proof records"
    if agree.error or differ.error:
        return "error", agree.error or differ.error
    if not (agree.affected_count == 0 and agree.total_count == 2):
        return "unproven", f"agreeing totals condemned rows: {agree.affected_count}/{agree.total_count}"
    if not (differ.affected_count == 2 and differ.total_count == 2):
        return "unproven", f"differing totals did not fail every row: {differ.affected_count}/{differ.total_count}"
    return "proven", "source 20 vs target 20 passes; source 20 vs target >tolerance fails"


def _prove_exists(rule, dictionary, cand, live) -> tuple[str, str]:
    """One record referencing an existing, active target and one referencing a record that
    is not there (expected: 2 in scope, 1 failing). A third target record is inactive."""
    aw = rule.get("applies_when") or {}
    refs = list(rule.get("fields") or [rule["field"]])

    def ref(c, i, tag):  # a reference value inside the rule's own scope on that column
        cond = aw.get(c)
        if isinstance(cond, list):
            return str(cond[0])
        if isinstance(cond, dict) and cond.get("contains_any"):
            return f"{cond['contains_any'][0]}{tag}{i}"
        return f"{tag}{i}"

    row = {c: str(aw[c][0]) if isinstance(aw[c], list) else cand[c][0] for c in cand if c in aw}
    rows = [{**row, **{c: ref(c, i, "T1") for i, c in enumerate(refs)}},
            {**row, **{c: ref(c, i, "T9") for i, c in enumerate(refs)}}]
    df = _rows(rule, dictionary, rows)
    frames = TableFrames.from_flat(df, dictionary, module=rule.get("module"))
    t = rule["target_table"]
    target = {f"{t}.{k}": ["TK1"] for k in dictionary.keys(t)}
    j = rule.get("target_join")  # a second target table joined on keys; TABLE.FIELD targets live there
    joined = {f"{j['table']}.{k}": ["TK1"] for k in dictionary.keys(j["table"])} if j else {}
    for k in (j or {}).get("keys", []):
        target[f"{t}.{k}"] = joined[f"{j['table']}.{k}"] = ["JK1"]
    for i, f in enumerate(rule["target_fields"]):
        # as placed: a join field carries a row suffix
        (joined if "." in f else target)[f if "." in f else f"{t}.{f}"] = [df.loc[0, refs[i]]]
    for f, cond in (rule.get("target_when") or {}).items():
        if isinstance(cond, dict) and "older_than_days" in cond:
            target[f"{t}.{f}"] = ["20000101"]  # a date older than any threshold
        elif isinstance(cond, dict) and "within_days" in cond:
            target[f"{t}.{f}"] = [TODAY]
        elif isinstance(cond, dict) and "gt" in cond:
            target[f"{t}.{f}"] = [str(float(cond["gt"]) + 1)]
        elif isinstance(cond, dict) and cond.get("startswith"):
            target[f"{t}.{f}"] = [f"{cond['startswith'][0]}1"]
        else:
            target[f"{t}.{f}"] = ["" if cond.get("blank") else "X"] if isinstance(cond, dict) else [str((cond or [""])[0])]
    extra = pd.DataFrame(target)
    have = frames.frames.get(t)
    frames.frames[t] = extra if have is None else pd.concat([have, extra], ignore_index=True)
    if j:
        frames.frames[j["table"]] = pd.DataFrame(joined)
    _, r = run_rule(rule, frames, live or {})
    if r is None:
        return "not_applicable", "no result on the proof records"
    if r.error:
        return "error", r.error
    got = (r.total_count, r.affected_count)
    # a self-reference (head office in the same table) also checks the added target record itself
    # when the target must populate one of the rule's own reference fields (head office of a head office)
    self_ref = have is not None and any(f"{t}.{f}" in refs and isinstance(c, dict) and c.get("populated")
                                        for f, c in (rule.get("target_when") or {}).items())
    want = (3, 1) if self_ref else (2, 1)
    return ("proven", f"refs={rows}") if got == want else ("unproven", f"{got} != {want}")


def _prove_all_children(rule, dictionary, live) -> tuple[str, str]:
    """Two parents whose every child is flagged: one carries the flag itself, the other does not
    (expected: 2 in scope, 1 failing)."""
    ok = str((rule.get("parent_expected") or ["X"])[0])
    parents = list(rule["group_keys"].values())
    rows = [{**{p: f"P{i}{side}" for i, p in enumerate(parents)}, rule["field"]: v} for side, v in (("A", ok), ("B", "Z0"))]
    df = _rows(rule, dictionary, rows)
    frames = TableFrames.from_flat(df, dictionary, module=rule.get("module"))
    t = tables_of(list(rule["group_keys"]))[0]
    child = {f"{t}.{k}": [f"C{i}" for i in range(2 * len(df))] for k in dictionary.keys(t)}
    for c, p in rule["group_keys"].items():
        child[c] = list(df[p]) * 2
    for f, cond in (rule.get("child_when") or {}).items():
        child[f] = [str(cond[0])] * (2 * len(df))
    frames.frames[t] = pd.DataFrame(child)
    _, r = run_rule(rule, frames, live or {})
    if r is None:
        return "not_applicable", "no result on the proof records"
    if r.error:
        return "error", r.error
    got = (r.total_count, r.affected_count)
    return ("proven", f"parents={rows}") if got == (2, 1) else ("unproven", f"{got} != (2, 1)")


def _prove_group_sum(rule, dictionary, cand, live) -> tuple[str, str]:
    """Two parents in the rule's scope, each worth 100: children summing within the limit
    under one, beyond it under the other (expected: 2 in scope, 1 failing)."""
    aw = rule.get("applies_when") or {}
    row = {c: cand[c][0] for c in cand if c in aw}
    if rule.get("tolerance_field"):
        row[rule["tolerance_field"]] = "0"
    parents = list(rule["group_keys"].values())
    rows = [{**row, **{p: f"P{i}{side}" for i, p in enumerate(parents)}, rule["field"]: "100"} for side in "AB"]
    df = _rows(rule, dictionary, rows)
    frames = TableFrames.from_flat(df, dictionary, module=rule.get("module"))
    t = tables_of([rule["amount"]])[0]
    child = {f"{t}.{k}": [f"C{i}" for i in range(len(df))] for k in dictionary.keys(t)}
    for c, p in rule["group_keys"].items():
        child[c] = list(df[p])
    for f, cond in (rule.get("child_when") or {}).items():
        child[f] = [str(cond[0])] * len(df)
    if rule.get("sign_field"):
        child[rule["sign_field"]] = ["S"] * len(df)
    child[rule["amount"]] = (["150", "50"] if rule.get("compare") == ">=" else
                             ["100", "500"] if rule.get("compare") == "==" else ["50", "500"])
    frames.frames[t] = pd.DataFrame(child)
    _, r = run_rule(rule, frames, live or {})
    if r is None:
        return "not_applicable", "no result on the proof records"
    if r.error:
        return "error", r.error
    got = (r.total_count, r.affected_count)
    return ("proven", f"parents={rows}") if got == (2, 1) else ("unproven", f"{got} != (2, 1)")
