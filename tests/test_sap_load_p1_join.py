"""The P1 join-up, offline with fakes: the DDIC target rules judge the staging dry run and block the load, the
Cockpit template's mandatory fields feed rule generation, the template route prefills through a mapping pack with
the target's configuration, a filled workbook loads through the same guards, and the reconciliation is kept.
Table and field names come from the ECC 6 bundle; staging names and values are synthetic."""
import io
import json

import pandas as pd
import pytest
from fastapi import HTTPException

from api.services import sf_target_rules_store as store
from api.services.migration import cockpit_templates as ct
from api.services.migration import staging_load as sl
from sap import ddic_target_rules as dtr
from sap.ddic import get_dictionary
from tests.test_cockpit_templates import template
from tests.test_staging_load import GOOD, STG, Conn, _route_work

STAGING = {STG: [sl.StagingField("MANDT", True, "CLNT", 3), sl.StagingField("MATNR", True, "CHAR", 40),
                 sl.StagingField("MAKTX", False, "CHAR", 5)]}


def _stored(mandatory=None, tables=None) -> list[tuple]:
    """sf_target_rules rows as the generate route stores them for the target."""
    got = dtr.generate(get_dictionary("ecc6"), tables or {}, {t: [f.__dict__ for f in fs] for t, fs in STAGING.items()},
                       {"cockpit_mandatory": mandatory or {}}, curated={})
    return [(r["n"], json.loads(r["r"]), "ddic:bundle", json.loads(r["p"]), json.loads(r["g"]), None)
            for r in store.rows(got, "ddic:bundle", {})]


def _zload(conn):
    return [c for c in conn.calls if c[0] == "Z_LOAD"]


@pytest.fixture
def fn(monkeypatch):
    from api.config import settings
    monkeypatch.setattr(settings, "staging_load_function", "Z_LOAD")


def test_a_failing_target_rule_blocks_the_load_before_any_call(monkeypatch, fn):
    import api.services.migration.export as ex

    work, conn, _, rid = _route_work(monkeypatch, "QAS", rules=_stored({STG: ["MAKTX"]}))
    blank = pd.DataFrame({"MATNR": ["M1", "M2"], "MAKTX": ["a", ""]})
    monkeypatch.setattr(ex, "load_run_tables", lambda s, run: ({"MARA": blank}, None))
    dry = work("t", rid, None, {}, "dry")
    c = dry["checks"][0]
    assert sl.validate(blank, STAGING[STG])["ok"]  # the staging checks alone would pass it
    assert c["target_errors"] == 1 and not c["ok"] and not dry["ok"]
    assert c["target_rules"][0]["rule"] == f"DDT-COCKPIT-{STG}-MAKTX" and dry["target_rules"]["rules"] > 0
    work.session.staging_filled = {"sha256": dry["rows_sha256"]}  # even approved, the failing rule blocks it
    out = work("t", rid, None, {}, "load")
    assert out["results"] == [] and _zload(conn) == []


def test_passing_rules_let_the_load_run(monkeypatch, fn):
    work, conn, _, rid = _route_work(monkeypatch, "QAS", rules=_stored({STG: ["MAKTX"]}))
    work.session.staging_filled = {"sha256": work("t", rid, None, {}, "dry")["rows_sha256"]}  # what was approved
    out = work("t", rid, None, {}, "load")
    assert out["checks"][0]["target_errors"] == 0 and [r["status"] for r in out["results"]] == ["written"]


def test_without_rules_the_dry_run_says_so_and_does_not_block(monkeypatch):
    work, _, _, rid = _route_work(monkeypatch, "QAS")
    out = work("t", rid, None, {}, "dry")
    assert out["ok"] and out["target_rules"]["rules"] == 0 and "generate" in out["target_rules"]["note"]


