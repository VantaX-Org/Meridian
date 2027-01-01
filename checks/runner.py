import logging
import re
import time
from collections.abc import Callable
from typing import Any
from dataclasses import asdict
from functools import lru_cache
from pathlib import Path

import pandas as pd
import yaml

from checks import auto_fix, cost, record_context
from checks.base import BaseCheck, CheckResult, SoftTimeLimitExceeded, as_of_time, failing_values, is_blank, record_keys, reraise_soft_limit, sap_number
from checks.frames import TableFrames, tables_of
from checks.population import exclude, exclusions, fields_for
from checks.profiling import is_sensitive
from checks.fix_generator import FixGenerator
from checks.types.null_check import ZERO_IS_BLANK_TYPES, NullCheck
from checks.types.regex_check import RegexCheck
from checks.types.domain_value_check import DomainValueCheck
from checks.types.cross_field_check import CrossFieldCheck
from checks.types.referential_check import ReferentialCheck
from checks.types.freshness_check import FreshnessCheck
from checks.types.format_check import FormatCheck
from checks.types.field_status_check import FieldStatusCheck
from checks.types.uniqueness_check import UniquenessCheck
from checks.types.value_placement_check import ValuePlacementCheck
from checks.types.field_fitness_check import FieldFitnessCheck
from checks.types.balance_check import BalanceCheck
from checks.types.country_format_check import CountryFormatCheck
from checks.types.aggregate_check import AggregateCheck
from checks.types.reconciliation_check import ReconciliationCheck
from checks.types.interval_check import IntervalCheck
from checks.types.exists_check import ExistsCheck, key_of, target_keys
from checks.types.dependency_check import DependencyCheck
from checks.types.hierarchy_check import HierarchyCheck
from checks.types.similarity_check import SimilarityCheck
from checks.types.group_sum_check import GroupSumCheck, child_sums
from checks.types.group_range_check import GroupRangeCheck
from checks.types.count_per_parent_check import CountPerParentCheck
from checks.types.all_children_check import AllChildrenCheck
from checks.types.extension_delta import ExtensionDeltaCheck
from checks.types.char_set_check import CharSetCheck
from checks.types.contact_check import ContactCheck
from checks.types.in_force_check import InForceCheck

logger = logging.getLogger("meridian.checks")


def _context_values(df: pd.DataFrame, field: str, norm: dict[str, pd.Series] | None) -> pd.Series:
    """``field`` as stripped strings. With ``norm``, the first call (on the unfiltered frame) stores
    the series and later calls on a filtered frame take their rows from it by label."""
    if field not in df.columns:  # not extracted: no value anywhere
        return pd.Series(pd.NA, index=df.index, dtype="string")
    if norm is None:
        return df[field].astype("string").str.strip()
    key = f"ctx|{field}"
    if key not in norm:
        norm[key] = df[field].astype("string").str.strip()
    cached = norm[key]
    return cached if cached.index.equals(df.index) else cached.loc[df.index]


def apply_context(df: pd.DataFrame, applies_when: dict | None, as_of: Any = None,
                  norm: dict[str, pd.Series] | None = None) -> pd.DataFrame:
    """Filter `df` to rows that satisfy every condition in `applies_when`.

    `applies_when` is a dict of {field: allowed_values}; AND-combined.
    Returns:
      - df unchanged if applies_when is None/empty
      - df.iloc[:0] (zero rows) if any field in applies_when is missing (a
        {blank: true} condition on a missing field holds: nothing carries a value)
        from the extract — lets the caller treat the rule as "not applicable
        to this extract" via the existing None-result pathway
      - filtered df otherwise

    `as_of` is the date `older_than_days` counts back from (the run's snapshot
    date; now when None).

    Example: a rule with `applies_when: {MARA.MTART: ["FERT", "HALB"]}`
    runs only against finished/semi-finished materials; total_count and
    pass_rate reflect that scoped population, not the whole extract.
    """
    if not applies_when:
        return df
    mask = pd.Series(True, index=df.index)
    for field, allowed in applies_when.items():
        if field not in df.columns:
            if isinstance(allowed, dict) and set(allowed) == {"blank"}:
                continue  # not extracted: no record is known to carry a value (e.g. no branch accounts)
            return df.iloc[:0]
        values = _context_values(df, field, norm)
        if isinstance(allowed, dict):
            # Operators: contains_any (multi-value code strings such as
            # LFB1.ZWELS "CT"), not_contains (none of the codes; blank stays in
            # scope), not_in, populated, gt (numeric), startswith,
            # older_than_days / within_days (dates relative to the run's as-of date),
            # open_ended (date never ends: blank or SAP's 31.12.9999 in any form
            # the connector delivers it — YYYYMMDD, ISO date, or ISO timestamp).
            if "contains_any" in allowed:
                # one vectorised substring match: a Python call per row took over a minute at MARC grain
                pattern = "|".join(re.escape(str(v)) for v in allowed["contains_any"])
                mask &= values.str.contains(pattern, regex=True, na=False).astype(bool) if allowed["contains_any"] else False
            if allowed.get("not_contains"):
                pattern = "|".join(re.escape(str(v)) for v in allowed["not_contains"])
                mask &= ~values.str.contains(pattern, regex=True, na=False).astype(bool)
            if "not_in" in allowed:
                mask &= ~values.isin({str(v).strip() for v in allowed["not_in"]}).fillna(False)
            if allowed.get("populated"):
                mask &= values.fillna("").ne("") & ~values.isin(("00000000",)).fillna(False)
            if allowed.get("blank"):
                mask &= values.fillna("").eq("") | values.isin(("00000000",)).fillna(False)
            if "gt" in allowed:
                mask &= sap_number(values).gt(float(allowed["gt"])).fillna(False)
            if "startswith" in allowed:
                prefixes = tuple(str(v) for v in allowed["startswith"])
                mask &= values.str.startswith(prefixes).fillna(False).astype(bool)
            if "older_than_days" in allowed or "within_days" in allowed:
                # SAP dates (YYYYMMDD or ISO) relative to the as-of date; blank / 00000000 never match
                age = (as_of_time(as_of).normalize() - pd.to_datetime(
                    values.str.replace("-", "", regex=False), format="%Y%m%d", errors="coerce")).dt.days
                if "older_than_days" in allowed:
                    mask &= age.gt(int(allowed["older_than_days"])).fillna(False)
                if "within_days" in allowed:
                    mask &= age.le(int(allowed["within_days"])).fillna(False)
            if allowed.get("open_ended"):
                from checks.types.domain_value_check import _parse_dates
                # Blank / SAP initial date '00000000' = no end recorded = open. A non-blank value
                # that does not parse ('garbage', '9999-99-99') is NOT open-ended: fail closed.
                blank = values.fillna("").isin(("", "00000000"))
                parsed = _parse_dates(values)
                mask &= blank | (parsed >= pd.Timestamp("9999-01-01")).fillna(False)
        else:
            mask &= values.isin({str(v).strip() for v in allowed}).fillna(False)
    return df[mask]

