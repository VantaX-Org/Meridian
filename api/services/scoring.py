import re
from collections.abc import Iterable
from typing import Optional

import pandas as pd
from pydantic import BaseModel

from checks.base import CheckResult

DEFAULT_WEIGHTS = {
    "completeness": 0.25,
    "accuracy": 0.25,
    "consistency": 0.20,
    "timeliness": 0.10,
    "uniqueness": 0.10,
    "validity": 0.10,
}
# Rule dimensions outside the six DAMA ones that score under one of them. 68 rules declare
# ``lifecycle`` (status and date progression of an object: is it still current) or ``freshness``
# (age of the data); both are timeliness. Without this they matched none of the six and never
# counted. The six weights are unchanged: these rules join timeliness's population.
DIMENSION_ALIASES = {"lifecycle": "timeliness", "freshness": "timeliness"}
# The aliases are also reported on their own as sub-scores (DQSResult.sub_scores): shown, never weighted.
SUB_DIMENSIONS = tuple(sorted(DIMENSION_ALIASES))


def scoring_dimension(dimension: Optional[str]) -> str:
    """The DAMA dimension a rule's declared dimension scores under (itself for the six)."""
    d = (dimension or "").strip().lower()
    return DIMENSION_ALIASES.get(d, d)


def dimensions_scored_as(dimension: str) -> list[str]:
    """Every declared dimension that scores under ``dimension`` (itself first, then its aliases)."""
    return [dimension, *sorted(a for a, d in DIMENSION_ALIASES.items() if d == dimension)]


# The one band set. Composite DQS at or above ``target`` passes (go), at or above
# ``warning`` warns (conditional), else fails; below ``critical`` is the deepest band.
DEFAULT_THRESHOLDS = {"target": 90.0, "warning": 75.0, "critical": 60.0}
_LEGACY_THRESHOLD_KEYS = {"pass": "target", "warn": "warning"}  # configs saved before the rename
# C1: a rule's weight in its dimension. C2: how hard its failing share counts.
DEFAULT_SEVERITY_WEIGHTS = {"critical": 4.0, "high": 3.0, "medium": 2.0, "low": 1.0}
DEFAULT_SEVERITY_MULTIPLIERS = {"critical": 5.0, "high": 2.0, "medium": 1.0, "low": 1.0}
# C3: a failing critical rule caps the score only at or above this failing share or row count.
DEFAULT_CRITICAL_TOLERANCE = {"pct": 0.1, "rows": 25}
LOW_CONFIDENCE_COVERAGE = 0.70
# Coverage confidence per dimension: a dimension backed by fewer than LOW_COVERAGE_RULES rules or
# LOW_COVERAGE_FIELDS distinct fields is flagged low coverage. Its confidence is
# rules / FULL_COVERAGE_RULES (at most 1); the opt-in ``coverage_weighted`` scoring multiplies each
# dimension weight by it, so a dimension measured by one rule no longer carries its full weight.
LOW_COVERAGE_RULES = 5
LOW_COVERAGE_FIELDS = 3
FULL_COVERAGE_RULES = 10
# Impact ranking weight per severity: one source for the reports and the Insights endpoints.
SEV_WEIGHT = {"critical": 8, "high": 4, "medium": 2, "low": 1}
# ponytail: clean-record key sets are held in memory; past this many failing driving-object
# keys the figure is reported as null. Spill to disk / a bitmap if large tenants need it.
CLEAN_KEY_CEILING = 5_000_000
CLEAN_KEY_CHUNK = 1_000_000  # failing keys projected per slice in CleanRecords.add


