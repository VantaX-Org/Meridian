"""Deterministic readiness grid for /insights/readiness and the migration cockpit (spec 2).

Rows are modules; columns are migration_waves rows. Engine verdicts (engine.py) are
go / conditional / no-go; grid verdicts are go / at_risk / no_go:
  no-go (or no result)  -> no_go
  conditional           -> at_risk
  go                    -> at_risk when score < min_readiness or DQS < min_dqs, else go
"""
from dataclasses import dataclass
from datetime import date

_ENGINE = {"go": "go", "conditional": "at_risk", "no-go": "no_go"}
_RANK = {"go": 0, "at_risk": 1, "no_go": 2}
# gap types that never block a record on their own (engine.py rates them informational/low)
_INFORMATIONAL = frozenset({"unmapped_field", "target_config_unverified", "case_change"})


@dataclass
class ReadinessCell:
    module: str
    wave: str
    verdict: str
    blocker_count: int
    dqs: float | None
    score: float | None
    records_blocked: int
    threshold: float | None = None  # the wave's one threshold the DQS was held to (wave_gate.wave_threshold)


def cell_verdict(engine_verdict: str | None, score: float | None, dqs: float | None,
                 min_readiness: float, min_dqs: float | None) -> str:
    v = _ENGINE.get(engine_verdict or "", "no_go")
    if v != "go":
        return v
    if score is not None and score < min_readiness:
        return "at_risk"
    if dqs is not None and min_dqs is not None and dqs < min_dqs:
        return "at_risk"
    return "go"


def wave_verdict(cells: list[ReadinessCell]) -> str:
    if not cells:
        return "no_go"
    return max((c.verdict for c in cells), key=_RANK.__getitem__)


def blocking_gaps(gap_counts: dict[str, int]) -> int:
    """Legacy estimate from per-type counts, for runs analysed before ``blocking_gaps`` was stored."""
    return sum(n for t, n in gap_counts.items() if t not in _INFORMATIONAL)


def module_blocking_gaps(mr: dict) -> int:
    """A module's blocking gaps: its findings of a blocking severity (critical / high), as run_migration
    stores them and the cockpit's Blockers tab lists them; the per-type estimate for older runs."""
    if mr.get("blocking_gaps") is not None:
        return int(mr["blocking_gaps"])
    return blocking_gaps(mr.get("gaps") or {})


def build_wave_cells(wave: str, modules: list[str], gap_summary: dict[str, dict], dqs_by_module: dict[str, float | None],
                     min_readiness: float, min_dqs: float | None) -> list[ReadinessCell]:
    cells: list[ReadinessCell] = []
    for module in modules:
        mr = gap_summary.get(module)
        dqs = dqs_by_module.get(module)
        if mr is None:
            cells.append(ReadinessCell(module, wave, "no_go", 0, dqs, None, 0, min_dqs))
            continue
        score = mr.get("score")
        cells.append(ReadinessCell(
            module, wave, cell_verdict(mr.get("verdict"), score, dqs, min_readiness, min_dqs),
            module_blocking_gaps(mr), dqs, score, int(mr.get("blocked_records") or 0), min_dqs))
    return cells


# ── Wave 4 readiness forecast (docs/phase2/W4-programme-spec.md section 6), pure ─────────────────────────────

CLASSES = ("rule", "decision", "load")


def readiness_score(records: int, not_ready: int) -> float:
    """Ready records over records, two decimals. As engine.verdict_for: a score that rounds to 100 with any record
    not ready is shown as 99.99. No records: 100 (nothing is waiting)."""
    if records <= 0:
        return 100.0
    not_ready = min(max(not_ready, 0), records)
    score = round((records - not_ready) / records * 100, 2)
    return 99.99 if not_ready and score >= 100 else score


@dataclass
class ReadinessCount:
    """``ready`` counts each record once; the three ``open_*`` counts are per class (a record in two classes is in
    both, and counted once in ``records - ready``)."""
    ref: str
    records: int
    ready: int
    open_rule: int = 0
    open_decision: int = 0
    open_load: int = 0

    @property
    def score(self) -> float:
        return readiness_score(self.records, self.records - self.ready)


def combine(counts: list[ReadinessCount], ref: str) -> ReadinessCount:
    """Pooled counts (a process, or the whole wave): sums, so the weak object weighs by its records."""
    return ReadinessCount(ref, sum(c.records for c in counts), sum(c.ready for c in counts),
                          sum(c.open_rule for c in counts), sum(c.open_decision for c in counts),
                          sum(c.open_load for c in counts))


def allowed_not_ready(records: int, min_readiness: float) -> int:
    """Records the wave's threshold lets stay not ready."""
    return max(0, int(records * (1 - min_readiness / 100) + 1e-9))


def forecast_status(exit_p50: date | None, exit_late: date | None, deadline: date | None, remaining: dict,
                    net: dict, weeks: int) -> str:
    """The status table of section 6.4. ``remaining`` and ``net`` are per class; ``weeks`` is the number of weeks
    in the window that closed anything."""
    open_classes = [c for c, n in remaining.items() if n > 0]
    if not open_classes:
        return "ready"
    if weeks == 0:
        return "no_history"
    if exit_p50 is None or any((net.get(c) or 0) <= 0 for c in open_classes):
        return "not_converging"
    if deadline is None:
        return "no_deadline"
    if exit_p50 > deadline:
        return "will_miss"
    if exit_late is None or exit_late > deadline:
        return "at_risk"
    return "on_track"