REGISTRY: dict[str, type[BaseCheck]] = {
    "null_check": NullCheck,
    "regex_check": RegexCheck,
    "domain_value_check": DomainValueCheck,
    "cross_field_check": CrossFieldCheck,
    "referential_check": ReferentialCheck,
    "freshness_check": FreshnessCheck,
    "format_check": FormatCheck,
    "field_status_check": FieldStatusCheck,
    "uniqueness_check": UniquenessCheck,
    "value_placement_check": ValuePlacementCheck,
    "field_fitness_check": FieldFitnessCheck,
    "balance_check": BalanceCheck,
    "country_format_check": CountryFormatCheck,
    "aggregate_check": AggregateCheck,
    "reconciliation_check": ReconciliationCheck,
    "interval_check": IntervalCheck,
    "exists_check": ExistsCheck,
    "similarity_check": SimilarityCheck,
    "dependency_check": DependencyCheck,
    "hierarchy_check": HierarchyCheck,
    "group_sum_check": GroupSumCheck,
    "group_range_check": GroupRangeCheck,
    "count_per_parent_check": CountPerParentCheck,
    "all_children_check": AllChildrenCheck,
    "extension_delta": ExtensionDeltaCheck,
    "char_set_check": CharSetCheck,
    "contact_check": ContactCheck,
    "in_force_check": InForceCheck,
}

# check types judging a group of rows together: only sound on a complete extract
_WHOLE_GROUP = {"balance_check", "aggregate_check", "interval_check", "hierarchy_check",
                "group_sum_check", "reconciliation_check", "count_per_parent_check", "all_children_check",
                "extension_delta"}

# A presence check failing at least this fraction of its population is describing an
# unmaintained field rather than per-record defects (see _unmaintained).
UNMAINTAINED_FAIL_RATIO = 0.999
# Below this population an all-blank field proves nothing: a small table can be genuinely
# missing every value, which is a defect. See _unmaintained.
UNMAINTAINED_MIN_ROWS = 50

RULES_DIR = Path(__file__).parent / "rules"
CATEGORIES = ["ecc", "successfactors", "warehouse", "concur", "ariba"]


def _find_module_yaml(module_name: str) -> Path:
    """Find the YAML rule file for a module across all category directories."""
    for category in CATEGORIES:
        path = RULES_DIR / category / f"{module_name}.yaml"
        if path.exists():
            return path
    raise FileNotFoundError(
        f"No YAML rule file found for module '{module_name}' in {RULES_DIR}. "
        f"Searched categories: {CATEGORIES}"
    )


# DDIC-derived rules live beside the hand-written pack as ``<module>.generated.yaml``
# (see scripts/generate_ddic_rules.py). Keeping them separate means the reviewable,
# human-authored pack keeps its pinned counts, while execution, extraction and tenant
# seeding all merge both through the helpers below.
GENERATED_SUFFIX = ".generated.yaml"


def _module_yaml_paths(module_name: str) -> list[Path]:
    """The module's hand-written pack, plus its DDIC-derived sidecar when one exists."""
    primary = _find_module_yaml(module_name)
    sidecar = primary.with_name(f"{module_name}{GENERATED_SUFFIX}")
    return [primary, sidecar] if sidecar.exists() else [primary]


@lru_cache(maxsize=1)
def generated_rule_ids() -> frozenset[str]:
    """Ids of every DDIC-derived rule (the ``*.generated.yaml`` sidecars only)."""
    ids: set[str] = set()
    for path in RULES_DIR.glob(f"*/*{GENERATED_SUFFIX}"):
        ids |= {r["id"] for r in (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("rules") or [] if r.get("id")}
    return frozenset(ids)


@lru_cache(maxsize=64)
def _yaml_cached(path: str, mtime_ns: int, size: int) -> dict:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}


def _load_yaml(path: Path) -> dict:
    """A rule file parsed once per file version (the pure-Python parse of the generated packs costs seconds); a deep
    copy per call, because run_checks writes into the rule dicts."""
    import copy
    st = path.stat()
    return copy.deepcopy(_yaml_cached(str(path), st.st_mtime_ns, st.st_size))


def module_config(module_name: str) -> dict:
    """The module's own document (``module``, ``overlay``, ``target_state``, ...)."""
    return _load_yaml(_find_module_yaml(module_name))


def module_rules(module_name: str) -> list[dict]:
    """Every rule of a module: the hand-written pack, then the DDIC-derived sidecar."""
    rules: list[dict] = []
    for path in _module_yaml_paths(module_name):
        rules += _load_yaml(path).get("rules") or []
    return rules


def waiting_for_data(modules: list[str], coverage: list[dict]) -> dict[str, int]:
    """Per module, the enabled rules that cannot run until their data arrives: a rule reading a table the
    extraction reported ``upload_required`` (or, in a module with an unverified ``preview`` source, any
    table it did not read live). Such a rule is skipped by run_checks, so it is outside the score."""
    from checks.overrides import apply
    live = {c.get("table") for c in coverage if c.get("status") == "live"}
    upload = {c.get("table") for c in coverage if c.get("status") == "upload_required"} - live
    preview = {c.get("module") for c in coverage if c.get("status") == "preview"}
    out: dict[str, int] = {}
    for m in modules:
        try:
            rules = apply(module_rules(m), None)
        except FileNotFoundError:
            continue
        n = 0
        for r in rules:
            try:
                tables = set(tables_of(rule_columns(r)))
            except Exception as e:
                reraise_soft_limit(e)
                continue
            if tables & upload or (m in preview and tables - live):
                n += 1
        out[m] = n
    return out


@lru_cache(maxsize=None)
def is_overlay(module_name: str) -> bool:
    """An overlay module (``overlay: true``) re-judges tables other modules extract,
    e.g. S/4HANA readiness: it runs its rules only, with no generated rules, profiling,
    cleaning, dedup, mining or golden records of its own."""
    try:
        return bool(module_config(module_name).get("overlay"))
    except FileNotFoundError:
        return False


S4_KEYS = ("s4_area", "s4_impact", "simplification_item")


