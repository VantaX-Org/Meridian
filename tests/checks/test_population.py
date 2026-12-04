"""Population gates in sap/dictionaries/populations.yaml: blocked vendors, customers and materials,
withdrawn ECC employees and future-dated records. Each test builds a small frame, checks the excluded
count, and checks that a rule reading an except field still judges every record."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pandas as pd

from checks.population import exclude, exclusions, policy

_DDIC = Path(__file__).resolve().parents[2] / "sap" / "dictionaries" / "ecc6" / "tables"


def _run(table: str, frame: pd.DataFrame, columns: list[str], config=None, as_of=None):
    xs = exclusions({}, [table], columns)
    frames = SimpleNamespace(frames={}, config=config or {}, as_of=as_of)
    return exclude(frame, xs, frames)


def test_vendor_blocked_only_when_posting_and_purchasing_both_blocked():
    f = pd.DataFrame({"LFA1.LIFNR": ["1", "2", "3", "4"], "LFA1.SPERR": ["X", "X", "", ""],
                      "LFA1.SPERM": ["X", "", "X", ""], "LFA1.TELF1": [""] * 4})
    kept, n = _run("LFB1", f, ["LFA1.TELF1"])
    assert n == {"blocked": 1} and list(kept["LFA1.LIFNR"]) == ["2", "3", "4"]
    # a rule on the vendor's tax number still sees blocked vendors (deciding whether to unblock)
    assert not [x for x in exclusions({}, ["LFA1"], ["LFA1.STCD1"]) if x["id"] == "blocked"]


def test_customer_blocked_needs_every_central_block():
    f = pd.DataFrame({"KNA1.SPERR": ["X", "X"], "KNA1.AUFSD": ["01", "01"], "KNA1.LIFSD": ["01", ""],
                      "KNA1.FAKSD": ["01", "01"], "KNVV.KDGRP": ["", ""]})
    kept, n = _run("KNVV", f, ["KNVV.KDGRP"])
    assert n == {"blocked": 1} and len(kept) == 1
    assert not [x for x in exclusions({}, ["KNA1"], ["KNA1.NAME1"]) if x["id"] == "blocked"]


def test_material_status_blocked_read_from_t141():
    f = pd.DataFrame({"MARA.MATNR": ["A", "B", "C"], "MARA.MSTAE": ["Z1", "Z2", ""], "MARC.DISPO": [""] * 3})
    t141 = pd.DataFrame({"T141.MMSTA": ["Z1", "Z2"], "T141.DEINK": ["B", "A"], "T141.DBEST": ["B", "B"]})
    kept, n = _run("MARC", f, ["MARC.DISPO"], config={"T141": t141})
    assert n == {"blocked": 1} and list(kept["MARA.MATNR"]) == ["B", "C"]  # Z2 only warns in purchasing
    kept, n = _run("MARC", f, ["MARC.DISPO"])  # T141 not read: nothing dropped, said so
    assert len(kept) == 3 and n == {"unverified_blocked": 3}
    assert not [x for x in exclusions({}, ["MARA"], ["MARA.MEINS"]) if x["id"] == "blocked"]


def test_withdrawn_employee_gates_pay_not_history():
    f = pd.DataFrame({"PA0000.STAT2": ["0", "3"], "PA0014.BETRG": ["", ""]})
    kept, n = _run("PA0014", f, ["PA0014.BETRG"])
    assert n == {"withdrawn": 1} and len(kept) == 1
    assert not [x for x in exclusions({}, ["PA0001"], ["PA0001.KOSTL"]) if x["id"] == "withdrawn"]
    assert not [x for x in exclusions({}, ["PA0014"], ["PA0014.ENDDA"]) if x["id"] == "withdrawn"]


def test_future_dated_records_judged_once_current():
    f = pd.DataFrame({"PA0008.BEGDA": ["20260101", "2027-03-01", "00000000"], "PA0008.TRFGR": [""] * 3})
    kept, n = _run("PA0008", f, ["PA0008.TRFGR"], as_of="2026-12-03")
    assert n == {"future_dated": 1} and len(kept) == 2
    kept, n = _run("KONH", pd.DataFrame({"KONH.DATAB": ["20270101", "20250101"], "KONH.KSCHL": ["", ""]}),
                   ["KONH.KSCHL"], as_of="2026-12-03")
    assert n == {"future_dated": 1}
    # a rule judging the validity end still sees future records
    assert not [x for x in exclusions({}, ["KONH"], ["KONH.DATBI"]) if x["id"] == "future_dated"]


def test_gate_fields_exist_in_ddic():
    """Never an invented field: every new gate field is in the ECC data dictionary."""
    for xs in policy().values():
        for x in xs:
            if x["id"] not in ("blocked", "withdrawn", "future_dated"):
                continue
            spec = x.get("in_table") or {}
            for f in [*(x.get("fields") or [x["field"]]),
                      *(f"{spec['table']}.{c}" for c in [spec.get("column"), *(spec.get("where") or {})] if spec)]:
                t, col = f.split(".", 1)
                assert f'"{col}"' in (_DDIC / f"{t}.json").read_text(), f


def test_rule_judging_a_parent_flag_keeps_the_records_that_carry_it():
    # SDCM246 flags output records of customers marked for deletion: the deletion cascade must not hide them
    rule = {"id": "SDCM246", "target_table": "KNA1", "target_when": {"LOEVM": "X"}}
    assert not [x for x in exclusions(rule, ["KNVD"], ["KNVD.KUNNR"]) if x["id"] == "deleted"]
    assert [x for x in exclusions({}, ["KNVD"], ["KNVD.KUNNR"]) if x["id"] == "deleted"]
    # SDCM818 wants an active payer (LOEVM blank): the deleted customer itself stays out of scope
    active = {"id": "SDCM818", "target_table": "KNA1", "target_when": {"LOEVM": {"blank": True}}}
    assert [x for x in exclusions(active, ["KNA1"], ["KNA1.KNRZA"]) if x["id"] == "deleted"]
