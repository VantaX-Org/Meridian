"""The join-up of the SAP move slices M1-M5 (api/services/migration/move_join.py and its routes), offline with fakes:
the object registry against the target maps, the per-object template prefill, the pack's consistency checks in the
staging dry run (blocking the load), the cross-object load order with its warnings, the move read-back, and the
mapping pack list. Synthetic keys and values; table and field names from the ECC 6 bundle. No system is called."""
from __future__ import annotations

import pandas as pd
import pytest
from fastapi import HTTPException

from api.services.migration import mapping_packs as mp
from api.services.migration import move_join as mj
from tests.test_staging_load import _route_work

PACKS = {"sap_master_data": "ecc_customer_vendor", "sap_material": "sap_material", "sap_finance": "sap_finance",
         "sap_documents": "sap_documents", "sap_operations": "sap_operations"}
# target map entities with no Cockpit file or staging object (the slices' GAPS: house_bank, qm_info_record)
NO_OBJECT = {"T012", "T012K", "QINF"}


def _pack(target: str) -> dict:
    return mp.shipped()[PACKS[target]]


# ── the registry ────────────────────────────────────────────────────────────


@pytest.mark.parametrize("target", sorted(PACKS))
def test_every_object_entity_is_a_target_map_entity_and_every_entity_has_an_object(target):
    tmap = mp._target_file(target)
    ents = {s.get("entity", n) for n, s in tmap["entities"].items()}
    used = {e for o in mj.objects(target).values() for e in o["entities"]}
    assert used <= ents
    assert ents - used <= NO_OBJECT
    assert mj.target_of(_pack(target)) == target


def test_restrict_keeps_one_object_and_its_document_type():
    rows = {"EKKO": [{"EBELN": "4500000001", "BSTYP": "F"}, {"EBELN": "4600000001", "BSTYP": "K"}],
            "EKPO": [{"EBELN": "4500000001", "EBELP": "00010"}, {"EBELN": "4600000001", "EBELP": "00010"}],
            "VBAK": [{"VBELN": "0000000001", "VBTYP": "C"}], "EINA": [{"INFNR": "5300000001"}]}
    po = mj.restrict(rows, "sap_documents", "purchase_order")
    assert po == {"EKKO": [rows["EKKO"][0]], "EKPO": [rows["EKPO"][0]]}
    assert list(mj.restrict(rows, "sap_documents", "purchase_contract")["EKKO"]) == [rows["EKKO"][1]]
    assert mj.restrict(rows, "sap_documents", "source_list") == {}
    tl = {"PLKO": [{"PLNTY": "N", "PLNNR": "1"}, {"PLNTY": "E", "PLNNR": "2"}],
          "PLPO": [{"PLNTY": "N", "PLNNR": "1"}, {"PLNTY": "E", "PLNNR": "2"}]}
    assert mj.restrict(tl, "sap_operations", "routing") == {"PLKO": [tl["PLKO"][0]], "PLPO": [tl["PLPO"][0]]}
    with pytest.raises(mj.JoinError):
        mj.restrict(rows, "sap_documents", "product")


# ── consistency in one shape ────────────────────────────────────────────────


def test_material_findings_group_keys_per_check():
    src = {"MARA": pd.DataFrame({"MATNR": ["000000000000000101"], "MTART": ["ZRAW"], "MBRSH": ["M"],
                                 "MEINS": ["EA"]}, dtype=object),
           "MARC": pd.DataFrame({"MATNR": ["000000000000000199"], "WERKS": ["P100"], "DISMM": ["PD"]},
                                 dtype=object)}
    got = mj.findings(_pack("sap_material"), mp.apply(_pack("sap_material"), src)["canonical"])
    by = {f["id"]: f for f in got["findings"]}
    assert by["view_without_material"]["keys"] == ["000000000000000199"]
    assert by["no_description"]["level"] == "error" and got["errors"] == 2 and got["warnings"] == 0