def _with_reference(rule: dict, dictionary, reference_values: dict[str, set[str]]) -> dict:
    """Attach the source system's live allowed values to a value-list rule.

    Resolution: the rule's explicit ``reference_table.reference_field``, else
    the field's DDIC check table (``T134.MTART`` for MARA.MTART), else the SF
    picklist. When the source system's live configuration holds that table,
    its values replace the rule's SAP-standard list — so a customer's own
    Z material types / order types are valid, not findings.
    """
    field = dictionary.resolve(rule.get("field", "")) if rule.get("field") else None
    if rule.get("reference_table") and rule.get("reference_field"):
        key = f"{rule['reference_table']}.{rule['reference_field']}"
    elif field is not None and field.picklist:
        key = f"PICKLIST.{field.picklist}"
    else:
        key = field.check_ref if field is not None else None
    out = {**rule, "_reference_key": key}
    if field is not None and field.allowed_values():
        out["_ddic_fixed"] = sorted(field.allowed_values())  # domain fixed values (DD07L)
    # live values replace the baseline unless the rule's list is narrower by design (weight units ⊂ T006)
    if key and key in reference_values and rule.get("live_reference") is not False:
        out["_live_reference"] = reference_values[key]
    return out


def target_of(rule: dict) -> str:
    """The system the data is judged fit for: ``s4hana`` for S/4HANA readiness rules, else ``ecc``."""
    return "s4hana" if baseline_of(rule) == "s4_target" else "ecc"


def baseline_of(rule: dict) -> str:
    """What a rule judges the data against: ``s4_target`` (S/4HANA readiness),
    ``sap_standard`` (a value-list rule whose check table was not extracted live,
    so it fell back to SAP's standard list) or ``live_config`` (the system's own
    configuration and master data)."""
    if rule.get("baseline"):
        return rule["baseline"]
    if rule.get("check_class") in ("referential_check", "domain_value_check") and "_live_reference" not in rule:
        return "sap_standard"
    return "live_config"


def _owner_keys(rule: dict, check_cls, frames, grain: str | None) -> list[str]:
    """Key columns of the one table whose fields the check reads, when that table is not the grain
    (the grain came from applies_when on a child); else []."""
    if not grain or rule.get("grain"):
        return []
    owners = set(tables_of(check_cls(rule).columns()))
    if len(owners) != 1 or grain in owners:
        return []
    owner = owners.pop()
    keys = frames.dictionary.keys(owner) or []
    if len(keys) >= len(frames.dictionary.keys(grain) or []):
        return []  # a text or sibling table (SKAT, EQKT keyed by SPRAS too), not a parent: keep the grain
    return [f"{owner}.{k}" for k in keys]


def rule_columns(rule: dict) -> list[str]:
    """Every ``TABLE.FIELD`` column a rule reads (field, fields, condition, applies_when)."""
    check_cls = REGISTRY.get(rule.get("check_class", ""))
    cols = check_cls(rule).columns() if check_cls else [rule["field"]] if rule.get("field") else []
    return list(dict.fromkeys(cols + list((rule.get("applies_when") or {}).keys())))


def target_columns(rule: dict) -> list[str]:
    """Columns of the table an exists_check looks references up in, or a group_sum_check
    sums (read in full, not joined)."""
    if rule.get("check_class") == "group_sum_check":
        return list(dict.fromkeys([rule["amount"], *rule["group_keys"], *(rule.get("child_when") or {})]
                                  + ([rule["sign_field"]] if rule.get("sign_field") else [])))
    if rule.get("check_class") == "all_children_check":
        return list(dict.fromkeys([*rule["group_keys"], *(rule.get("child_when") or {})]))
    if rule.get("check_class") == "reconciliation_check":
        return [f"{rule['target_table']}.{rule['target_field']}"]
    if rule.get("check_class") != "exists_check":
        return []
    t = rule["target_table"]
    own = [f for f in rule["target_fields"] if "." not in f]
    cols = [f"{t}.{f}" for f in own + list(_when_fields(rule.get("target_when")))
            + ([rule["target_since"]] if rule.get("target_since") else [])]
    if j := rule.get("target_join"):
        # target_join adds a second table keyed on `keys`; target_fields written TABLE.FIELD come from it
        cols += [f"{t}.{f}" for f in j["keys"]] + [f"{j['table']}.{f}" for f in j["keys"]]
        cols += [f for f in rule["target_fields"] if "." in f]
    return list(dict.fromkeys(cols))


def _when_fields(when: dict | None) -> list[str]:
    """Fields a ``target_when`` reads; ``any_of`` is a list of alternative contexts (OR)."""
    when = when or {}
    return list(dict.fromkeys([f for k, v in when.items() if k != "any_of" for f in [k]]
                              + [f for alt in when.get("any_of") or [] for f in alt]))


def _target_context(target: pd.DataFrame, t: str, when: dict | None, as_of: Any) -> pd.DataFrame:
    """Target rows satisfying ``target_when``: its plain conditions AND (any of ``any_of``)."""
    when = when or {}
    rows = apply_context(target, {f"{t}.{k}": v for k, v in when.items() if k != "any_of"}, as_of)
    alts = when.get("any_of")
    if not alts:
        return rows
    keep = pd.Series(False, index=rows.index)
    for alt in alts:
        keep |= rows.index.isin(apply_context(rows, {f"{t}.{k}": v for k, v in alt.items()}, as_of).index)
    return rows[keep]


def _with_targets(rule: dict, frames: TableFrames, as_of: Any = None) -> dict | str | None:
    """The rule with its target key set; None when the target table was not read; a reason
    when it was read incompletely (a reference to a record outside the read is not missing)."""
    t = rule["target_table"]
    if t in getattr(frames, "incomplete", set()) | getattr(frames, "partial", set()):
        return f"not evaluated: {t} was not read in full (incomplete, windowed or scoped download)"
    j = rule.get("target_join")
    if j and j["table"] in getattr(frames, "incomplete", set()) | getattr(frames, "partial", set()):
        return f"not evaluated: {j['table']} was not read in full (incomplete, windowed or scoped download)"
    target = frames.frames.get(t)
    since = f"{t}.{rule['target_since']}" if rule.get("target_since") and not j else None
    own = [c for c in target_columns(rule) if c.startswith(f"{t}.") and c != since]
    if target is None or any(c not in target.columns for c in own):
        return None
    keys = [f if "." in f else f"{t}.{f}" for f in rule["target_fields"]]
    starts = None
    if since and since in target.columns:  # optional: a tenant without the date judges every record as before
        held = target[list(dict.fromkeys(keys + [since]))]
        starts = (pd.Series(pd.to_datetime(held[since], errors="coerce", utc=True).to_numpy(), index=key_of(held, keys))
                  .groupby(level=0).min())
    target = _target_context(target[own], t, rule.get("target_when"), as_of)
    if j:
        other = frames.frames.get(j["table"])
        theirs = [c for c in target_columns(rule) if c.startswith(f"{j['table']}.")]
        if other is None or any(c not in other.columns for c in theirs):
            return None
        target = target.merge(other[theirs].drop_duplicates(), how="inner",
                              left_on=[f"{t}.{f}" for f in j["keys"]], right_on=[f"{j['table']}.{f}" for f in j["keys"]])
    return {**rule, "_target_values": target_keys(target, keys),
            **({"_target_since": starts} if starts is not None else {})}


