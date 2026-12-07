"""The clean cycle, step by step, on tiny synthetic data: the fix sheet offers a per-row New value drop-down led by
the suggestion, an import with a bad decision word skips that row with a clear reason and still applies the good
ones, autofix changes only the records it targets, and the score delta explains the new DQS by the fixed rule."""
from __future__ import annotations

import io

import openpyxl
import pandas as pd

from api.routes import work
from api.services import fix_simulation as fs
from api.services.branded_xlsx import build_workbook
from api.services.migration import instance_move as im
from api.services.score_delta import SUM_TOLERANCE, decompose
from api.services.scoring import score_module
from checks.frames import TableFrames
from checks.runner import module_rules, run_rule
from tests.test_claims_fix_sheet_roundtrip import ROWS, _export, _fill, _run, applied  # noqa: F401 (fixture)


# ── export: drop-downs and suggested values ──────────────────────────────────


def test_export_offers_suggestion_first_then_allowed_codes_as_a_strict_dropdown():
    row = {**ROWS[1], "valid_values": {"100": "Pumps", "200": "Valves"}, "suggested_value": "200"}
    cols, rows = work._readable([row])
    ws = openpyxl.load_workbook(io.BytesIO(build_workbook(
        tenant_name="T", run_label=None, run_id="r", title="Fix", sheets=[work._fix_sheet_spec("Fix", cols, rows)])))["Fix"]
    hdr = next(r for r in ws.iter_rows(min_row=1, max_row=12) if "New value" in [c.value for c in r])
    idx = {c.value: c for c in hdr}
    data_row = hdr[0].row + 1
    assert "200" in str(ws.cell(data_row, idx["Suggested value"].column).value)
    new_cell = f"{idx['New value'].column_letter}{data_row}"
    dv = next(d for d in ws.data_validations.dataValidation if new_cell in d.sqref)
    assert dv.formula1 == '"200,100"'  # the suggestion first, then the rest of the list, no duplicate
    assert dv.errorStyle == "stop"


# ── import: a bad row is skipped with a reason, good rows still land ─────────


def test_bad_decision_word_is_skipped_with_a_reason_and_good_rows_apply(applied):
    out = _run(_fill(_export(), {"MARA_001": {"New value": "FERT"}, "MARA_002": {"Decision": "maybe later"}}))
    assert [(i.check_id, i.value) for i in applied] == [("MARA_001", "FERT")]
    assert any("'maybe later' is not fix, not an issue or accept risk" in s for s in out["skipped"])
    assert out["counts"]["applied"] == 1


# ── autofix: only the targeted records change ────────────────────────────────


def test_record_fix_changes_only_its_record_and_never_a_stale_cell():
    f = TableFrames({"MARA": pd.DataFrame({"MARA.MATNR": ["M1", "M2", "M3"], "MARA.GEWEI": ["KGM", "KGM", "LB"]})})
    patched, stats = fs.apply_fixes(f, record_fixes=[
        {"field": "MARA.GEWEI", "record_key": "MATNR=M1", "new_value": "KG", "expected": "KGM"},
        {"field": "MARA.GEWEI", "record_key": "MATNR=M3", "new_value": "KG", "expected": "KGM"}])  # M3 moved on
    assert list(patched.frames["MARA"]["MARA.GEWEI"]) == ["KG", "KGM", "LB"]
    assert list(f.frames["MARA"]["MARA.GEWEI"]) == ["KGM", "KGM", "LB"]
    assert stats["cells_changed"] == 1 and stats["stale_records"] == [{"field": "MARA.GEWEI", "record_key": "MATNR=M3"}]


# ── new DQS: the delta is explained by the rule autofix fixed ────────────────


def _score(results):
    rows = [{"check_id": r.check_id, "severity": r.severity, "dimension": r.dimension,
             "affected_count": r.affected_count, "total_count": r.total_count, "pass_rate": r.pass_rate}
            for r in results]
    return rows, score_module(results, {}, module="material_master").model_dump()


def test_autofix_then_rescore_and_the_delta_names_the_fixed_rule():
    rule = {r["id"]: r for r in module_rules("material_master")}["MM016"]
    frames = TableFrames({"MARA": pd.DataFrame({"MARA.MATNR": ["M1", "M2", "M3", "M4"],
                                                "MARA.GEWEI": ["KG", "KGM", "KGM", "QQ"]})})
    out = im.cleanse(frames, {"MM016": rule}, lambda fr: [run_rule(rule, fr)[1]])
    assert sorted(c["record_key"] for c in out["log"]) == ["MATNR=M2", "MATNR=M3"]  # M1 clean, M4 unfixable
    assert list(out["frames"].frames["MARA"]["MARA.GEWEI"]) == ["KG", "KG", "KG", "QQ"]

    (ra, sa), (rb, sb) = _score(out["before_results"]), _score(out["after_results"])
    d = decompose(ra, rb, sa, sb)
    assert d["delta"] > 0 and abs(d["sum"] - d["delta"]) <= SUM_TOLERANCE
    mover = max(d["contributions"], key=lambda c: c["points"])
    assert mover["check_id"] == "MM016" and mover["kind"] == "failing_records"