def test_documents_and_partner_findings_keep_rule_results_and_not_run():
    docs = mj.findings(_pack("sap_documents"), mp.Canonical("documents"))
    assert docs["errors"] == 0 and docs["checks"] > 0 and docs["not_run"]
    assert all(n["reason"] for n in docs["not_run"])
    bp = mp.Canonical("business_partner")
    for t in bp.model:
        bp.frame(t)
    bp.append("customer", pd.DataFrame({"bp_id": ["C-1"], "customer_id": ["1"]}),
              pd.DataFrame({"bp_id": ["s"], "customer_id": ["s"]}))
    got = mj.findings(_pack("sap_master_data"), bp)
    assert {f["id"] for f in got["findings"]} >= {"CVI-CUST-BP"} and got["errors"] >= 1
    assert mj.findings({"pack": "x"}, mp.Canonical("hr")) is None


# ── the cross-object load order ─────────────────────────────────────────────


def _obj(order: dict, ref: str) -> dict:
    return next(o for o in order["objects"] if o["ref"] == ref)


def test_finance_open_items_wait_for_the_partner_objects():
    order = mj.object_order(_pack("sap_finance"))
    ar = _obj(order, "sap_finance:ar_open_item")
    assert any(p["objects"] == ["sap_master_data:customer"] for p in ar["missing"])
    assert ar["wave"] > _obj(order, "sap_finance:gl_account")["wave"]
    done = mj.object_order(_pack("sap_finance"), {"sap_master_data:customer", "sap_finance:gl_account",
                                                  "sap_finance:cost_center", "sap_finance:profit_center"})
    assert _obj(done, "sap_finance:ar_open_item")["missing"] == []


def test_task_list_types_need_only_their_own_objects():
    order = mj.object_order(_pack("sap_operations"))
    routing = {r for p in _obj(order, "sap_operations:routing")["prerequisites"] for r in p["objects"]}
    assert "sap_operations:equipment" not in routing and "sap_operations:work_center" in routing
    eq = {r for p in _obj(order, "sap_operations:equipment_task_list")["prerequisites"] for r in p["objects"]}
    assert "sap_operations:equipment" in eq
    # an object loading with another (MPOS with MPLA) gets that one's prerequisites
    assert _obj(order, "sap_operations:maintenance_item")["prerequisites"]


def test_documents_order_starts_with_the_master_data_objects():
    order = mj.object_order(_pack("sap_documents"))
    po = _obj(order, "sap_documents:purchase_order")
    assert any("sap_master_data:supplier" in p["objects"] for p in po["prerequisites"])
    assert po["wave"] > _obj(order, "sap_master_data:supplier")["wave"]


# ── the routes' workers ─────────────────────────────────────────────────────


def _material_run(monkeypatch, fn_on=True):
    import api.services.migration.export as ex
    from api.config import settings
    from api.routes import staging_load as route

    if fn_on:
        monkeypatch.setattr(settings, "staging_load_function", "Z_LOAD")
    work, conn, _, rid = _route_work(monkeypatch, "QAS")
    mara = pd.DataFrame({"MATNR": ["M1", "M2"], "MTART": ["ZRAW", "ZRAW"]}, dtype=object)  # no sector, base unit
    monkeypatch.setattr(ex, "load_run_tables", lambda s, run: ({"MARA": mara}, None))
    monkeypatch.setattr(route, "_pack", lambda s, t, p: mp.shipped()[p])
    return work, conn, rid


def test_dry_run_adds_the_pack_consistency_and_its_errors_block_the_load(monkeypatch):
    work, conn, rid = _material_run(monkeypatch)
    plain = work("t", rid, None, {}, "dry")
    assert plain["ok"] and "move" not in plain
    dry = work("t", rid, None, {}, "dry", None, "sap_material", "product")
    move = dry["move"]
    assert move["object"] == "sap_material:product" and move["consistency_source"] == "run"
    assert {f["id"] for f in move["consistency"]["findings"]} >= {"header_incomplete"}
    assert not dry["ok"]
    work.session.staging_filled = {"sha256": dry["rows_sha256"]}  # approved as checked: the checks still block it
    out = work("t", rid, None, {}, "load", None, "sap_material", "product")
    assert out["results"] == [] and not [c for c in conn.calls if c[0] == "Z_LOAD"]