class DQSResult(BaseModel):
    module: str
    composite_score: Optional[float]  # 0.0 to 100.0; None when no rule executed (not measured)
    raw_score: Optional[float] = None  # the weighted dimension average before the critical cap
    dimension_scores: dict  # {dimension: score} for all 6 dimensions
    dimension_coverage: dict = {}  # {dimension: n_checks backing the score}
    # {dimension: {rules, fields, confidence, low}}: how well each dimension score is backed
    dimension_confidence: dict = {}
    # lifecycle and freshness scored on their own; reported only, they weigh nothing (they score in timeliness)
    sub_scores: dict = {}
    coverage_weighted: bool = False  # the tenant opted in: dimension weights x coverage confidence
    critical_count: int
    high_count: int
    medium_count: int
    low_count: int
    total_checks: int
    passing_checks: int
    capped: bool
    cap_reason: Optional[str] = None
    errored_checks: int = 0          # checks that could not be evaluated — excluded from the score
    weights: dict = {}               # effective (normalised) weights over measured dimensions
    tier: Optional[str] = None       # pass | warn | fail against the tenant's thresholds
    # C3: failing critical rules over tolerance, e.g. "MM140: 3.2% of MARA rows"
    critical_breaches: list[str] = []
    # C2: severity-scaled rule score r' where it differs from the pass rate r (failing rules)
    rule_scores: dict[str, float] = {}
    # C5: executed / (executed + not evaluable + errored); not applicable rules are out of it
    skipped_checks: int = 0          # not evaluable: a table, field or value list missing
    not_applicable_checks: int = 0   # no records in the rule's population
    coverage: Optional[float] = None
    low_confidence: bool = False
    # C9: share of driving-object records with no failing rule at any grain
    clean_record_pct: Optional[float] = None
    clean_records: Optional[dict] = None
    # the pre-calibration formula's result, kept for one release to show the change
    legacy: Optional[dict] = None


def effective_weights(tenant_weights: dict | None) -> dict:
    """Tenant DQS weights (only the six dimension keys), normalised to sum 1."""
    w = {**DEFAULT_WEIGHTS}
    for dim, val in (tenant_weights or {}).items():
        if dim in DEFAULT_WEIGHTS and isinstance(val, (int, float)) and val >= 0:
            w[dim] = float(val)
    total = sum(w.values())
    return {d: v / total for d, v in w.items()} if total > 0 else dict(DEFAULT_WEIGHTS)


def _numbers(defaults: dict, raw: object, low: float = 0.0, *, strict: bool = False) -> dict:
    """``defaults`` with the numeric overrides of ``raw`` for known keys that are >= ``low``
    (> ``low`` when ``strict``); anything else keeps the default."""
    over = raw if isinstance(raw, dict) else {}
    return {**defaults, **{k: float(v) for k, v in over.items()
                           if k in defaults and isinstance(v, (int, float)) and not isinstance(v, bool)
                           and (v > low if strict else v >= low)}}


def thresholds_of(raw: object) -> dict:
    """The target / warning / critical bands from a stored thresholds dict (legacy keys mapped)."""
    over = raw if isinstance(raw, dict) else {}
    return _numbers(DEFAULT_THRESHOLDS, {_LEGACY_THRESHOLD_KEYS.get(k, k): v for k, v in over.items()})


def scoring_config(raw: dict | None) -> dict:
    """The tenant's scoring config (stored in ``tenants.dqs_weights``) with defaults filled:
    normalised dimension weights, module weights (default 1), the band thresholds, and the
    severity weights, multipliers and critical-cap tolerance."""
    raw = raw or {}
    mw = raw.get("module_weights") or {}
    return {
        "dimension_weights": {d: round(w, 4) for d, w in effective_weights(raw).items()},
        "module_weights": {m: float(w) for m, w in mw.items() if isinstance(w, (int, float)) and w >= 0},
        "thresholds": thresholds_of(raw.get("thresholds")),
        # a weight of 0 would leave a measured dimension with no denominator (a phantom 100)
        "severity_weights": _numbers(DEFAULT_SEVERITY_WEIGHTS, raw.get("severity_weights"), strict=True),
        # a multiplier below 1 would shrink a failing share and inflate the score
        "severity_multipliers": _numbers(DEFAULT_SEVERITY_MULTIPLIERS, raw.get("severity_multipliers"), 1.0),
        "critical_tolerance": _numbers(DEFAULT_CRITICAL_TOLERANCE, raw.get("critical_tolerance")),
        # opt-in: weight each dimension by its coverage confidence (default off: the weights stand)
        "coverage_weighted": raw.get("coverage_weighted") is True,
    }


