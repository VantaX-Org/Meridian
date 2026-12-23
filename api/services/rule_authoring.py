"""AI-assisted rule authoring: plain English in, validated rule YAML out.

The LLM sees metadata only: table/field names, DDIC attributes and aggregate
profile statistics (counts, lengths, formats). It never sees a row value —
``prompt_context`` whitelists what goes in and ``assert_no_values`` re-checks it.
The dry run evaluates the rule locally; its masked sample never reaches the LLM.
"""

from __future__ import annotations

import json
import time
from typing import Any, Optional

import yaml

from checks import auto_fix
from checks.profiling import is_sensitive
from checks.runner import REGISTRY, rule_columns, run_rule
from api.services.remediation import module_rules
from api.utils.pii_fields import PII_EXCLUDED_FIELDS

SEVERITIES = {"critical", "high", "medium", "low"}
REQUIRED = ("id", "check_class", "severity", "dimension", "message")
DIMENSIONS = {"completeness", "accuracy", "consistency", "timeliness", "uniqueness", "validity"}

# profile stats that are counts / lengths / formats — never values
SAFE_STATS = {"rows", "table_rows", "sampled", "blank", "blank_pct", "distinct", "min_length", "max_length",
              "ddic_type", "ddic_length", "description", "shapes", "shape_count", "masked"}
# narrative keys of example rules: long, and they quote sample values
_NARRATIVE = {"why_it_matters", "rule_authority", "sap_impact", "fix_map", "record_fix_template",
              "valid_values_with_labels"}
EXAMPLES = 6


def safe_stats(stats: dict) -> dict:
    out = {k: v for k, v in (stats or {}).items() if k in SAFE_STATS}
    if isinstance(stats.get("numeric"), dict):
        out["non_numeric"] = stats["numeric"].get("non_numeric")
    if isinstance(stats.get("dates"), dict):
        out["invalid_dates"] = stats["dates"].get("invalid")
    return out


def field_context(qualified: str, dictionary, stats: Optional[dict]) -> dict:
    """What the LLM may know about one TABLE.FIELD."""
    f = dictionary.resolve(qualified) if dictionary is not None else None
    ctx: dict[str, Any] = {"field": qualified}
    if f is not None:
        ctx.update(type=f.type, length=f.length, description=f.description, check_table=f.check_ref,
                   key=f.key, fixed_values=[{"low": v.low, "high": v.high, "text": v.text}
                                            for v in f.fixed_values][:30])
    if stats:
        ctx["profile"] = safe_stats(stats)
    return ctx


def prompt_context(module: str, profiles: dict[str, dict], dictionary) -> dict:
    """Fields (profiled, else the module's rule columns) with metadata + example rules."""
    rules = list(module_rules(module).values())
    fields = sorted(profiles) or sorted({c for r in rules for c in rule_columns(r)})
    examples = [{k: v for k, v in r.items() if k not in _NARRATIVE} for r in rules[:EXAMPLES]]
    return {"module": module, "fields": [field_context(q, dictionary, profiles.get(q)) for q in fields],
            "check_classes": sorted(REGISTRY), "examples": examples}


def assert_no_values(ctx: dict) -> None:
    """Guard: profile blocks may only carry whitelisted aggregate keys."""
    allowed = SAFE_STATS | {"non_numeric", "invalid_dates"}
    for f in ctx["fields"]:
        leaked = set(f.get("profile", {})) - allowed
        if leaked:
            raise ValueError(f"profile keys not allowed in an LLM prompt: {sorted(leaked)}")


def redact_ctx(ctx: dict, aggregates: bool = False) -> dict:
    """Copy of ``ctx`` without the row-derived format shapes of a personal field, or of any field under "aggregates
    only" (counts and lengths stay)."""
    from api.utils.pii_fields import is_pii_field, is_pii_header

    out = []
    for f in ctx["fields"]:
        name = f.get("field", "")
        if "profile" in f and (aggregates or is_pii_field(name) or is_pii_header(name.rpartition(".")[2])):
            f = {**f, "profile": {k: v for k, v in f["profile"].items() if k not in ("shapes", "shape_count", "masked")}}
        out.append(f)
    return {**ctx, "fields": out}


