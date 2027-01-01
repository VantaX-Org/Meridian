"""Slices P2.4 and P2.5: S/4HANA Cloud collection templates (api/services/migration/s4_templates.py), the S/4 target
map (targets/s4hana_cloud.yaml), the template routes (api/routes/s4_load.py), and the Migration Cockpit file route for
an S/4HANA Cloud target. Offline on the synthetic service documents of test_s4_catalogue; no tenant is contacted."""
from __future__ import annotations

import contextlib
import io
import types
import uuid

import pandas as pd
import pytest
from openpyxl import load_workbook

from api.services.migration import mapping_packs as mp
from api.services.migration import s4_templates as st
from sap import s4_load as sl
from tests.test_s4_load import CAT, DOCS, RULES

VALUES = {"codes": {"CategoryVH.CategoryCode": {"rows": [{"code": "A"}, {"code": "B"}]}}, "errors": {}}
PACK = {"pack": "synthetic_s4", "version": 1, "source": {"type": "file", "sheets": ["src"]},
        "target": "s4hana_cloud",
        "targets": {"Item": {"from": "person", "fields": {"ItemID": "person_id", "Name": "birth_place"}}},
        "maps": [{"to": "person", "from": "src", "fields": {"person_id": "ID", "birth_place": "N"}}]}
SRC = {"src": pd.DataFrame({"ID": ["I7", "I8"], "N": ["Seven", "Eight"]})}


def _help(book) -> dict[tuple[str, str], dict]:
    rows = list(book["Help"].iter_rows(values_only=True))
    return {(r[2], r[3]): dict(zip(rows[0], r)) for r in rows[1:]}


def _lists(ws) -> dict[str, str]:
    return {str(dv.sqref).split(":")[0].rstrip("0123456789"): dv.formula1 for dv in ws.data_validations.dataValidation}


def test_sheets_are_the_loadable_sets_and_columns_what_a_load_may_send():
    assert st.loadable_sets(CAT) == ["Item", "Partner", "PartnerRole"]  # not ItemLog, not the CategoryVH value help
    cols = st.columns(CAT, "Item")
    assert cols[0] == "ItemID"
    # computed (CreatedAt), neither insertable nor updatable (ItemUUID) and binary (Attachment) are left out
    assert not {"CreatedAt", "ItemUUID", "Attachment"} & set(cols)
    assert {"Name", "Category", "Status", "Origin", "Region", "Note"} <= set(cols)
    assert "CreatedBy" not in st.columns(CAT, "Partner") and "LegacyId" in st.columns(CAT, "Partner")


def test_template_help_dropdowns_prefill_status_and_marker():
    rows, _ = st.prefill_rows(PACK, SRC, CAT)
    assert rows == {"Item": [{"ItemID": "I7", "Name": "Seven"}, {"ItemID": "I8", "Name": "Eight"}]}
    data, summary = st.build(CAT, VALUES, ["Item", "Partner"], prefill=rows,
                             marker=st.marker_of(PACK, version_id="run-1", catalogue_hash="odata:x"))
    book = load_workbook(io.BytesIO(data))
    ws = book["Item"]
    head = [c.value for c in ws[1]]
    assert head[0] == "ItemID" and head[-1] == st.STATUS
    assert [c.value for c in ws[3]][:2] == ["I7", "Seven"] and ws.cell(3, len(head)).value == st.TO_FILL  # Region
    letter = {h: chr(65 + i) for i, h in enumerate(head)}
    lists = _lists(ws)
    assert lists[letter["Category"]] == '"A,B"' and lists[letter["Status"]] == '"Draft,Released"'
    h = _help(book)
    assert h[("Item", "Region")]["Required on create"] == "yes"  # static FieldControl Mandatory
    assert h[("Item", "Name")]["Required on create"] == "yes"  # InsertRestrictions RequiredProperties
    assert "Core.Immutable" in h[("Item", "Origin")]["Note"] and not h[("Item", "Origin")]["Update"]
    assert "dynamic field control" in h[("Item", "Note")]["Note"]
    assert h[("Item", "Category")]["Value list"] == "CategoryVH.CategoryCode" and h[("Item", "Category")]["Values"] == 2
    assert h[("Item", "Amount")]["Format"] == "number, up to 7 digits, 2 after the point"
    assert summary["sets"]["Item"]["prefilled"] == 2 and summary["sets"]["Item"]["required_blank"] == 2
    assert book["_meridian"].sheet_state == "hidden"
    # without value lists read, the help says so and the cell stays open
    data, _ = st.build(CAT, None, ["Item"])
    book = load_workbook(io.BytesIO(data))
    assert "not read from the destination yet" in _help(book)[("Item", "Category")]["Note"]
    assert letter["Category"] not in _lists(book["Item"])


def _filled(rows: list[list], sets=("Item",)) -> bytes:
    data, _ = st.build(CAT, VALUES, list(sets), marker={"version_id": "run-1"})
    book = load_workbook(io.BytesIO(data))
    ws = book["Item"]
    head = [c.value for c in ws[1]]
    for n, r in enumerate(rows, start=3):
        for k, v in r:
            ws.cell(n, head.index(k) + 1, v)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def test_read_back_gives_the_loaders_records_and_refuses_bad_cells():
    data = _filled([
        [("ItemID", "I2"), ("Name", "new"), ("Region", "R"), ("ValidFrom", "20240131")],
        [("ItemID", "I9"), ("Name", "#REF!")],  # an Excel error: refused, the row keeps its other cells
        [("ItemID", "I2"), ("Name", "other")],  # the same key with other values: refused
        [("Name", "numbered by the destination"), ("Region", "R")],  # no key: a create the destination numbers
    ])
    got = st.read_back(data, "filled.xlsx", CAT)
    assert got["records"] == {"Item": [{"ItemID": "I2", "Name": "new", "Region": "R", "ValidFrom": "2024-01-31"},
                                       {"ItemID": "I9"}, {"Name": "numbered by the destination", "Region": "R"}]}
    reasons = {(c["row"], c["field"]): c["reason"] for c in got["refused"]}
    assert "#REF!" in reasons[(4, "Name")] and "different values on rows 3 and 5" in reasons[(5, "ItemID")]
    assert got["marker"]["version_id"] == "run-1"
    # the records go straight into the loader's dry run
    dry = sl.dry_run(CAT, RULES, got["records"], VALUES)
    assert dry["sets"]["Item"]["records"] == 3 and dry["sets"]["Item"]["errors"] >= 1  # I9 lacks Name and Region