def test_an_object_of_another_target_map_is_refused(monkeypatch):
    work, _, rid = _material_run(monkeypatch)
    with pytest.raises(HTTPException) as e:
        work("t", rid, None, {}, "dry", None, "sap_material", "purchase_order")
    assert e.value.status_code == 422


def test_move_order_lists_what_this_target_has_loaded(monkeypatch):
    from api.routes import staging_load as route

    _material_run(monkeypatch)
    monkeypatch.setattr(route, "_loaded", lambda s, t, d: {"sap_master_data:supplier"})
    import uuid
    got = route._order_work("t", uuid.uuid4(), "sap_documents", "purchase_order")
    assert got["object"] == "sap_documents:purchase_order" and got["loaded"] == ["sap_master_data:supplier"]
    assert got["missing"] and all("sap_master_data:supplier" not in p["objects"] for p in got["missing"])
    route.MoveOrderOut(**got)  # the response model takes it


def test_template_prefills_only_the_chosen_object(monkeypatch):
    from api.routes import staging_load as route
    from api.services.migration import cockpit_templates as ct

    _material_run(monkeypatch)
    seen = {}
    monkeypatch.setattr(ct, "prefill_rows", lambda p, s, c=None: ({"EKKO": [{"EBELN": "1", "BSTYP": "F"}],
                                                                   "EINA": [{"INFNR": "2"}]}, {}))
    monkeypatch.setattr(ct, "build", lambda sheets, d, **kw: seen.update(kw) or (b"", {}))
    monkeypatch.setattr(ct, "from_template", lambda data, name: [])
    import uuid
    route._template_work("t", uuid.uuid4(), None, (b"x", "t.xml"), "sap_documents", "purchase_order")
    assert seen["prefill"] == {"EKKO": [{"EBELN": "1", "BSTYP": "F"}]}
    with pytest.raises(HTTPException):
        route._template_work("t", uuid.uuid4(), None, (b"x", "t.xml"), None, "purchase_order")


class _ReadBack:
    """read_table_full over a dict of synthetic target rows."""

    def __init__(self, tables: dict[str, list[dict]]):
        self.tables = tables
        self.reads: list[str] = []

    def read_table_full(self, table, cols, keys, where=""):
        self.reads.append(table)
        return pd.DataFrame(self.tables.get(table, []), columns=cols, dtype=object).fillna("")


def test_finance_reconcile_reads_masters_and_totals():
    rows = {"SKA1": [("k", {"KTOPL": "SYNC", "SAKNR": "0000100000", "XBILK": "X"}, {})],
            "BSID": [("k", {"BUKRS": "1000", "HKONT": "0000140000", "WAERS": "EUR", "SHKZG": "S",
                            "WRBTR": "10.00", "DMBTR": "10.00", "KUNNR": "1"}, {})]}
    conn = _ReadBack({"SKA1": [{"KTOPL": "SYNC", "SAKNR": "0000100000", "XBILK": "X"}],
                      "BSID": [{"BUKRS": "1000", "HKONT": "0000140000", "WAERS": "EUR", "SHKZG": "S",
                                "WRBTR": "10.00", "DMBTR": "10.00"}]})
    got = mj.reconcile(_pack("sap_finance"), conn, rows)
    assert [p["name"] for p in got["parts"]] == ["finance_masters", "finance_totals"]
    assert got["ok"] and set(conn.reads) == {"SKA1", "BSID"}
    conn.tables["BSID"][0]["WRBTR"] = "9.00"
    off = mj.reconcile(_pack("sap_finance"), conn, rows)
    assert not off["ok"] and off["parts"][1]["rows"][0]["diff"] == ["WRBTR"]