def _with_target_sums(rule: dict, frames: TableFrames, as_of: Any = None) -> dict | str | None:
    """The rule with the target table's total; None when it was not read; a reason when it was
    read incompletely.

    Same refusal as _with_targets: a total computed over a partial or windowed target is not a
    reconciliation, it is a false difference, so the rule is left unevaluated.
    """
    from checks.base import sap_number

    t = rule["target_table"]
    if t in getattr(frames, "incomplete", set()) | getattr(frames, "partial", set()):
        return f"not evaluated: {t} was not read in full (incomplete, windowed or scoped download)"
    target = frames.frames.get(t)
    if target is None:
        return None
    col = f"{t}.{rule['target_field']}"
    if col not in target.columns:
        return None
    when = {f"{t}.{k}": v for k, v in (rule.get("target_when") or {}).items()}
    rows = apply_context(target[[col]], when, as_of)
    return {**rule, "_target_total": float(sap_number(rows[col]).fillna(0).sum())}


def _with_child_sums(rule: dict, frames: TableFrames) -> dict | None:
    """The rule with its child totals per parent key; None when the child table was not read."""
    child = frames.frames.get(tables_of([rule["amount"]])[0])
    if child is None or any(c not in child.columns for c in target_columns(rule)):
        return None
    child = child[list(dict.fromkeys(target_columns(rule)))]
    return {**rule, "_child_sums": child_sums(rule, apply_context(child, rule.get("child_when")))}


def _with_child_stats(rule: dict, frames: TableFrames) -> dict | None:
    """The rule with child row counts per parent key (all, and those matching ``child_when``);
    None when the child table was not read."""
    child = frames.frames.get(tables_of(list(rule["group_keys"]))[0])
    if child is None or any(c not in child.columns for c in target_columns(rule)):
        return None
    child = child[list(dict.fromkeys(target_columns(rule)))]
    keys = list(rule["group_keys"])
    live = child[~pd.concat([is_blank(child[k]) for k in keys], axis=1).any(axis=1)]
    total = key_of(live, keys).value_counts()
    match = key_of(apply_context(live, rule.get("child_when")), keys).value_counts()
    return {**rule, "_child_total": total.to_dict(), "_child_match": match.to_dict()}


def extract_target_columns(rule: dict) -> list[str]:
    """Target columns the rule adds to its own object's extract. A cross_object rule's target belongs to another
    licensed object: looked up only when that object is in the same run, never pulled in on the rule's account."""
    return [] if rule.get("cross_object") else target_columns(rule)


def get_required_columns(module_name: str, include_disabled: bool = False) -> set[str]:
    """Every column the rules of a module read, for column pruning at extraction.

    Only rules that will actually run are counted. A disabled rule (the DDIC-derived ones ship
    ``enabled: false``) never evaluates, so reading its fields costs extraction time and memory
    for nothing - on ``material_master`` that was 42 of MARC's 140 columns and most of MARA's
    124, on tables of millions of rows. ``include_disabled`` is for callers that need the full
    rule set regardless (rule editing, coverage reporting).
    """
    rules = module_rules(module_name)
    if not include_disabled:
        rules = [r for r in rules if r.get("enabled", True)]
    cols = {c for rule in rules
            for c in rule_columns(rule) + extract_target_columns(rule)
            + auto_fix.columns(rule) + auto_fix.reference_columns(rule)}
    tables = tables_of(cols)
    return (cols | {f"{t}.{f}" for t in tables for f in fields_for(t)}
            | set(record_context.status_columns(tables)))  # active / blocked state per flagged record