def build_prompt(description: str, ctx: dict) -> str:
    assert_no_values(ctx)
    return (
        "You write SAP data quality rules for the Meridian check engine.\n"
        "Return ONLY one YAML mapping for a single rule (no list, no prose, no code fences).\n"
        f"Required keys: {', '.join(REQUIRED)}. severity is one of {sorted(SEVERITIES)}; "
        f"dimension is one of {sorted(DIMENSIONS)}; check_class is one of {ctx['check_classes']}.\n"
        "Use only TABLE.FIELD names listed below. Follow the shape of the example rules.\n"
        "Optional: auto_fix — {when: <expression>, steps: [{op: ...}], confidence: high|medium|low}; ops: "
        f"{', '.join(auto_fix.OPS)}. A legacy fix_value (value or map) is shorthand for a set/map step.\n\n"
        f"Module: {ctx['module']}\n"
        f"Fields (metadata and aggregate statistics only):\n{json.dumps(ctx['fields'], default=str)}\n\n"
        f"Example rules:\n{yaml.safe_dump(ctx['examples'], sort_keys=False)}\n"
        f"Rule to write: {description.strip()}\n"
    )


def _strip_fences(s: str) -> str:
    s = s.strip()
    if s.startswith("```"):
        s = s.split("\n", 1)[1] if "\n" in s else ""
        s = s.rsplit("```", 1)[0]
    return s.strip()