def coverage_confidence(rules: int) -> float:
    """0 to 1: how fully ``rules`` rules back a dimension (1 from FULL_COVERAGE_RULES rules)."""
    return round(min(1.0, max(0, rules) / FULL_COVERAGE_RULES), 4)


def coverage_weights(weights: dict, dimension_coverage: dict) -> dict:
    """``weights`` scaled by each dimension's coverage confidence (the opt-in coverage-weighted mode)."""
    return {d: w * coverage_confidence(int(dimension_coverage.get(d) or 0)) for d, w in weights.items()}


def dimension_confidence(findings: list[CheckResult]) -> dict:
    """{dimension: {rules, fields, confidence, low}} over the executed findings. ``low`` is set only on a
    measured dimension: one with no rule is not measured, which the score already says."""
    out = {}
    for dim in DEFAULT_WEIGHTS:
        rows = [f for f in findings if scoring_dimension(f.dimension) == dim]
        fields = len({f.field for f in rows if f.field})
        out[dim] = {"rules": len(rows), "fields": fields, "confidence": coverage_confidence(len(rows)),
                    "low": bool(rows) and (len(rows) < LOW_COVERAGE_RULES or fields < LOW_COVERAGE_FIELDS)}
    return out


def tier(score: float | None, thresholds: dict | None = None) -> str | None:
    t = thresholds_of(thresholds)
    if score is None:
        return None
    return "pass" if score >= t["target"] else "warn" if score >= t["warning"] else "fail"


THRESHOLD_DIMENSIONS = (*DEFAULT_WEIGHTS, "overall")  # "overall" is the composite DQS


def band(score: float | None, thresholds: dict | None = None) -> str | None:
    """A score's band against target / warning / critical: pass at or above target, warn at or
    above warning, fail at or above critical, critical below it."""
    if score is None:
        return None
    t = thresholds_of(thresholds)
    if score >= t["target"]:
        return "pass"
    return "warn" if score >= t["warning"] else "fail" if score >= t["critical"] else "critical"


def resolve_thresholds(rows: list[dict], module: str, fallback: dict | None = None) -> dict:
    """dimension -> bands for one module: its own row, else the tenant default (module '*'),
    else ``fallback`` (the tenant's composite thresholds). ``rows`` are quality_thresholds rows."""
    base = thresholds_of(fallback)
    picked = {d: dict(base) for d in THRESHOLD_DIMENSIONS}
    for scope in ("*", module):
        for r in rows:
            if r["module"] == scope and r["dimension"] in picked:
                picked[r["dimension"]] = {k: float(r[k]) for k in ("target", "warning", "critical")}
    return picked


def quality_band(score: float | None, thresholds: dict | None = None) -> str | None:
    """target | warning | critical for a score against one dimension's bands; None when there is no score."""
    if score is None:
        return None
    t = thresholds_of(thresholds)
    return "target" if score >= t["target"] else "warning" if score >= t["warning"] else "critical"


def with_bands(mod_summary: dict, bands: dict) -> dict:
    """A module's dqs_summary with ``band`` (composite vs overall), ``dimension_bands`` and a band on each
    ``by_country`` row (vs overall). ``bands`` is resolve_thresholds() output. The input is not changed."""
    out = dict(mod_summary or {})
    overall = bands.get("overall")
    out["band"] = quality_band(out.get("composite_score"), overall)
    out["dimension_bands"] = {d: quality_band(v, bands.get(d, overall))
                              for d, v in (out.get("dimension_scores") or {}).items() if v is not None}
    if out.get("by_country"):
        out["by_country"] = [{**r, "band": quality_band(r.get("score"), overall)} for r in out["by_country"]]
    return out