def run_rule(rule: dict, frames: TableFrames, reference_values: dict[str, set[str]] | None = None,
             suppressed: dict[str, tuple[list[str], set[str]]] | None = None, *,
             as_of: Any = None, sap_utc_offset_seconds: int | None = None) -> tuple[dict, CheckResult | None]:
    """Evaluate one rule at its grain: (rule as evaluated, result or None when not applicable).

    ``as_of`` is the date date-relative rules measure age against (the version's
    snapshot date); None means now. ``sap_utc_offset_seconds`` is the source
    system's offset from UTC (SAP dates are system-local); None means 0."""
    if rule.get("_layers"):  # regional and country entries: one scoped run per layer, merged under the rule's id
        from checks.layers import run_layered
        return run_layered(rule, lambda v: run_rule(v, frames, reference_values, suppressed, as_of=as_of,
                                                    sap_utc_offset_seconds=sap_utc_offset_seconds))
    if as_of is not None:
        as_of = as_of_time(as_of)
        rule = {**rule, "_as_of": as_of.isoformat()}
    if sap_utc_offset_seconds is not None:
        rule = {**rule, "_sap_utc_offset_seconds": sap_utc_offset_seconds}
    check_cls = REGISTRY[rule["check_class"]]
    if rule["check_class"] == "null_check" and rule.get("zero_is_blank") is not False:
        f = frames.dictionary.resolve(rule.get("field") or "")
        if rule.get("zero_is_blank") or (f is not None and f.type in ZERO_IS_BLANK_TYPES):
            rule = {**rule, "_zero_is_blank": True}
    partial = sorted(set(tables_of(rule_columns(rule) + target_columns(rule))) & getattr(frames, "incomplete", set()))
    if rule.get("check_class") in _WHOLE_GROUP and partial:
        # a group missing rows in the extract (document lines, PO history, validity
        # periods) is not an unbalanced / unmatched / interrupted group
        return rule, check_cls(rule)._error(frames.flat if frames.flat is not None else pd.DataFrame(),
                                            f"not evaluated: extraction of {', '.join(partial)} is incomplete")
    if _missing_context_field(rule, frames):
        return rule, None  # decided from the columns alone: nothing decoded for a rule that cannot apply
    if rule.get("check_class") in ("referential_check", "domain_value_check"):
        rule = _with_reference(rule, frames.dictionary, reference_values or {})
    if rule.get("check_class") in ("exists_check", "reconciliation_check"):
        # reconciliation used to sit inside the exists_check branch, where its ternary could
        # never select _with_target_sums: the class then saw no _target_total, returned an
        # empty population, and scored 100 % — a silent PASS on an unchecked ledger. The unit
        # tests injected the total themselves, so only the runner path hid it (test_reconciliation_wiring).
        resolved = _with_target_sums(rule, frames, as_of) if rule.get("check_class") == "reconciliation_check" \
            else _with_targets(rule, frames, as_of)
        if resolved is None:
            # the referenced table is not in the extract; for a cross_object rule that means the other
            # object was not extracted with this one, reported apart from a coverage gap
            return ({**rule, "_skip": "other_object_not_extracted"} if rule.get("cross_object") else rule), None
        if isinstance(resolved, str):
            return rule, check_cls(rule)._error(frames.flat if frames.flat is not None else pd.DataFrame(), resolved)
        rule = resolved
    try:
        if rule.get("check_class") == "group_sum_check":
            summed = _with_child_sums(rule, frames)
            if summed is None:
                return rule, None  # the child table is not in the extract
            rule = summed
        if rule.get("check_class") == "all_children_check":
            stats = _with_child_stats(rule, frames)
            if stats is None:
                return rule, None  # the child table is not in the extract
            rule = stats
        cols, g, excl, optional = _frame_inputs(rule, check_cls, frames, suppressed)
        # the state flags a failing record keeps: the same tables the lazy frame decodes them from
        rule = {**rule, "_status_tables": [g] if g else tables_of(cols)}
        cf = (rule.get("_cost") or {}).get("field")
        # parent-table flags (LFA1.LOEVM for an LFB1 rule), the cost field (EKPO.NETWR) and auto_fix
        # inputs join at the same grain, in one build; else cost falls back to severity and
        # auto_fix proposes nothing
        need = [c for x in excl for c in (x.get("fields") or [x["field"]])]
        extra = need + [c for c in [cf, *auto_fix.columns(rule)] if c]
        built = None
        # all in one build; when the cost / auto_fix columns cannot join at this grain, the
        # exclusion flags still do
        for wanted in (extra, need) if extra != need else (extra,):
            if g and wanted:
                try:
                    built = frames.frame_for(list(dict.fromkeys(cols + wanted)), grain=g, optional=optional)
                except ValueError:
                    built = None
                if built is not None:
                    break
        if built is None:
            built = frames.frame_for(cols, grain=rule.get("grain"), optional=optional)
        if built is None:
            return rule, None  # a table/field this rule needs is not in the extract
        frame, grain, key_cols = built
        if frames.lazy and key_cols:
            # what the frame holds for this rule alone: the rule's columns and the grain's key, not what
            # the group's shared frame gained or the join keys, so lazy and eager runs give the same
            # record context; masks then copy only these
            keep = set(cols) | set(optional) | set(key_cols) | set(_owner_keys(rule, check_cls, frames, grain))
            frame = frame[[c for c in frame.columns if c in keep]]
        norm = frames._norm if frames.lazy and grain else None
        for field in (rule.get("applies_when") or {}) if norm is not None else ():
            _context_values(frame, field, norm)  # stripped once on the unfiltered frame, reused by later rules
        frame, excluded = exclude(frame, excl, frames, norm=norm)
        scoped = apply_context(frame, rule.get("applies_when"), as_of, norm=norm)
        if len(scoped) == 0:
            # A field the system's field-status config hides for every record in its population
            # is blank by design, not a data gap and not an empty table — keep it distinct from
            # "no records" so the run can tell suppressed (by config) apart from unmaintained
            # (blank without a config reason, _unmaintained below).
            if excluded.get("hidden_by_field_status"):
                return {**rule, "_skip": "field_suppressed"}, None
            return {**rule, "_skip": "not_applicable"}, None  # no records in the rule's population
        if owner := _owner_keys(rule, check_cls, frames, grain):
            # the check reads only a parent's fields and the grain is a child only for applies_when
            # (an active employment, a sales org, an open item): judge each parent record once, so a
            # person with two employments or a material in five sales orgs is not flagged five times
            if all(k in scoped.columns for k in owner):
                scoped, key_cols, grain = scoped.drop_duplicates(owner), owner, owner[0].partition(".")[0]
        check = check_cls(rule)
        if norm is not None and isinstance(check, CrossFieldCheck):
            check.typed_cache = norm  # typed columns reused by later rules with the same rows
        result = check.run(scoped, key_cols=key_cols, grain=grain)
        if (cap := rule.get("_capture")) is not None:  # failing_sample / build_tests ask for the frame behind the result
            cap.update(check=check, scoped=scoped, frame=frame, key_cols=key_cols, grain=grain)
        if result is not None and excluded:
            result.details["population_excluded"] = excluded
        if result is not None:
            result.details["baseline"] = baseline_of(rule)
            result.details.update({"target": target_of(rule), **{k: rule[k] for k in S4_KEYS if rule.get(k)}})
        if result is not None and result.affected_count and not result.error and auto_fix.enabled(rule):
            result.record_fixes = _auto_fixes(rule, check, scoped, result, frames)
        if _unmaintained(rule, result):
            # Every row blank is one systemic observation, not affected_count record
            # defects: the field is unpopulated, so a presence check cannot discriminate.
            # Counting it as defects put 12.2M of material_master's 38.2M flagged rows on
            # optional fields the system never populates (MVKE.DWERK: blank 200000/200000)
            # and drove those rules' scores to 0.00. Returned as a skip so it stays
            # visible in the run's stats and counts as unevaluated rather than as quality.
            # Named in the log: the module total alone would hide which fields are dead.
            if result is not None:
                logger.warning(f"Unmaintained field, not scored: {rule.get('id')} {rule.get('field')} "
                               f"blank in {result.affected_count}/{result.total_count} rows ({rule.get('severity')})")
            return {**rule, "_skip": "field_unmaintained"}, None
        return rule, result
    except SoftTimeLimitExceeded:  # the task's time limit ends the run, never one rule
        raise
    except Exception as e:
        logger.error(f"Exception in check {rule.get('id')}: {e}", exc_info=True)
        return rule, check_cls(rule)._error(frames.flat if frames.flat is not None else pd.DataFrame(), str(e))