def test_data_table_check_table_rule_reads_the_target_configuration():
    staging = {STG: [*STAGING[STG], sl.StagingField("MTART", False, "CHAR", 4)]}
    rules = dtr.generate(get_dictionary("ecc6"), {"MARA": "material_master"},
                         {STG: [f.__dict__ for f in staging[STG]]}, {}, curated={})["rules"]
    values = dtr.values_from_config({"T134": [{"MTART": "FERT"}, {"MTART": "HAWA"}]}, rules)
    df = pd.DataFrame({"MATNR": ["M1", "M2"], "MAKTX": ["a", "b"], "MTART": ["FERT", "ZZZZ"]})
    got = sl.target_findings(rules, values, {"MARA": STG}, {"MARA": df}, staging)["tables"]["MARA"]
    assert got["errors"] == 1 and [r["rule"] for r in got["by_rule"]] == ["DDT-CHK-MARA-MTART"]
    # without the configuration read, the rule is not run rather than guessed
    nr = sl.target_findings(rules, {"codes": {}}, {"MARA": STG}, {"MARA": df}, staging)
    assert nr["tables"]["MARA"]["errors"] == 0 and "DDT-CHK-MARA-MTART" in nr["not_run"]
    # the data table's key rules are the staging table's to state: MARA's other keys are never demanded
    assert all(r["rule"].split("-")[1] in ("CHK",) for r in got["by_rule"])


def test_cockpit_mandatory_from_the_template_importance_column():
    sheets = ct.from_template(template(), "employee.xml")
    mapping = [{"COBJ_IDENT": "SYNTHETIC_OBJECT", "STRUCT_IDENT": "S_PERSONAL", "STAGING_TAB": "/1LT/DSXYZ000009"}]
    got, gaps = ct.cockpit_mandatory(sheets, mapping)
    want = [c.id for s in sheets for c in s.columns if c.mandatory]
    assert want and got == {"/1LT/DSXYZ000009": want} and gaps == []
    none, gaps = ct.cockpit_mandatory(sheets, [])
    assert none == {} and gaps == ["structure S_PERSONAL: /1LT/DS_MAPPING names no staging table for it"]


def test_rules_work_discovers_the_staging_tables_read_only(monkeypatch):
    from api.routes import staging_load as route

    _, conn, opened, rid = _route_work(monkeypatch, "QAS")
    sid, staging, mandatory, gaps = route._rules_work("t", rid, None, (template(), "employee.xml"))
    assert sid == "tgt" and list(staging) == [STG] and opened == ["tgt"]
    # the test target's mapping uses other column names, so no structure can be paired: a gap, not a guess
    assert mandatory == {} and gaps and _zload(conn) == []
    _, _, opened, rid = _route_work(monkeypatch, "PRD")
    with pytest.raises(HTTPException) as e:
        route._rules_work("t", rid, None, None)
    assert e.value.status_code == 409 and opened == []


def test_a_template_basis_workbook_reads_back_by_field_id_not_label():
    data, _ = ct.build(ct.from_template(template(), "employee.xml"), get_dictionary("ecc6"),
                       prefill={"PA0002": [{"PERNR": "00000001", "BEGDA": "2020-01-01", "NACHN": "Example"}]},
                       marker={"basis": "template", "version_id": "run-1"})
    frames, marker = ct.filled(data)
    df = frames["Personal Data"]
    assert marker["version_id"] == "run-1" and {"PERNR", "BEGDA", "NACHN"} <= set(df.columns)
    assert df.loc[0, "BEGDA"] == "20200101"


def _filled_for(rid, rows=GOOD) -> tuple[bytes, str]:
    data, _ = ct.build(ct.from_staging(STAGING), get_dictionary("ecc6"), prefill={"MARA": rows.to_dict("records")},
                       marker={"basis": "staging", "version_id": str(rid)})
    return data, "filled.xlsx"