def impact(affected: int | float | None, severity: str | None) -> int:
    """Rule impact = failing records x severity weight (unknown severity weighs 1)."""
    return int(affected or 0) * SEV_WEIGHT.get(severity or "", 1)


def critical_over_tolerance(summary: dict) -> int:
    """Failing critical rules that trigger the cap; summaries stored before tolerance
    gating count every failing critical."""
    breaches = summary.get("critical_breaches")
    return len(breaches) if breaches is not None else int(summary.get("critical_count") or 0)


def readiness_status(score: float | None, criticals_over_tolerance: int, thresholds: dict | None = None) -> str:
    """go = score >= target and no critical over tolerance; conditional = score >= warning; else no-go.
    No score (no rule executed) is conditional: not measured is neither a pass nor a fail."""
    if score is None:
        return "conditional"
    t = thresholds_of(thresholds)
    if score >= t["target"] and not criticals_over_tolerance:
        return "go"
    return "conditional" if score >= t["warning"] else "no-go"


def _cap(composite: float, breaches: list[str]) -> tuple[float, bool, str | None]:
    if len(breaches) >= 2 and composite > 70:
        return 70.0, True, f"{len(breaches)} critical failures over tolerance ({'; '.join(breaches)}) — score capped at 70"
    if len(breaches) == 1 and composite > 85:
        return 85.0, True, f"{breaches[0]} — score capped at 85"
    return composite, False, None


def _raw_composite(dimension_scores: dict, dimension_coverage: dict, weights: dict) -> float | None:
    """The weighted dimension average *before* the critical cap — the "data health" score
    (what the composite would be if no critical rule breached). None when not measured."""
    measured = {d: w for d, w in weights.items() if dimension_coverage.get(d)}
    total_w = sum(measured.values())
    if not total_w:
        return None
    return sum(dimension_scores[d] * w for d, w in measured.items()) / total_w


def _composite(dimension_scores: dict, dimension_coverage: dict, breaches: list[str],
               weights: dict) -> tuple[float | None, bool, str | None, dict]:
    """(composite, capped, cap_reason, measured weights) — weighted over measured
    dimensions, then the critical caps (one cap-triggering rule per ``breaches`` entry).
    No measured (weighted) dimension: composite None — not measured, never a pass."""
    measured = {d: w for d, w in weights.items() if dimension_coverage.get(d)}
    total_w = sum(measured.values())
    if not total_w:
        return None, False, None, {}
    composite = _raw_composite(dimension_scores, dimension_coverage, weights)
    composite, capped, cap_reason = _cap(composite, breaches)
    return composite, capped, cap_reason, {d: round(w / total_w, 4) for d, w in measured.items()}


def rescore(summary: dict, raw_config: dict | None) -> dict:
    """A stored module DQSResult dict re-weighted under another scoring config."""
    breaches = summary.get("critical_breaches")
    if breaches is None:  # stored before tolerance-gated caps: every failing critical caps
        breaches = ["critical failure"] * int(summary.get("critical_count") or 0)
    cov = summary.get("dimension_coverage") or {}
    weighted_by_coverage = scoring_config(raw_config)["coverage_weighted"]
    weights = effective_weights(raw_config)
    if weighted_by_coverage:
        weights = coverage_weights(weights, cov)
    composite, capped, cap_reason, w = _composite(
        summary.get("dimension_scores") or {}, cov, breaches, weights)
    raw = _raw_composite(summary.get("dimension_scores") or {}, cov, weights)
    return {**summary, "raw_score": _round(raw), "composite_score": _round(composite),
            "capped": capped, "cap_reason": cap_reason, "coverage_weighted": weighted_by_coverage,
            "weights": w, "tier": tier(composite, scoring_config(raw_config)["thresholds"])}