def test_material_reconcile_is_per_record_and_documents_by_totals():
    rows = {"MARA": [("k", {"MATNR": "000000000000000101", "MTART": "ZRAW"}, {})]}
    got = mj.reconcile(_pack("sap_material"), _ReadBack({"MARA": []}), rows)
    assert got["parts"][0]["kind"] == "masters" and got["parts"][0]["missing"] == 1 and not got["ok"]
    doc = {"EKKO": [("k", {"EBELN": "4500000001", "BSART": "NB", "EKORG": "1000", "WAERS": "EUR"}, {})]}
    got = mj.reconcile(_pack("sap_documents"), _ReadBack({"EKKO": [doc["EKKO"][0][1]]}), doc)
    assert got["parts"][0]["kind"] == "totals" and got["ok"]
    assert mj.reconcile({"target": "successfactors"}, None, {}) is None


def test_reconcile_route_keeps_the_move_read_back(monkeypatch):
    import json

    import workers.db as wdb
    from api.routes import sap_load_reconcile as slr
    from api.routes import staging_load as route

    _material_run(monkeypatch)
    monkeypatch.setattr(slr, "_staging", lambda s, t, r, tables=None: {
        "summary": {"kind": "staging", "records": 0, "found": 0, "missing": 0}, "records": [],
        "undo": {"items": [], "not_undoable": [], "notes": []}})
    monkeypatch.setattr(slr, "_connect", lambda s, t, sid: _ReadBack({"MARA": []}))
    session = wdb.tenant_session(None, "t").__enter__()
    session.execute = (lambda real: lambda sql, params=None: type("R", (), {"scalar": lambda self: "ecc6"})()
                       if "system_type" in str(sql) else real(sql, params))(session.execute)
    import uuid
    out = route._reconcile_work("t", uuid.uuid4(), None, "u1", "sap_material")
    assert out["move"]["target"] == "sap_material" and out["move"]["parts"][0]["records"] == 2
    route.MoveReconcileOut(**out["move"])
    assert json.loads(session.updates[-1]["j"])["move"]["pack"] == "sap_material"


# ── the mapping pack list ───────────────────────────────────────────────────


def test_pack_entries_carry_model_target_objects_and_gaps():
    from api.routes import mapping_packs as route

    e = route.PackEntryOut(**route._entry("sap_documents", _pack("sap_documents"), None, True))
    assert (e.canonical, e.target, e.slice) == ("documents", "sap_documents", "M4")
    assert "purchase_order" in {o.key for o in e.objects} and "s4hana_cloud" in {g.key for g in e.gaps}
    hr = route._entry("sap_hcm_infotypes", mp.shipped()["sap_hcm_infotypes"], 3, True)
    assert hr["canonical"] == "hr" and hr["objects"] == [] and hr["latest_version"] == 3


def test_the_material_target_map_validates_offline_against_the_ddic():
    cat = mp.offline_catalogue(_pack("sap_material"))
    assert "MARA" in cat["sets"] and mp.validate(_pack("sap_material"), None, cat)["errors"] == []


def test_the_list_route_answers_every_model_with_a_tenant_pack(monkeypatch):
    import asyncio
    import json
    from types import SimpleNamespace

    from api.routes import mapping_packs as route

    own = {**mp.shipped()["sap_finance"], "pack": "project_finance", "title": "Project finance"}

    class _Res:
        def __init__(self, rows):
            self.rows = rows

        def all(self):
            return self.rows

        def first(self):
            return self.rows[0] if self.rows else None

    class _Db:
        async def execute(self, sql, params=None):
            q = str(sql)
            if "MAX(version)" in q:
                return _Res([("project_finance", 2)])
            if "SELECT version, body" in q:
                return _Res([(2, json.dumps(own))])
            return _Res([])

    out = asyncio.run(route.list_packs(_Db(), SimpleNamespace(id="00000000-0000-0000-0000-000000000001")))
    got = route.PackListOut(**out)
    by = {p.pack: p for p in got.packs}
    assert by["project_finance"].canonical == "finance" and not by["project_finance"].shipped
    assert by["project_finance"].latest_version == 2 and by["project_finance"].objects
    assert {"hr", "material", "finance", "documents", "operations", "business_partner"} <= set(got.models)
    assert got.canonical == got.models["hr"]