def failing_sample(rule: dict, frames: TableFrames, refs: dict | None, n: int, seed: int) -> dict:
    """A uniform random sample of the records ``rule`` fails (Phase 2 wave 5, precision gate).

    Runs the rule exactly as ``run_rule`` does, then draws ``min(n, hits)`` of the check's own failing positions with
    ``numpy.random.default_rng(seed)``. The 100,000 cap on kept keys does not apply, so the draw is uniform over every
    failing record. Keys and masked values are built for the drawn rows only. Same frames and seed, same sample."""
    import numpy as np

    from checks.base import _dedupe_evaluation, find_id_field

    out: dict = {"evaluated": False, "reason": None, "population": 0, "hits": 0, "census": False, "keys": [],
                 "grain": None, "values": [], "strata": None}
    cap: dict = {}
    ruled, result = run_rule({**{k: v for k, v in rule.items() if k != "auto_fix"}, "_capture": cap}, frames, refs)
    if result is None or "check" not in cap:
        out["reason"] = str(ruled.get("_skip") or "the extraction holds no records for this rule's fields")
        return out
    if result.error:
        out["reason"] = str(result.error)
        return out
    check, scoped, ev = cap["check"], cap["scoped"], cap["check"].evaluation
    if rule.get("dedupe_on") and all(c in scoped.columns for c in rule["dedupe_on"]):
        ev = _dedupe_evaluation(scoped, ev, rule["dedupe_on"])
    pos = np.flatnonzero(ev.failing.to_numpy())
    hits = int(len(pos))
    pick = pos if hits <= n else np.sort(np.random.default_rng(seed).choice(pos, size=n, replace=False))
    rows = scoped.iloc[pick]
    keys = [c for c in (result.details.get("record_key_fields") or []) if c in scoped.columns]
    if not keys and len(scoped.columns):
        keys = [find_id_field(scoped)]  # the same fallback as BaseCheck._result
    shown = [c for c in dict.fromkeys(keys + check.columns()) if c in rows.columns]
    table = (rule.get("field") or (rule.get("fields") or [""])[0]).partition(".")[0]
    strata = None
    for col in (f"{table}.BUKRS", f"{table}.WERKS"):
        if col in scoped.columns and hits:
            strata = {"field": col, "groups_total": int(scoped[col].iloc[pos].nunique()),
                      "groups_in_sample": int(rows[col].nunique())}
            break
    out.update(evaluated=True, population=int(ev.population.sum()), hits=hits, census=hits <= n,
               keys=[str(k) for k in record_keys(rows, keys)] if hits else [], grain=cap.get("grain"),
               values=failing_values(rows, shown) if hits else [], strata=strata)
    return out


def _unmaintained(rule: dict, result: "CheckResult | None") -> bool:
    """A presence check whose field is effectively blank in every row of its population.

    For a ``null_check`` the failing fraction *is* the field's blank rate over the rows the
    rule judged, so a rule failing all but a handful of rows is describing an unmaintained
    field — one systemic gap, not one defect per row.

    The bar is ``UNMAINTAINED_FAIL_RATIO`` rather than exact equality because the last few
    populated rows are noise, not signal: on material_master MVKE.DWERK is blank in 200000
    of a 200000-row profile but the check still passed 50 of 5,728,702 rows.

    Scoped to low and medium presence checks on purpose. A uniqueness, validity or cross-field
    rule failing 100% means something is genuinely broken; and a *critical* or *high* field
    blank in every record is a systemic gap that must stay in the score and the coverage
    (and, for critical, keep capping the score), not be filed away as an unmaintained column.

    Also requires a population of at least ``UNMAINTAINED_MIN_ROWS``. Over a handful of rows
    "every value is blank" carries no information — one missing telephone number in a
    one-record population is a defect, not an unmaintained column — so a small population is
    always judged on its merits.
    """
    if rule.get("check_class") != "null_check" or rule.get("severity") in ("critical", "high"):
        return False
    if result is None or result.error or result.total_count < UNMAINTAINED_MIN_ROWS:
        return False
    return result.affected_count / result.total_count >= UNMAINTAINED_FAIL_RATIO


def _frame_inputs(rule: dict, check_cls: type[BaseCheck], frames: TableFrames,
                  suppressed: dict[str, tuple[list[str], set[str]]] | None
                  ) -> tuple[list[str], str | None, list[dict], list[str]]:
    """(columns, grain, population exclusions, optional columns) of a rule's frame."""
    cols = rule_columns(rule)
    g = frames.grain_for(cols, rule.get("grain"))
    excl = exclusions(rule, [g] if g else tables_of(cols), cols)
    hidden = (suppressed or {}).get(rule.get("field", ""))
    if hidden and rule.get("check_class") != "field_status_check":
        # the system's own field status hides this field for these groups: nothing to fill there
        excl = excl + [{"id": "hidden_by_field_status", "fields": hidden[0], "values": sorted(hidden[1])}]
    # records another rule already flags for the same field (checks/field_fitness.dedupe): blamed once there
    excl = excl + list(rule.get("covered_by") or [])
    cf = (rule.get("_cost") or {}).get("field")
    # read when their table is joined anyway: optional check inputs, exclusion flags,
    # the cost field and auto_fix inputs (a lazily decoded frame holds nothing else)
    optional = list(dict.fromkeys(check_cls(rule).optional_columns()
                                  + [c for x in excl for c in (x.get("fields") or [x["field"]])]
                                  + [c for c in [cf, *auto_fix.columns(rule)] if c]
                                  # classification codes kept per failing record (self-tune)
                                  + [c for c in record_context.columns(rule) if c not in cols]
                                  # active / inactive / blocked state per failing record
                                  + [c for c in record_context.status_columns([g] if g else tables_of(cols))
                                     if c not in cols]
                                  # the owner's keys, so a lazy frame can re-grain to it like an eager one
                                  + [c for c in _owner_keys(rule, check_cls, frames, g) if c not in cols]))
    return cols, g, excl, optional


def _missing_context_field(rule: dict, frames: TableFrames) -> bool:
    """True when an ``applies_when`` field is not a column of its extracted table, so
    apply_context would leave no records (a {blank: true} condition on it still holds)."""
    cols = rule_columns(rule)
    if (not rule.get("applies_when") or any(t in frames.unsplittable for t in tables_of(cols))
            or frames.path_tables(cols, rule.get("grain")) is None):  # no join path: run_rule reports it
        return False
    for field, allowed in rule["applies_when"].items():
        src = frames.frames.get(field.partition(".")[0])
        if src is not None and field not in src.columns and not (isinstance(allowed, dict) and set(allowed) == {"blank"}):
            return True
    return False


