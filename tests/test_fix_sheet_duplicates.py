"""Rules that test the same field the same way show once on the fix sheet (api/routes/work.py _merge_duplicates),
and the merged row's signed Also fixes cell carries the other checks back on import."""
import pytest

from api.routes import work
from api.services import fix_sheet as fs

KEY = b"k" * 32
LOGIC = {"MM014": {"type": "domain", "field": "MEINS", "values": ["EA"], "description": "a"},
         "MDG7": {"type": "domain", "field": "MEINS", "values": ["EA"], "description": "b"},
         "MM099": {"type": "regex", "field": "MEINS", "pattern": "^E"}}


@pytest.fixture(autouse=True)
def _rules(monkeypatch):
    monkeypatch.setattr(work, "_rule_yaml", lambda c: dict(LOGIC.get(c, {})))
    monkeypatch.setattr(work, "_rule_text", lambda c: f"rule {c}")
    work._logic_sig.cache_clear()
    yield
    work._logic_sig.cache_clear()


def _row(check: str, module: str = "material_master", field: str = "MARA.MEINS", severity: str = "high") -> dict:
    return {"module": module, "record_key": "MATNR=1", "check_id": check, "field": field, "severity": severity}


def test_same_logic_merges_under_most_severe():
    out = work._merge_duplicates([_row("MM014", severity="medium"), _row("MDG7", "mdg_master_data", severity="critical")], KEY)
    assert len(out) == 1 and out[0]["check_id"] == "MDG7"
    assert out[0]["also_flagged_by"] == "rule MM014"
    sig = fs.row_check(KEY, None, "mdg_master_data", "MATNR=1", "MDG7")
    assert fs.read_also_fixes(KEY, sig, out[0]["also_fixes"]) == [("material_master", "MM014")]


def test_different_field_logic_or_unknown_rule_stays_apart():
    assert len(work._merge_duplicates([_row("MM014"), _row("MDG7", field="MARA.MATKL")], KEY)) == 2
    assert len(work._merge_duplicates([_row("MM014"), _row("MM099")], KEY)) == 2
    assert len(work._merge_duplicates([_row("ZZ1"), _row("ZZ2")], KEY)) == 2


def test_also_fixes_cell_rejects_tampering():
    sig = fs.row_check(KEY, None, "material_master", "MATNR=1", "MM014")
    cell = fs.also_fixes(KEY, sig, [("mdg_master_data", "MDG7")])
    assert fs.read_also_fixes(KEY, sig, "") == []
    assert fs.read_also_fixes(KEY, sig, cell.replace("MDG7", "MDG8")) is None
    assert fs.read_also_fixes(KEY, "other", cell) is None
