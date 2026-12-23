"""Process evidence extraction plan (docs/phase2/W3-process-spec.md section 5.1, 5.2). No SAP, no database."""
from datetime import date

import pytest
import yaml

from sap import extraction_plan as ep
from sap.ddic import get_dictionary

TODAY = date(2026, 12, 23)
ECC, S4 = get_dictionary("ecc6"), get_dictionary("s4hana")


def _plan(licensed=None, system_type="ecc", scope=None):
    d = S4 if system_type == "s4hana_onprem" else ECC
    return ep.plan_modules(ep.evidence_module_names(licensed, system_type), d, scope, system_type=system_type, today=TODAY)


def test_every_field_is_in_the_dictionary():
    from pathlib import Path

    win = yaml.safe_load((Path(ep.__file__).parent / "dictionaries" / "evidence_windows.yaml").read_text())
    joins = yaml.safe_load((Path(ep.__file__).parent / "dictionaries" / "evidence_joins.yaml").read_text())
    for t, cols in ep.EVIDENCE_DATA.items():
        assert ECC.table(t) is not None, t
        assert [f for f in cols if ECC.field(t, f) is None] == [], t
    for t, w in win.items():
        assert t in ep.EVIDENCE_DATA, t
        for f in (w.get("field"), w.get("in_field"), w.get("group_field")):
            if f:
                assert ECC.field(t, f) is not None, (t, f)
    for e in joins["flow"]:
        for tbl, fields in ((e["from"], e["join"].keys()), (e["to"], e["join"].values()),
                            (e["to"], (e.get("to_filter") or {}).keys())):
            assert [f for f in fields if ECC.field(tbl, f) is None] == [], e
    assert ep.evidence_gaps(ep.evidence_module_names(None), ECC, "ecc") == {}
    # the S/4HANA plan reads status fields from VBAK and VBAP and neither VBUK nor VBUP
    s4 = _plan(system_type="s4hana_onprem")
    assert "VBUK" not in s4 and "VBUP" not in s4
    assert {"GBSTK", "LFSTK", "FKSTK", "ABSTK"} <= s4["VBAK"].fields and {"GBSTA", "LFSTA"} <= s4["VBAP"].fields
    ecc = _plan()
    assert "VBUK" in ecc and "VBUP" in ecc and "GBSTK" not in ecc["VBAK"].fields


def test_no_unbounded_read():
    for st in ("ecc", "s4hana_onprem"):
        plans = _plan(system_type=st)
        assert "VBFA" not in plans and "ACDOCA" not in plans
        for t, p in plans.items():
            assert p.slices or p.via or p.paged or t == "USR02", f"{st}: {t} would be read without a bound"
        assert plans["CDPOS"].via == "CDHDR" and plans["CDPOS"].group_field == "OBJECTCLAS"
        assert plans["CDPOS"].where is None            # no FNAME filter
        assert plans["BSIK"].paged and plans["MBEW"].paged and not plans["BSIK"].slices
    assert ep.EVIDENCE_NEVER_READ.isdisjoint(ep.EVIDENCE_DATA)


def test_windows_follow_the_settings():
    p = _plan()
    assert p["CDHDR"].slices[0].startswith("UDATE >= '20251223' AND UDATE < '20260101'")   # 12 months
    assert len(p["CDHDR"].slices) == 13
    assert p["EKKO"].slices[0].startswith("AEDAT >= '20241223' AND AEDAT < '20250101'")   # 24 months
    assert "AUTYP = '10'" in p["AUFK"].slices[0]
    assert p["EKPO"].via == "EKKO" and p["EKBE"].via == "EKPO" and p["VBUP"].via == "VBAP"


def test_licence_gates_families():
    held = [m for m in ("mm_purchasing", "sd_sales_orders", "material_master", "accounts_receivable") ]
    plans = _plan(held)
    assert "BSIK" not in plans and {"BSID", "EKKO", "VBAK", "MARD"} <= set(plans)
    gaps = ep.evidence_gaps(ep.evidence_module_names(held), ECC, "ecc")
    assert gaps["BSIK"]["status"] == "not_licensed" and "AUFK" in gaps
    # classes follow the same rule: a vendor class needs accounts_payable
    mods = ep.evidence_module_names(held)
    assert "process_evidence_class_DEBI" in mods and "process_evidence_class_KRED" not in mods
    assert "'KRED'" not in plans["CDHDR"].slices[0] and "'DEBI'" in plans["CDHDR"].slices[0]
    # no class held: change documents are not planned at all
    none = _plan(["accounts_payable"], system_type="ecc")
    assert "BSIK" in none and "KRED" in none["CDHDR"].slices[0]
    nothing = ep.plan_modules(["process_evidence", "process_evidence_changedocs"], ECC, system_type="ecc", today=TODAY)
    assert "CDHDR" not in nothing and "CDPOS" not in nothing


def test_cdpos_row_cap_is_on_the_plan_and_marks_partial(monkeypatch):
    from api.config import settings

    monkeypatch.setattr(settings, "evidence_max_cdpos_rows", 1234)
    assert _plan()["CDPOS"].max_rows == 1234
    # the store applies it: see tests/test_evidence_store.py::test_cdpos_cap_stops_and_reports_partial


def test_classes_are_the_mapped_three_plus_process_event_classes():
    c = ep.evidence_classes()
    assert {"MATERIAL", "DEBI", "KRED", "EINKBELEG", "VERKBELEG", "ORDER"} <= set(c)
    assert set(c) <= set(ep.EVIDENCE_CLASS_HOME), "every class needs a licence home"


def test_cdpos_scope_mapped_restricts_the_value_read(monkeypatch):
    monkeypatch.setenv("MERIDIAN_EVIDENCE_CDPOS_SCOPE", "mapped")
    assert _plan()["CDPOS"].where == "OBJECTCLAS IN ('DEBI','KRED','MATERIAL')"


def test_refuse_wide_whole_table_reads():
    plans = _plan()
    out = ep.refuse_wide(plans, {"BSIK": 60_000_000, "MARD": 1000})
    assert set(out) == {"BSIK"} and "WIDE_READ_CELLS" in out["BSIK"]


def test_registry_lists_the_module_and_it_is_not_licensable():
    from api.services.process_discovery import _NOT_LICENSABLE
    from sap.extraction_registry import get_table_names

    assert "process_evidence" in _NOT_LICENSABLE
    assert {"CDPOS", "BSIK", "EKBE", "VBRP"} <= set(get_table_names("ecc", "process_evidence"))


def test_windows_helper_gives_iso_dates():
    assert ep.evidence_windows_from(TODAY) == {"changedoc_from": "2025-12-23", "doc_from": "2024-12-23"}