def _auto_fixes(rule: dict, check: BaseCheck, scoped: pd.DataFrame, result: CheckResult,
                frames: TableFrames) -> list[dict] | None:
    """Self-verified auto_fix record fixes for every failing record (capped at auto_fix.MAX_PROPOSALS)."""
    field = rule.get("field", "")
    table, _, name = field.rpartition(".")
    if field not in scoped.columns or is_sensitive(table, name):
        return None  # personal data never leaves the extraction as a proposed value
    ev = check.evaluation  # what run() just evaluated on ``scoped`` (before dedupe_on)
    if ev is None:
        return None
    # the proposals are verified on edited values: a fresh check, never one holding typed columns
    basis: dict[int, str] = {}
    hits = auto_fix.proposals(rule, scoped, ev.failing, frames.frames, type(check)(rule).evaluate, basis)
    if not hits:
        return None
    keys = result.details.get("record_key_fields") or []
    rows = scoped.iloc[sorted(hits)]
    shown = [c for c in dict.fromkeys(keys + check.columns()) if c in rows.columns]
    recs = failing_values(rows, shown)
    rk = record_keys(rows, keys).tolist()
    for rec, k in zip(recs, rk):
        rec["record_key"] = str(k)
    props = {str(k): hits[p] for k, p in zip(rk, sorted(hits))}
    fixes = FixGenerator().build_record_fixes(
        recs, result.details.get("id_field_used") or "record_key", field, rule.get("fix_map") or {},
        rule.get("record_fix_template"), table or None, props)
    why = {str(k): basis[p] for k, p in zip(rk, sorted(hits)) if p in basis}
    for f in fixes:  # the evidence behind a derived value is what the steward reads first
        if f.record_key in why:
            f.fix_instruction = f"{why[f.record_key]}. {f.fix_instruction}".strip()
    return [dict(vars(f)) for f in fixes]  # flat dataclasses: asdict's deepcopy is the cost


def _rule_columns(rule: dict, frames: TableFrames,
                  suppressed: dict[str, tuple[list[str], set[str]]] | None) -> tuple[set[str], dict[str, int]]:
    """(every column the rule reads, {column: stripped copies the rule keeps}); empty for a rule
    that skips. ``exclude`` and ``apply_context`` each keep their own copy of a field."""
    try:
        if rule.get("check_class") not in REGISTRY or _missing_context_field(rule, frames):
            return set(), {}
        cols, _, excl, optional = _frame_inputs(rule, REGISTRY[rule["check_class"]], frames, suppressed)
        stripped: dict[str, int] = {}
        for c in [c for x in excl for c in (x.get("fields") or [x["field"]])] + list(rule.get("applies_when") or {}):
            stripped[c] = stripped.get(c, 0) + 1
        return set(cols) | set(optional), stripped
    except Exception as e:  # run_rule reports it
        reraise_soft_limit(e)
        return set(), {}


def _group_columns(rules: list[dict], frames: TableFrames,
                   suppressed: dict[str, tuple[list[str], set[str]]] | None) -> set[str]:
    """Every column the rules of one grain read (rules that will skip excluded)."""
    return set().union(*(_rule_columns(r, frames, suppressed)[0] for r in rules))


def _prefetch_plan(order: list[int], rules: list[dict], grain: str, frames: TableFrames,
                   suppressed: dict[str, tuple[list[str], set[str]]] | None, budget: int) -> dict[int, set[str]]:
    """{first rule of a batch: the columns to prefetch for it}. Walking ``order``, a batch grows
    while its estimated decoded bytes stay within ``budget``; a rule over it alone gets an empty
    set, so it builds its own frame as before."""
    plan: dict[int, set[str]] = {}
    cur: set[str] = set()
    again: dict[str, int] = {}
    start: int | None = None
    for i in order:
        cols, stripped = _rule_columns(rules[i], frames, suppressed)
        if not cols:
            continue
        cols = {c for c in cols if (pt := frames.path_tables([c], grain)) is not None and pt <= set(frames.frames)
                and c in frames.frames[c.partition(".")[0]].columns}
        if frames.estimate_bytes(cols, grain, stripped) > budget:
            plan[i], cur, again, start = set(), set(), {}, None
        elif start is not None and frames.estimate_bytes(cur | cols, grain, merged := {
                c: max(again.get(c, 0), stripped.get(c, 0)) for c in again.keys() | stripped.keys()}) <= budget:
            cur |= cols
            again = merged
            plan[start] = cur
        else:
            start, cur, again = i, set(cols), dict(stripped)
            plan[i] = cur
    return plan


def logic_hash(rule: dict) -> str:
    """Stable id of a rule's logic: the parsed rule as canonical JSON (sorted keys, so YAML key order and
    whitespace do not count), without the runner's own ``_`` keys (but with ``_layers``: a layer changes the logic),
    hashed by checks/lifecycle.rule_hash."""
    from checks.lifecycle import rule_hash
    return rule_hash({k: v for k, v in rule.items() if not str(k).startswith("_") or k == "_layers"})