def test_a_filled_workbook_loads_through_the_same_path(monkeypatch, fn):
    work, conn, _, rid = _route_work(monkeypatch, "QAS", rules=_stored())
    rows = pd.DataFrame({"MATNR": ["F1", "F2", "F3"], "MAKTX": ["x", "y", "z"]})
    out = work("t", rid, None, {}, "load", _filled_for(rid, rows))
    assert out["source"] == "filled" and out["checks"][0]["table"] == STG and out["checks"][0]["rows"] == 3
    sent = [kw["IT_DATA"] for fn_, kw in _zload(conn) if kw["IV_TESTRUN"] == ""][0]
    assert [r["WA"] for r in sent] == ["MATNR\tMAKTX", "F1\tx", "F2\ty", "F3\tz"]


def test_a_filled_workbook_of_another_run_is_refused(monkeypatch):
    import uuid

    work, conn, opened, rid = _route_work(monkeypatch, "QAS")
    with pytest.raises(HTTPException) as e:
        work("t", rid, None, {}, "dry", _filled_for(uuid.uuid4()))
    assert e.value.status_code == 422 and "another run" in e.value.detail and opened == []


def test_template_route_prefills_through_the_pack_with_the_target_configuration(monkeypatch):
    from api.routes import staging_load as route
    from api.services.migration import mapping_packs as mp

    _, _, _, rid = _route_work(monkeypatch, "QAS")
    src = pd.DataFrame({"PERNR": ["00000001"], "BEGDA": ["20200101"], "ENDDA": ["99991231"], "VORNA": ["Ann"],
                        "NACHN": ["Example"], "GESCH": ["2"]})
    import api.services.migration.export as ex
    monkeypatch.setattr(ex, "load_run_tables", lambda s, run: ({"PA0002": src}, get_dictionary("ecc6")))
    cfg = {"T77S0": [{"GRPID": "X"}]}
    monkeypatch.setattr(dtr, "config_rows", lambda s, sid: cfg)
    pack = {**mp.shipped()["sap_hcm_infotypes"], "target": "sap_hcm", "targets": {}, "value_maps": {}}
    monkeypatch.setattr(route, "_pack", lambda s, t, p: pack)
    seen = {}
    real = ct.prefill_rows
    monkeypatch.setattr(ct, "prefill_rows", lambda p, s, c=None: seen.update(pack=p, sources=s, config=c) or real(p, s, c))
    data, summary = route._template_work("t", rid, None, (template(), "employee.xml"), "sap_hcm_infotypes")
    assert seen["pack"] is pack and seen["config"] is cfg and list(seen["sources"]) == ["PA0002"]
    assert summary["prefilled_rows"] == 1
    from openpyxl import load_workbook
    marker = {r[0]: r[1] for r in load_workbook(io.BytesIO(data))["_meridian"].iter_rows(values_only=True)}
    assert "sap_hcm_infotypes" in marker["pack"]


def test_reconcile_is_kept_on_the_run(monkeypatch):
    from api.routes import sap_load_reconcile as slr
    from api.routes import staging_load as route

    _, conn, _, rid = _route_work(monkeypatch, "QAS")
    seen = {}

    def fake(s, tenant_id, run_id, tables=None):
        seen["tables"] = tables
        return {"summary": {"kind": "staging", "records": 2, "found": 2, "missing": 0}, "records": [],
                "undo": {"items": [], "not_undoable": [{"reason": "x", "keys": [], "count": 2}], "notes": []}}
    monkeypatch.setattr(slr, "_staging", fake)
    import workers.db as wdb
    session = wdb.tenant_session(None, "t").__enter__()
    out = route._reconcile_work("t", rid, _filled_for(rid), "u1")
    assert out["source"] == "filled" and out["by"] == "u1" and out["undo"]["not_undoable"] == 2
    assert list(seen["tables"]) == [STG]
    stored = json.loads(session.updates[-1]["j"])
    assert stored["summary"]["records"] == 2 and stored["source"] == "filled"
