"""Migration execution (dry-run): waves, load files, mock load, reconciliation, sign-off, run book."""
import ast
from pathlib import Path

import pandas as pd
import pytest

from api.routes import load_plan as route
from api.services.migration import execution as ex
from api.services.migration import load_plan as lp
from sap.ddic import get_dictionary

D = get_dictionary("s4hana")


def _plan(mods=("fi_gl", "sd_customer_master", "accounts_payable")):
    return lp.build_plan(list(mods), D, route._columns)


def test_waves_follow_plan_order_and_gate_on_dqs():
    plan = _plan()
    ok = ex.plan_waves(plan, {m: 90 for m in ("fi_gl", "sd_customer_master", "accounts_payable")})
    assert [w.modules[0] for w in ok][0] == "fi_gl" and all(w.ready for w in ok)
    bad = ex.plan_waves(plan, {"fi_gl": 60, "sd_customer_master": 95, "accounts_payable": None})
    assert not bad[0].ready and "below gate" in bad[0].blockers[0]
    assert not bad[1].ready and any("not ready" in b for b in bad[1].blockers)
    assert any("no DQS" in b for w in bad for b in w.blockers)


def _kna1(**o):
    return pd.DataFrame([{"KUNNR": "0000000001", "LAND1": "ZA", "NAME1": "Acme", **o}])


def test_cockpit_and_lsmw_files_use_only_ddic_fields():
    df = _kna1().assign(NOT_A_FIELD="x", SOURCE_RECORD="k")
    c = ex.cockpit_staging_csv("KNA1", df, D)
    assert c["unknown_columns"] == ["NOT_A_FIELD"] and "NOT_A_FIELD" not in c["content"]
    assert c["content"].splitlines()[0] == ",".join(c["fields"]) and c["fields"][0] == "KUNNR"
    flat = ex.lsmw_flat_file("KNA1", _kna1(NAME1="x" * 36), D)
    assert flat["rows"] == 0 and "NAME1 length 36 > 35" in flat["rejected"][0]["errors"]
    assert ex.lsmw_flat_file("KNA1", _kna1(), D)["content"].count("\t") == len(c["fields"]) - 1
    assert set(ex.template_spec("KNA1", D)["field"]) >= {"KUNNR", "LAND1"}


def test_mock_load_key_ref_and_mandatory_integrity():
    knb1 = pd.DataFrame([{"KUNNR": "1", "BUKRS": "1000", "AKONT": ""},
                         {"KUNNR": "1", "BUKRS": "1000", "AKONT": "113100"},   # duplicate key
                         {"KUNNR": "9", "BUKRS": "1000", "AKONT": "113100"}])  # no KNA1 9
    r = ex.mock_load({"KNB1": knb1, "KNA1": _kna1()}, D, ["KNB1", "KNA1"], reference_values={"T001": {"1000"}})
    rules = {i["rule"] for i in r["issues"]}
    assert {"duplicate_key", "mandatory_blank", "check_table", "load_order"} <= rules
    assert not r["passed"]
    clean = ex.mock_load({"KNA1": _kna1()}, D, ["KNA1"])
    assert clean["unchecked_references"]  # LAND1 -> T005 not available: counted, not passed


def test_reconcile_tolerance_and_signoff():
    src = {"KNA1": _kna1(), "KNB1": pd.DataFrame([{"KUNNR": "1", "BUKRS": "1000", "AKONT": "113100"}])}
    tgt = {"KNA1": _kna1(KUNNR="1", NAME1="Acme "), "KNB1": src["KNB1"].assign(AKONT="999")}
    r = ex.reconcile(src, tgt, D)
    assert r["tables"]["KNA1"]["passed"] and not r["tables"]["KNB1"]["passed"] and not r["passed"]
    assert r["tables"]["KNB1"]["differences"][0]["field"] == "AKONT"
    gone = ex.reconcile(src, {"KNA1": src["KNA1"], "KNB1": src["KNB1"].iloc[0:0]}, D, count_tol_pct=100)
    assert gone["tables"]["KNB1"]["passed"]
    with pytest.raises(ValueError):
        ex.sign_off(r, "a", "lead", "approve")
    rec = ex.sign_off(r, "a", "lead", "approve", note="accepted", accept_exceptions=True)
    assert rec["exceptions_accepted"] and len(rec["report_sha256"]) == 64
    assert ex.sign_off(r, "a", "lead", "reject")["decision"] == "reject"


def test_numeric_tolerance():
    s = {"MBEW": pd.DataFrame([{"MATNR": "1", "BWKEY": "P1", "VERPR": "100.00"}])}
    t = {"MBEW": pd.DataFrame([{"MATNR": "1", "BWKEY": "P1", "VERPR": "100.40"}])}
    if D.table("MBEW") is None or D.field("MBEW", "VERPR") is None:
        pytest.skip("MBEW.VERPR not in dictionary")
    assert not ex.reconcile(s, t, D)["passed"]
    assert ex.reconcile(s, t, D, abs_tol=0.5)["passed"]
    assert ex.reconcile(s, t, D, pct_tol=1)["passed"]


def test_runbook_and_rollback_order():
    plan = _plan(("fi_gl", "sd_customer_master"))
    waves = ex.plan_waves(plan, {"fi_gl": 90, "sd_customer_master": 50})
    md = ex.build_runbook(waves, D)
    assert "## Wave 1" in md and "BLOCKED" in md and "MERIDIAN_LIVE_WRITEBACK_ENABLED" in md and "## Rollback" in md
    files = ex.rollback_key_files({"KNA1": _kna1(), "KNB1": pd.DataFrame([{"KUNNR": "1", "BUKRS": "1000"}])}, D,
                                  ["KNA1", "KNB1"])
    assert [f["table"] for f in files] == ["KNB1", "KNA1"]


def test_module_cannot_reach_sap_connections():
    tree = ast.parse(Path(ex.__file__).read_text())
    mods = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module} | \
           {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert not {m for m in mods if m.startswith("sap") and m != "sap.ddic"}
    assert not any("staging_load" in m or "rfc" in m for m in mods)