def run_checks(
    module_name: str,
    data: pd.DataFrame | TableFrames,
    tenant_id: str,
    reference_values: dict[str, set[str]] | None = None,
    overrides: dict[str, dict] | None = None,
    extra_rules: list[dict] | None = None,
    suppressed: dict[str, tuple[list[str], set[str]]] | None = None,
    cost_model: dict | None = None,
    *,
    as_of: Any = None,
    sap_utc_offset_seconds: int | None = None,
    prefetch_budget: int | None = None,
    on_progress: Callable[[int, int, str], None] | None = None,
    stats: dict[str, int] | None = None,
    on_result: Callable[[CheckResult], None] | None = None,
) -> list[CheckResult]:
    """Load a module's YAML rules and evaluate each at its correct record grain.

    ``data`` is either per-table frames (live extraction) or a flat
    ``TABLE.FIELD`` frame (upload), which is split by DDIC key where possible.
    ``reference_values`` maps ``TABLE.FIELD`` of a configuration table (e.g.
    ``T077Y.KTOKK``) to the values read live from the source system; referential
    rules naming that ``reference_table`` use them instead of their SAP-standard list.
    ``as_of`` is the snapshot date that ageing, freshness and future-date rules
    measure against; None means now (wall clock).
    ``stats`` (out) counts rules that produced no result: ``not_applicable`` (no records in
    the rule's population) and ``not_evaluable`` (table, field or reference not in the extract).
    ``on_result`` receives each result as it is produced, while it still holds every failing
    record key (``_all_failing_keys``); the keys are dropped right after.
    """
    config = module_config(module_name)
    from checks.overrides import apply
    # HQ / tenant governance (checks/overrides.py) applies to generated rules too
    rules = apply(module_rules(module_name) + [r for r in (extra_rules or []) if r.get("module") == module_name],
                  overrides)
    # each result records the logic that produced it: a hash of the effective rule (YAML plus governance)
    logic = [logic_hash(r) for r in rules]
    module = config.get("module", module_name)
    frames = data if isinstance(data, TableFrames) else TableFrames.from_flat(data, module=module)
    frames.module = module
    reference_values = reference_values or {}

    results: list[CheckResult] = []
    result_rules: list[dict] = []
    skipped = 0

    total_rules = len(rules)
    for rule in rules:
        rule["module"] = module
        rule["_cost"] = cost.resolve(rule, cost_model)

    # evaluate grouped by grain (then table set) so a lazily held bundle joins and decodes one
    # group at a time; results go back in rule order
    def group_of(rule: dict) -> tuple[str, tuple[str, ...]]:
        try:
            cols = rule_columns(rule) if rule.get("check_class") in REGISTRY else []
            return frames.grain_for(cols, rule.get("grain")) or "", tuple(sorted(tables_of(cols)))
        except Exception as e:
            reraise_soft_limit(e)
            return "", ()
    groups = [group_of(r) for r in rules]
    done_by_rule: dict[int, tuple[dict, CheckResult] | None] = {}
    prev: str | None = None
    plan: dict[int, set[str]] = {}
    order = sorted(range(total_rules), key=lambda i: groups[i])
    if prefetch_budget is None:
        from api.config import settings
        prefetch_budget = settings.checks_prefetch_budget_bytes
    budget = prefetch_budget
    frames.set_cache_budget(budget)
    try:
        for done, i in enumerate(order):
            rule = rules[i]
            if groups[i][0] != prev:
                prev = groups[i][0]
                frames.clear_cache()
                plan = {}
                if prev and frames.lazy:
                    plan = _prefetch_plan([j for j in order if groups[j][0] == prev], rules, prev, frames,
                                          suppressed, budget)
            if i in plan:
                try:  # best effort: a rule that finds nothing prefetched builds its own frame
                    frames.prefetch(plan[i], prev)
                except SoftTimeLimitExceeded:
                    raise
                except Exception as e:
                    logger.warning(f"Prefetch for grain {prev} failed, evaluating rule by rule: {e}")
                    frames.clear_cache()
            if on_progress is not None:
                try:
                    on_progress(done, total_rules, rule.get("id", "UNKNOWN"))
                except SoftTimeLimitExceeded:
                    raise
                except Exception:  # progress is UX only
                    pass
            t0 = time.monotonic()
            check_cls = REGISTRY.get(rule.get("check_class", ""))
            if check_cls is None:
                done_by_rule[i] = (rule, CheckResult(
                    check_id=rule.get("id", "UNKNOWN"), module=module, field=rule.get("field", ""),
                    severity=rule.get("severity", "medium"), dimension=rule.get("dimension", ""),
                    passed=False, affected_count=0, total_count=0, pass_rate=0.0,
                    message=rule.get("message", ""), details={},
                    error=f"Unknown check_class: {rule.get('check_class')}",
                ))
                continue

            rule, result = run_rule(rule, frames, reference_values, suppressed, as_of=as_of,
                                    sap_utc_offset_seconds=sap_utc_offset_seconds)
            if (took := time.monotonic() - t0) > 60:
                logger.warning(f"Slow rule {rule.get('id')} in module '{module}': {took:.0f}s")
            if result is not None:
                # failing keys are fed and dropped as each result lands, not held until the end
                try:
                    if on_result is not None:
                        on_result(result)
                finally:
                    result._all_failing_keys = None  # release the full key Series even if on_result raises
            # the resolved target keys / child sums served this rule only; not held for the whole run
            done_by_rule[i] = ({k: v for k, v in rule.items() if k not in ("_target_values", "_child_sums")}, result)
    finally:
        frames.clear_cache()
    for i in range(total_rules):
        rule, result = done_by_rule[i]
        if result is None:
            skipped += 1
            if stats is not None:
                why = rule.get("_skip", "not_evaluable")
                stats[why] = stats.get(why, 0) + 1
            continue
        result.rule_hash = logic[i]
        result.details = {**(result.details or {}), "rule_hash": logic[i]}
        results.append(result)
        result_rules.append(rule)

    if skipped:
        # Break the skip reasons down rather than calling every skip "tables/fields not in
        # extract": a rule with no records in its population (not_applicable) or on a field
        # nobody populates (field_unmaintained) is not a missing-table gap.
        reasons = ", ".join(f"{k}={v}" for k, v in sorted((stats or {}).items()) if v)
        logger.info(f"Module '{module}': skipped {skipped} checks ({reasons})")
    logger.info(f"Module '{module}': ran {len(results)} checks, {sum(1 for r in results if r.passed)} passed")

    # Enrich failing results with deterministic fix recommendations
    fix_gen = FixGenerator()
    for i, result in enumerate(results):
        if result.passed or result.error:
            continue

        try:
            rule = result_rules[i]

            # Build rule_context from YAML fields
            rule_context: dict = {}
            for key in ("why_it_matters", "rule_authority", "sap_impact", "valid_values_with_labels",
                        *S4_KEYS):
                if rule.get(key):
                    rule_context[key] = rule[key]
            if target_of(rule) == "s4hana":
                rule_context["target"] = "s4hana"

            fix_map = rule.get("fix_map", {})
            if not fix_map:
                results[i] = result.model_copy(update={"rule_context": rule_context or None})
                continue

            # Build value_fix_map from distinct_invalid_values in details
            value_fix_map = None
            distinct = result.details.get("distinct_invalid_values", {})
            if distinct:
                vfm = fix_gen.build_value_fix_map(
                    distinct, fix_map, rule.get("valid_values_with_labels")
                )
                value_fix_map = {k: asdict(v) for k, v in vfm.items()}

            # record_fixes: auto_fix proposals (run_rule) plus advisory fixes for the
            # sample records without one
            record_fixes = list(result.record_fixes or [])
            covered = {f.get("record_key") for f in record_fixes}
            samples = [r for r in result.details.get("sample_failing_records", [])
                       if r.get("record_key") not in covered]
            if samples:
                field = rule.get("field", "")
                rf_list = fix_gen.build_record_fixes(
                    sample_failing_records=samples,
                    id_field=result.details.get("id_field_used") or "record_key",
                    check_field=field,
                    fix_map=fix_map,
                    record_fix_template=rule.get("record_fix_template"),
                    table_name=field.split(".")[0] if "." in field else None,
                )
                record_fixes += [asdict(rf) for rf in rf_list]

            results[i] = result.model_copy(update={
                "rule_context": rule_context or None,
                "value_fix_map": value_fix_map,
                "record_fixes": record_fixes or None,
            })
        except Exception as e:
            reraise_soft_limit(e)
            logger.warning(f"Fix enrichment failed for {result.check_id}: {e}")

    return results