def _round(score: float | None) -> float | None:
    return None if score is None else round(score, 2)


def _severity(f: CheckResult) -> str:
    return f.severity if f.severity in DEFAULT_SEVERITY_WEIGHTS else "low"  # "warning" etc. count as low


def scaled_rate(f: CheckResult, multipliers: dict) -> float:
    """C2: r' = max(0, 100 - k_sev * (100 - r)); DDIC conformance takes k = 1 (flat, like its weight)."""
    k = 1.0 if f.check_id.startswith("DDIC-") else multipliers[_severity(f)]
    return max(0.0, 100.0 - k * (100.0 - f.pass_rate))


def rule_weight(f: CheckResult, weights: dict) -> float:
    """C1: severity weight; DDIC conformance (one result per table and kind) weighs 1."""
    return 1.0 if f.check_id.startswith("DDIC-") else weights[_severity(f)]


def breach(f: CheckResult, tolerance: dict) -> str | None:
    """C3: why a failing critical rule triggers the cap, or None when within tolerance."""
    if f.passed or _severity(f) != "critical":
        return None
    pct = f.affected_count / f.total_count * 100 if f.total_count else 100.0
    if pct < tolerance["pct"] and f.affected_count < tolerance["rows"]:
        return None
    return f"{f.check_id}: {pct:.1f}% of {f.grain or 'checked'} rows"


def _legacy(findings: list[CheckResult], weights: dict, thresholds: dict, critical: int) -> dict:
    """The pre-calibration score: record-weighted pass rates, a cap on any failing critical."""
    dims: dict[str, float] = {}
    coverage: dict[str, int] = {}
    for dim in DEFAULT_WEIGHTS:
        rows = [f for f in findings if scoring_dimension(f.dimension) == dim]
        coverage[dim] = len(rows)
        n = sum(f.total_count for f in rows)
        dims[dim] = (sum(f.pass_rate * f.total_count for f in rows) / n if n
                     else sum(f.pass_rate for f in rows) / len(rows) if rows else None)
    composite, capped, cap_reason, _ = _composite(dims, coverage, ["critical failure"] * critical, weights)
    # "Nothing measured" stays None, as it is for raw_score/composite_score above. It used to be
    # coerced to 100.0 here, which is how a module whose rules all skipped read 100/100 with
    # coverage 0.0 in the UI: nothing checked is not a pass.
    return {"composite_score": None if composite is None else round(composite, 2),
            "dimension_scores": {k: (None if v is None else round(v, 2)) for k, v in dims.items()},
            "capped": capped, "cap_reason": cap_reason, "tier": tier(composite, thresholds)}


def _dimension_score(rows: list[CheckResult], cfg: dict, rule_scores: dict) -> float:
    """C1 + C2: severity-weighted mean of the severity-scaled rule scores; records each scaled score
    that differs from the pass rate in ``rule_scores``."""
    num = den = 0.0
    for f in rows:
        w, r = rule_weight(f, cfg["severity_weights"]), scaled_rate(f, cfg["severity_multipliers"])
        num, den = num + w * r, den + w
        if r != f.pass_rate:
            rule_scores[f.check_id] = round(r, 2)
    return num / den if den else 100.0