def generate(tenant_id: str, description: str, ctx: dict) -> Optional[str]:
    """Rule YAML from the LLM, or None when AI is unavailable. Sync: run in a threadpool."""
    from api.utils.llm_logger import log_llm_call
    from llm.provider import get_llm, safe_invoke
    from api.services.prompt_shapes import aggregates_only
    prompt = build_prompt(description, redact_ctx(ctx, aggregates_only(tenant_id)))
    llm = get_llm()
    t0 = time.monotonic()
    out = safe_invoke(llm, prompt, timeout_seconds=90, max_tokens=1500)
    log_llm_call(tenant_id, "rule_authoring", prompt, getattr(llm, "model", "unknown"),
                 len(prompt) // 4, int((time.monotonic() - t0) * 1000), out is not None)
    return _strip_fences(out) if out else None


def validate_rule_yaml(text_: str, module: str, dictionary) -> tuple[Optional[dict], list[str]]:
    """(rule, errors) — the rule parses, names a known check class and only real fields."""
    try:
        rule = yaml.safe_load(text_)
    except yaml.YAMLError as e:
        return None, [f"not valid YAML: {e}"]
    if isinstance(rule, list) and len(rule) == 1:
        rule = rule[0]
    if not isinstance(rule, dict):
        return None, ["expected one YAML mapping"]
    errors = [f"missing {k}" for k in REQUIRED if not rule.get(k)]
    if rule.get("check_class") and rule["check_class"] not in REGISTRY:
        errors.append(f"unknown check_class {rule['check_class']}")
    if rule.get("severity") and rule["severity"] not in SEVERITIES:
        errors.append(f"severity must be one of {sorted(SEVERITIES)}")
    if rule.get("dimension") and rule["dimension"] not in DIMENSIONS:
        errors.append(f"dimension must be one of {sorted(DIMENSIONS)}")
    errors += auto_fix.validate_auto_fix(rule)
    if rule.get("id") in module_rules(module):
        errors.append(f"id {rule['id']} already exists in {module}")
    if rule.get("check_class") in REGISTRY:
        try:
            cols = rule_columns(rule)
        except Exception as e:  # check class rejects its own config
            return rule, [f"invalid {rule['check_class']} config: {e}"]
        if not cols:
            errors.append("rule reads no TABLE.FIELD")
        for c in cols:
            t, _, f = c.partition(".")
            custom = f.upper().startswith(("Z", "Y")) and dictionary.table(t) is not None
            if dictionary.resolve(c) is None and not custom:
                errors.append(f"unknown field {c}")
    return rule, errors


def _mask(table_field: str, value: str, dictionary) -> str:
    t, _, f = table_field.partition(".")
    fd = dictionary.resolve(table_field) if f else None
    if f.upper() in PII_EXCLUDED_FIELDS or (f and is_sensitive(t, f, fd.data_element if fd else None)):
        return "***"
    return value


def dry_run(rule: dict, frames) -> dict:
    """Run the rule locally against an extraction: counts plus a masked sample (not sent to any LLM)."""
    _, result = run_rule(rule, frames)
    if result is None:
        return {"evaluated": False, "reason": "the extraction holds no records for this rule's fields"}
    if result.error:
        return {"evaluated": False, "reason": str(result.error)}
    d, field = frames.dictionary, result.details.get("field_checked") or ""
    table = field.split(".")[0]

    def masked(k: str, v: str) -> str:
        if k == "record_key":  # "BUKRS=1000|LIFNR=..." — mask sensitive key parts
            return "|".join(p if _mask(f"{table}.{p.split('=')[0]}", p, d) == p else p.split("=")[0] + "=***"
                            for p in v.split("|"))
        return _mask(field if k == "invalid_value" else k, v, d)

    sample = [{k: masked(k, v) for k, v in rec.items()} for rec in result.details.get("sample_failing_records", [])]
    return {"evaluated": True, "hits": result.affected_count, "population": result.total_count,
            "pass_rate": result.pass_rate, "sample": sample}


# ---- intent check (Phase 2, Wave 5): the rule read back in words, and real records that test it -------------------

# keys every rule may carry without changing what it means in words
_COMMON = {"id", "module", "severity", "dimension", "message", "check_class", "applies_when", "population", "enabled",
           "grain", "auto_fix", "fix_value", "description", "source", "sap_ref", "baseline", "tags", "field",
           "cost", "title"} | _NARRATIVE
# class -> (sentence about the failing condition, the keys that sentence covers). A class with no entry is "not
# templated": complete = false and the screen asks the author to read the rule text.
_TEMPLATES = {
    "null_check": ("{F} is empty", {"zero_is_blank"}),
    "exists_check": ("the record that {F} points to does not exist", {"target_table", "target_field"}),
    "domain_value_check": ("{F} is not one of the allowed values{V}", {"allowed_values", "format"}),
    "referential_check": ("{F} does not exist in {T}", {"reference_table", "reference_field", "multi_value"}),
    "regex_check": ("{F} does not match the pattern {P}", {"pattern"}),
    "format_check": ("{F} does not match the format {P}", {"format"}),
    "uniqueness_check": ("{F} repeats on another record{U}", {"unique_across", "case_insensitive", "normalize"}),
    "freshness_check": ("{F} is older than {H} hours", {"max_age_hours", "time_field"}),
    "cross_field_check": ("the condition {X} holds", {"fail_when", "condition", "require_populated"}),
    "interval_check": ("the value of {F} falls outside the allowed range", set()),
    "value_placement_check": ("the value of {F} sits in a field meant for something else",
                              {"kind", "family", "block_fields", "countries", "fields"}),
    "group_sum_check": ("the amounts of a group do not add up as the rule requires", set()),
}
_OPS = ("contains_any", "not_contains", "not_in", "populated", "blank", "gt", "startswith", "older_than_days",
        "within_days", "open_ended")


def _fname(q: str, dictionary) -> str:
    f = dictionary.resolve(q) if dictionary is not None and "." in q else None
    return f"{f.description} ({q})" if f is not None and f.description else q


def _list(v) -> str:
    vs = [str(x) for x in (v if isinstance(v, (list, tuple, set)) else [v])]
    return " or ".join([", ".join(vs[:-1]), vs[-1]]) if len(vs) > 1 and len(vs) <= 10 else \
        (vs[0] if len(vs) == 1 else f"{', '.join(vs[:10])} and {len(vs) - 10} more")


def _when(field: str, allowed, dictionary) -> tuple[str, bool]:
    """(clause, understood) of one applies_when entry."""
    n = _fname(field, dictionary)
    if not isinstance(allowed, dict):
        return f"{n} is {_list(allowed)}", True
    bits, ok = [], True
    for op, v in allowed.items():
        if op == "contains_any":
            bits.append(f"{n} contains any of {_list(v)}")
        elif op == "not_contains":
            bits.append(f"{n} contains none of {_list(v)}")
        elif op == "not_in":
            bits.append(f"{n} is not {_list(v)}")
        elif op == "populated" and v:
            bits.append(f"{n} is filled")
        elif op == "blank" and v:
            bits.append(f"{n} is empty")
        elif op == "gt":
            bits.append(f"{n} is greater than {v}")
        elif op == "startswith":
            bits.append(f"{n} starts with {_list(v)}")
        elif op == "older_than_days":
            bits.append(f"{n} is more than {v} days old")
        elif op == "within_days":
            bits.append(f"{n} is within {v} days")
        elif op == "open_ended" and v:
            bits.append(f"{n} has no end date")
        else:
            bits.append(f"{n} satisfies {op}")
            ok = False
    return " and ".join(bits) or n, ok


def paraphrase(rule: dict, dictionary) -> dict:
    """The rule read back in words, with no model: ``{text, complete, parts: [{kind, text}]}``. ``complete`` is false
    when the check class has no template or the rule carries a key the templates do not cover; the screen then asks
    the author to read the rule text."""
    cls = rule.get("check_class")
    parts, complete = [], True
    tpl = _TEMPLATES.get(str(cls))
    fields = rule.get("fields") or []
    f0 = rule.get("field") or (fields[0] if fields else "")
    if tpl is None:
        parts.append({"kind": "condition", "text": f"Flags a record by the {cls} check (no plain reading of this class)."})
        complete = False
    else:
        sentence, covered = tpl
        extra = {k for k in rule if not k.startswith("_") and k not in _COMMON and k not in covered}
        complete = not extra
        allowed = rule.get("allowed_values")
        unique = rule.get("unique_across")
        sentence = sentence.format(
            F=_fname(f0, dictionary), T=rule.get("reference_table") or "its check table",
            P=rule.get("pattern") or rule.get("format") or "", H=rule.get("max_age_hours"),
            X=rule.get("fail_when") or rule.get("condition") or "",
            V=f": {_list(allowed)}" if isinstance(allowed, (list, tuple)) and allowed else "",
            U=f" within the same {_list([_fname(u, dictionary) for u in unique])}" if unique else "")
        if cls == "cross_field_check":
            complete = False  # a fail_when expression is shown as written
        parts.append({"kind": "condition", "text": f"Flags a record when {sentence}."})
    clauses = []
    for field, allowed in (rule.get("applies_when") or {}).items():
        clause, ok = _when(field, allowed, dictionary)
        clauses.append(clause)
        complete = complete and ok
    if clauses:
        parts.append({"kind": "scope", "text": "Only for records where " + ", and ".join(clauses) + "."})
    try:
        from checks.frames import tables_of
        from checks.population import exclusions

        cols = rule_columns(rule)
        labels = [x.get("label") or x["id"] for x in exclusions(rule, tables_of(cols), cols)]
    except Exception:  # noqa: BLE001 - a rule the engine cannot read has no exclusions to name
        labels = []
    if labels:
        parts.append({"kind": "population", "text": "Not judged (SAP-standard exclusions): " + "; ".join(labels) + "."})
    return {"text": " ".join(p["text"] for p in parts), "complete": complete, "parts": parts}


def _capture(rule: dict, frames, refs=None):
    """(rule as evaluated, result, capture) of ``run_rule`` with the frame behind the result."""
    cap: dict = {}
    ruled, result = run_rule({**{k: v for k, v in rule.items() if k != "auto_fix"}, "_capture": cap}, frames, refs)
    return ruled, result, cap


def mutate(rule: dict, row: dict) -> Optional[tuple[dict, str]]:
    """A failing variant of a passing record and the sentence saying what changed; only for ``null_check`` (the
    judged field is emptied) and ``domain_value_check`` (it is set to a value outside the list)."""
    f = rule.get("field")
    if not f or f not in row:
        return None
    if rule.get("check_class") == "null_check":
        return {**row, f: ""}, f"{f} was emptied"
    if rule.get("check_class") == "domain_value_check":
        return {**row, f: "<not in the list>"}, f"{f} was set to a value that is not in the list"
    return None


def _mutated_fails(check, scoped, pos: int, variant: dict):
    """The one-row frame of ``variant`` when the rule fails it, else None."""
    one = scoped.iloc[[pos]].copy()
    for k, v in variant.items():
        if k in one.columns:
            one[k] = v
    ev = type(check)(check.rule).evaluate(one)
    return one if ev is not None and bool(ev.failing.any()) else None


def _test(kind: str, df, keys, check_cols: list[str], actual: str, note: Optional[str] = None) -> dict:
    from checks.base import failing_values, input_digests, record_keys

    cols = [c for c in dict.fromkeys(keys + check_cols) if c in df.columns]
    _, digests = input_digests(df, check_cols)
    return {"kind": kind, "record_key": str(record_keys(df, keys).iloc[0]), "field_values": failing_values(df, cols)[0],
            "actual": actual, "change_note": note, "input_digest": digests[0].hex() if digests else None}


def build_tests(rule: dict, frames, *, per_side: int, seed: int, refs=None) -> list[dict]:
    """Real records that test a rule, chosen with a seeded generator (the model never sees them): up to ``per_side``
    that it fails (``real_fail``) and passes (``real_pass``, filled judged field preferred), up to 2 its scope leaves
    out (``out_of_scope``) and, only when nothing fails, up to ``per_side`` ``derived_fail`` (a passing record made to
    fail by ``mutate``). Each test: kind, record_key, masked field_values, the engine's outcome as ``actual``
    (fail, pass, out_of_scope), ``change_note`` for a derived one and ``input_digest`` (hex, keyed by the caller)."""
    import numpy as np

    from checks.base import find_id_field

    ruled, result, cap = _capture(rule, frames, refs)
    if result is None or result.error or "check" not in cap:
        return []
    check, scoped, frame = cap["check"], cap["scoped"], cap["frame"]
    ev = check.evaluation
    keys = [c for c in (result.details.get("record_key_fields") or []) if c in scoped.columns] or \
           ([find_id_field(scoped)] if len(scoped.columns) else [])
    cols = check.columns()
    rng = np.random.default_rng(seed)
    fail = np.flatnonzero(ev.failing.to_numpy())
    ok = np.flatnonzero((ev.population & ~ev.failing).to_numpy())
    f0 = rule.get("field")
    if f0 in scoped.columns and len(ok):  # a filled judged field says more about a rule than a blank one
        filled = scoped[f0].astype("string").fillna("").str.strip().ne("").to_numpy()[ok]
        ok = np.concatenate([ok[filled], ok[~filled]])
        n_fill = int(filled.sum())
        order = np.concatenate([rng.permutation(n_fill), n_fill + rng.permutation(len(ok) - n_fill)]).astype(int)
        ok = ok[order]
    pick = lambda arr, n: sorted(int(i) for i in (arr if len(arr) <= n else rng.choice(arr, size=n, replace=False)))  # type: ignore[union-attr]  # noqa: E731
    out = [_test("real_fail", scoped.iloc[[p]], keys, cols, "fail") for p in pick(fail, per_side)]
    out += [_test("real_pass", scoped.iloc[[p]], keys, cols, "pass") for p in sorted(ok[:per_side].tolist())]
    outside = frame.loc[~frame.index.isin(scoped.index)]
    if len(outside):
        out += [_test("out_of_scope", outside.iloc[[p]], [k for k in keys if k in outside.columns], cols, "out_of_scope")
                for p in pick(np.arange(len(outside)), 2)]
    if not len(fail):
        for p in sorted(ok[:per_side].tolist()):
            mut = mutate(ruled, {c: scoped.iloc[p][c] for c in cols if c in scoped.columns})
            one = _mutated_fails(check, scoped, p, mut[0]) if mut else None
            if one is not None:
                out.append(_test("derived_fail", one, keys, cols, "fail", mut[1]))  # type: ignore[index]
    return out


def replay_tests(rule: dict, frames, tests: list[dict], refs=None) -> list[dict]:
    """Run ``rule`` on the records of ``tests`` (each: id, kind, record_key, expected): ``[{id, expected, actual, ok,
    stale}]``. ``actual`` is fail, pass or out_of_scope, or ``missing`` (stale: the record is not in this frame)."""
    from checks.base import find_id_field, input_digests, record_keys

    ruled, result, cap = _capture(rule, frames, refs)
    if result is None or result.error or "check" not in cap:
        return [{"id": t["id"], "expected": t.get("expected"), "actual": "missing", "ok": False, "stale": True}
                for t in tests]
    check, scoped, frame = cap["check"], cap["scoped"], cap["frame"]
    keys = [c for c in (result.details.get("record_key_fields") or []) if c in scoped.columns] or \
           ([find_id_field(scoped)] if len(scoped.columns) else [])
    state: dict[str, tuple] = {}
    for k, bad, p in zip(record_keys(scoped, keys), check.evaluation.failing.to_numpy(), range(len(scoped))):
        state.setdefault(str(k), ("fail" if bad else "pass", p))
    fkeys = [c for c in keys if c in frame.columns]
    outside = {str(k) for k in record_keys(frame.loc[~frame.index.isin(scoped.index)], fkeys)} if fkeys else set()
    out = []
    for t in tests:
        k, hit = t["record_key"], state.get(t["record_key"])
        if t["kind"] == "derived_fail":
            cols = check.columns()
            mut = mutate(ruled, {c: scoped.iloc[hit[1]][c] for c in cols if c in scoped.columns}) if hit else None
            actual = "missing" if not hit else ("fail" if mut and _mutated_fails(check, scoped, hit[1], mut[0]) is not None
                                                else "pass")
        else:
            actual = hit[0] if hit else ("out_of_scope" if k in outside else "missing")
        want = t.get("expected") or t.get("actual")
        digest = None
        if hit and t["kind"] != "derived_fail":
            _, dg = input_digests(scoped.iloc[[hit[1]]], check.columns())
            digest = dg[0].hex() if dg else None
        out.append({"id": t["id"], "expected": want, "actual": actual, "ok": actual == want,
                    "stale": actual == "missing", "digest": digest})
    return out