def test_read_back_refuses_a_file_that_is_not_an_s4_template():
    from api.services import sf_roundtrip as rt
    from api.services.migration import cockpit_templates as ct
    from tests.test_cockpit_templates import template
    from sap.ddic import get_dictionary
    data, _ = ct.build(ct.from_template(template(), "t.xml"), get_dictionary("ecc6"), marker={"version_id": "r"})
    with pytest.raises(rt.RoundTripError):
        st.read_back(data, "x.xlsx", CAT)


# ── mapping pack target map (P2.5 b) ──

def test_s4_target_map_ships_no_entity_and_a_pack_is_checked_against_the_documents():
    assert mp._target_file("s4hana_cloud")["entities"] == {}
    bad = {**PACK, "targets": {"Item": {"from": "person", "fields": {"ItemID": "person_id", "CreatedAt": "birth_date",
                                                                      "NoSuchProperty": "birth_place"}},
                               "NoSuchSet": {"from": "person", "fields": {"X": "person_id"}}}}
    out = mp.validate(bad, cat=CAT)
    msgs = {(i["name"], i["level"]): i["message"] for i in out["errors"] + out["warnings"]}
    assert ("Item.NoSuchProperty", "error") in msgs
    assert ("Item.CreatedAt", "warning") in msgs  # computed: no load sends it
    assert not any(n == "Item" and "not upsertable" in m for (n, _), m in msgs.items())  # Item takes inserts
    assert any("NoSuchSet" in n for (n, lvl) in msgs if lvl == "error")


# ── routes ──

def _session(monkeypatch):
    import workers.db as wdb
    from api.routes import s4_load as r
    run = types.SimpleNamespace(dest_system_id="tgt", source_system_id="src")
    monkeypatch.setattr(wdb, "get_sync_engine", lambda: None)
    monkeypatch.setattr(wdb, "tenant_session", lambda e, t: contextlib.nullcontext(object()))
    from api.services import s4_service_documents as s4d
    docs = [{**d, "metadata_hash": s4d.digest(d["edmx"])} for d in DOCS]
    monkeypatch.setattr(r, "_documents", lambda s, t, rid: (run, docs, VALUES))
    return r


def test_template_route_builds_from_stored_documents_and_prefills_through_the_pack(monkeypatch):
    import api.routes.staging_load as stl
    import api.services.migration.export as ex
    r = _session(monkeypatch)
    monkeypatch.setattr(stl, "_pack", lambda s, t, p: PACK)
    monkeypatch.setattr(ex, "load_run_tables", lambda s, run: (SRC, None))
    rid = uuid.uuid4()
    data, summary = r._template_work("t", rid, r.S4TemplateIn(sets=["Item"], pack="synthetic_s4"))
    assert list(summary["sets"]) == ["Item"] and summary["prefilled_rows"] == 2
    got = r._read_work("t", rid, data, "filled.xlsx")
    assert got["records"] == {"Item": [{"ItemID": "I7", "Name": "Seven"}, {"ItemID": "I8", "Name": "Eight"}]}
    assert got["records_sha256"] == sl.records_hash(got["records"])
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as e:
        r._read_work("t", uuid.uuid4(), data, "filled.xlsx")
    assert e.value.status_code == 422 and "another run" in e.value.detail
    with pytest.raises(HTTPException) as e:
        r._template_work("t", rid, r.S4TemplateIn(sets=["Nope"]))
    assert e.value.status_code == 422


def test_template_routes_need_export_and_are_typed():
    from api.main import app
    from fastapi.routing import APIRoute
    want = {"/api/v1/migration/runs/{run_id}/s4-load/template", "/api/v1/migration/runs/{run_id}/s4-load/template/read"}
    found = {}
    for rt in app.routes:
        if isinstance(rt, APIRoute) and rt.path in want:
            found[rt.path] = rt
    assert set(found) == want
    assert found["/api/v1/migration/runs/{run_id}/s4-load/template/read"].response_model is not None


# ── P2.4: the Migrate Your Data file route for an S/4HANA Cloud target ──

def test_cockpit_template_route_serves_an_s4_cloud_target_without_connecting(monkeypatch):
    """S/4HANA Cloud's Migrate Your Data templates are the Migration Cockpit's own XML templates; the Cockpit template
    routes take them as they are and never connect to the target (P2.4 builds no remote staging writer)."""
    from api.services.migration import cockpit_templates as ct
    from tests.test_cockpit_templates import _route, template
    work, opened, rid = _route(monkeypatch, "QAS")
    data, summary = work("t", rid, None, (template(), "migrate_your_data.xml"))
    assert opened == [] and list(summary["sheets"]) == ["Personal Data"]
    out, ext = ct.to_cockpit(data, template(), "migrate_your_data.xml")
    assert ext == "xml" and b"Personal Data" in out