def score_module(findings: list[CheckResult], tenant_config: dict, *, module: str = "",
                 skipped: int = 0, not_applicable: int = 0) -> DQSResult:
    """Calculate DQS score for a single module from its check results.

    ``skipped`` = rules that could not be evaluated (missing table / field / value list)
    and ``not_applicable`` = rules with no records in their population, from the runner."""
    cfg = scoring_config(tenant_config)
    weights = effective_weights(tenant_config)
    module = findings[0].module if findings else module
    errored = [f for f in findings if f.error]
    findings = [f for f in findings if not f.error]
    attempted = len(findings) + skipped + len(errored)
    coverage = round(len(findings) / attempted, 4) if attempted else None

    # Count failing rules per severity (unknown severities count as low)
    severity_counts = {"critical": 0, "high": 0, "medium": 0, "low": 0}
    for f in findings:
        if not f.passed:
            severity_counts[_severity(f)] += 1
    breaches = [b for f in findings if (b := breach(f, cfg["critical_tolerance"]))]

    # C1 + C2: severity-weighted mean of severity-scaled rule scores per dimension
    dimension_scores: dict[str, float | None] = {}
    dimension_coverage: dict[str, int] = {}
    rule_scores: dict[str, float] = {}
    for dim in DEFAULT_WEIGHTS:
        dim_list = [f for f in findings if scoring_dimension(f.dimension) == dim]
        dimension_coverage[dim] = len(dim_list)
        if not dim_list:
            # No checks measured this dimension. This used to be 100.0 "with coverage 0", relying
            # on every consumer to check the coverage before using it. The object API does; the
            # PDF report does not - `dimension_scores()` falls back to max(1, total_checks or 1)
            # as the weight, so an object with no checks at all contributed a 100 to the report's
            # average. None says "not measured" in the data itself, which cannot be misread.
            dimension_scores[dim] = None
            continue
        dimension_scores[dim] = _dimension_score(dim_list, cfg, rule_scores)
    # report-only: the aliased dimensions on their own (they already count inside timeliness)
    sub_scores = {sub: _round(_dimension_score(rows, cfg, rule_scores)) if rows else None
                  for sub in SUB_DIMENSIONS
                  for rows in [[f for f in findings if (f.dimension or "").strip().lower() == sub]]}

    scored = coverage_weights(weights, dimension_coverage) if cfg["coverage_weighted"] else weights
    composite, capped, cap_reason, measured_weights = _composite(
        dimension_scores, dimension_coverage, breaches, scored)
    raw = _raw_composite(dimension_scores, dimension_coverage, scored)

    return DQSResult(
        module=module,
        composite_score=_round(composite),
        raw_score=_round(raw),
        dimension_scores={k: (None if v is None else round(v, 2)) for k, v in dimension_scores.items()},
        dimension_coverage=dimension_coverage,
        dimension_confidence=dimension_confidence(findings),
        sub_scores=sub_scores,
        coverage_weighted=cfg["coverage_weighted"],
        critical_count=severity_counts["critical"],
        high_count=severity_counts["high"],
        medium_count=severity_counts["medium"],
        low_count=severity_counts["low"],
        total_checks=len(findings),
        passing_checks=sum(1 for f in findings if f.passed),
        capped=capped,
        cap_reason=cap_reason,
        errored_checks=len(errored),
        weights=measured_weights,
        tier=tier(composite, cfg["thresholds"]),
        critical_breaches=breaches,
        rule_scores=rule_scores,
        skipped_checks=skipped,
        not_applicable_checks=not_applicable,
        coverage=coverage,
        low_confidence=coverage is not None and coverage < LOW_CONFIDENCE_COVERAGE,
        legacy=_legacy(findings, weights, cfg["thresholds"], severity_counts["critical"]),
    )


def score_all_modules(all_results: list[CheckResult], tenant_weights: dict | None = None,
                      skips: dict[str, dict[str, int]] | None = None) -> dict[str, DQSResult]:
    """Group results by module and score each one with the tenant's DQS weights.
    ``skips`` = {module: {"not_evaluable": n, "not_applicable": n, ...}} from the runner."""
    by_module: dict[str, list[CheckResult]] = {m: [] for m in (skips or {})}
    for r in all_results:
        by_module.setdefault(r.module, []).append(r)

    def _count(module: str, *keys: str) -> int:
        mod = (skips or {}).get(module) or {}
        return sum(int(mod.get(k, 0)) for k in keys)

    return {module: score_module(findings, tenant_weights or {}, module=module,
                                 # field_suppressed (blank because the system's field status hides
                                 # it) and field_unmaintained (blank in ~every row with no config
                                 # reason) are both "nothing to judge": not a coverage miss and not
                                 # a defect — the two are reported separately but score alike.
                                 skipped=_count(module, "not_evaluable"),
                                 not_applicable=_count(module, "not_applicable", "field_unmaintained",
                                                       "field_suppressed", "other_object_not_extracted"))
            for module, findings in by_module.items()}


class CleanRecords:
    """C9: driving-object records (e.g. MARA keys) with zero failing rules at any grain.

    Each rule's full failing keys (``"MATNR=1|WERKS=1000"``) are projected onto the
    driving object's key fields as they stream in, so only the union is held."""

    def __init__(self, anchor: str | None, key_fields: Iterable[str], records: int):
        self.anchor = anchor
        self.fields = tuple(k for k in key_fields if k not in ("MANDT", "CLIENT"))
        self.records = records
        self.failing: set[tuple[str, ...]] | None = set()
        self.unattributed: list[str] = []
        self.reason: str | None = None if anchor and self.fields and records else "driving object not in the extract"

    def add(self, check_id: str, keys: pd.Series) -> None:
        """Fold one rule's failing record keys (a string Series from checks.base.record_keys)."""
        if self.failing is None or self.reason or not len(keys):
            return
        # In slices, so the transient copies (string cast, one extract per key field) stay bounded
        # by CLEAN_KEY_CHUNK rows, and the ceiling is checked before the set grows past it.
        for start in range(0, len(keys), CLEAN_KEY_CHUNK):
            chunk = keys.iloc[start:start + CLEAN_KEY_CHUNK].astype("string")
            parts = pd.DataFrame({k: chunk.str.extract(rf"(?:^|\|){re.escape(k)}=([^|]*)", expand=False)
                                  for k in self.fields})
            if parts.isna().to_numpy().any():
                self.unattributed.append(check_id)  # failing records keyed without the driving object's key
                return
            new = set(parts.itertuples(index=False, name=None)) - self.failing  # at most CLEAN_KEY_CHUNK tuples
            if len(self.failing) + len(new) > CLEAN_KEY_CEILING:
                self.failing, self.reason = None, f"more than {CLEAN_KEY_CEILING:,} failing {self.anchor} records"
                return
            self.failing.update(new)

    def result(self, countries: dict[tuple, set[str]] | None = None) -> dict:
        """``countries``: checks.record_context.record_countries of the driving object, for by_country."""
        failing = len(self.failing) if self.failing is not None else None
        pct = (round(max(0, self.records - failing) / self.records * 100, 2)
               if not self.reason and failing is not None else None)
        return {"clean_record_pct": pct, "by_country": self.by_country(countries) if failing is not None
                and not self.reason else None,
                "clean_records": {"driving_object": self.anchor, "records": self.records,
                                  "failing_records": failing if not self.reason else None,
                                  "unattributed_rules": sorted(set(self.unattributed)), "reason": self.reason}}

    def by_country(self, countries: dict[tuple, set[str]] | None) -> list[dict] | None:
        """Clean records per country: [{country, records, failing_records, score}], score the
        country's clean-record %. Records the run gives no country are "unknown", never guessed;
        a record in several countries (a material's plants) counts in each."""
        if countries is None:
            return None
        records: dict[str, int] = {}
        for cs in countries.values():
            for c in cs:
                records[c] = records.get(c, 0) + 1
        bad: dict[str, int] = {}
        for t in self.failing or ():
            for c in countries.get(t) or ("unknown",):
                bad[c] = bad.get(c, 0) + 1
        records["unknown"] = max(self.records - len(countries), bad.get("unknown", 0))
        return [{"country": c, "records": n, "failing_records": bad.get(c, 0),
                 "score": round(max(0, n - bad.get(c, 0)) / n * 100, 2)}
                for c, n in sorted(records.items(), key=lambda x: (x[0] == "unknown", -x[1])) if n]
