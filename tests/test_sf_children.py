"""Composite MDF children, one-to-many navigation lists and file properties of an SF tenant (sap/sf_children.py,
the raw readers in api/services/connectivity_manager.py), from a small handwritten $metadata. No system is
contacted and no tenant's names are used."""
import io
from types import SimpleNamespace

import httpx
import pandas as pd

from api.services.connectivity_manager import ConnectivityManager
from checks.frames import ParquetTable, TableFrames
from checks.runner import run_rule
from sap.base import SAPConnectorError
from sap.ddic import get_dictionary
from sap.sf_children import PARENT_KEY, child_rows, links
from sap.sf_tables import generate, raw_aliases, rules, with_tables
from sap.successfactors import SuccessFactorsConnector, catalogue

EDMX = """<?xml version="1.0" encoding="utf-8"?>
<edmx:Edmx Version="1.0" xmlns:edmx="http://schemas.microsoft.com/ado/2007/06/edmx">
<edmx:DataServices><Schema Namespace="SFOData" xmlns="http://schemas.microsoft.com/ado/2008/09/edm"
  xmlns:sap="http://www.successfactors.com/edm/sap">
<EntityType Name="cust_box"><Key><PropertyRef Name="externalCode"/></Key>
  <Property Name="externalCode" Type="Edm.String"/><Property Name="cust_scan" Type="Edm.Binary"/>
  <NavigationProperty Name="cust_items" Relationship="SFOData.items_of_box" FromRole="box" ToRole="item"/>
  <NavigationProperty Name="cust_notes" Relationship="SFOData.notes_of_box" FromRole="box" ToRole="note"/>
  <NavigationProperty Name="cust_tags" Relationship="SFOData.tags_of_box" FromRole="box" ToRole="tag"/>
</EntityType>
<EntityType Name="cust_item"><Key><PropertyRef Name="cust_box_externalCode"/><PropertyRef Name="externalCode"/></Key>
  <Property Name="cust_box_externalCode" Type="Edm.String"/><Property Name="externalCode" Type="Edm.String"/>
  <Property Name="cust_size" Type="Edm.String"/></EntityType>
<EntityType Name="Note"><Key><PropertyRef Name="noteId"/></Key>
  <Property Name="noteId" Type="Edm.String"/><Property Name="text" Type="Edm.String"/></EntityType>
<EntityType Name="Tag"><Key><PropertyRef Name="tagId"/></Key><Property Name="tagId" Type="Edm.String"/></EntityType>
<EntityType Name="Order"><Key><PropertyRef Name="orderId"/></Key><Property Name="orderId" Type="Edm.String"/>
  <NavigationProperty Name="lines" Relationship="SFOData.lines_of_order" FromRole="order" ToRole="line"/>
  <NavigationProperty Name="codeNav" Relationship="SFOData.order_code" FromRole="order" ToRole="code"/>
</EntityType>
<EntityType Name="OrderLine"><Key><PropertyRef Name="lineId"/></Key>
  <Property Name="lineId" Type="Edm.String"/><Property Name="orderId" Type="Edm.String"/></EntityType>
<Association Name="items_of_box"><End Role="box" Type="SFOData.cust_box" Multiplicity="1"/>
  <End Role="item" Type="SFOData.cust_item" Multiplicity="*"/></Association>
<Association Name="notes_of_box"><End Role="box" Type="SFOData.cust_box" Multiplicity="1"/>
  <End Role="note" Type="SFOData.Note" Multiplicity="*"/></Association>
<Association Name="tags_of_box"><End Role="box" Type="SFOData.cust_box" Multiplicity="1"/>
  <End Role="tag" Type="SFOData.Tag" Multiplicity="*"/></Association>
<Association Name="lines_of_order"><End Role="order" Type="SFOData.Order" Multiplicity="1"/>
  <End Role="line" Type="SFOData.OrderLine" Multiplicity="*"/></Association>
<Association Name="order_code"><End Role="order" Type="SFOData.Order" Multiplicity="*"/>
  <End Role="code" Type="SFOData.Tag" Multiplicity="*"/></Association>
<EntityContainer Name="EC">
  <EntitySet Name="cust_box" EntityType="SFOData.cust_box"/><EntitySet Name="cust_item" EntityType="SFOData.cust_item"/>
  <EntitySet Name="Note" EntityType="SFOData.Note"/><EntitySet Name="Tag" EntityType="SFOData.Tag"/>
  <EntitySet Name="Order" EntityType="SFOData.Order"/><EntitySet Name="OrderLine" EntityType="SFOData.OrderLine"/>
</EntityContainer></Schema></edmx:DataServices></edmx:Edmx>"""

CAT = catalogue(EDMX)
D = get_dictionary("s4hana")


def test_one_to_many_navigations_are_classified_from_the_metadata():
    got = {(lk["parent"], lk["navigation"]): (lk["link"], lk["child"], lk["columns"]) for lk in links(CAT)}
    assert got == {("cust_box", "cust_items"): ("composite", "cust_item", {"cust_box_externalCode": "externalCode"}),
                   ("cust_box", "cust_notes"): ("expand", "Note", {}),
                   ("cust_box", "cust_tags"): ("expand", "Tag", {}),
                   ("Order", "lines"): ("shared", "OrderLine", {"orderId": "orderId"})}
    # codeNav is many-to-many: a lookup, not a child list
    assert CAT["types"]["Order"]["many"] == ["lines"]


def test_composite_child_gets_a_parent_exists_rule_that_evaluates():
    defs = generate(CAT, {"cust_box", "cust_item", "Order", "OrderLine"}, D)
    assert defs["cust_item"]["parents"] == [{"property": "cust_box_externalCode", "navigation": "cust_items",
                                             "set": "cust_box", "key": "externalCode",
                                             "column": "cust_box.externalCode", "link": "composite"}]
    assert defs["OrderLine"]["parents"][0]["link"] == "shared"
    fk = next(r for r in rules(defs) if r["id"] == "SFG-FK-cust_item-cust_box_externalCode")
    frames = TableFrames({"cust_box": pd.DataFrame({"cust_box.externalCode": ["B1"]}),
                          "cust_item": pd.DataFrame({"cust_item.cust_box_externalCode": ["B1", "B9"],
                                                     "cust_item.externalCode": ["1", "2"]})},
                         with_tables(D, defs))
    _, res = run_rule(fk, frames)
    assert res is not None and not res.error and (res.affected_count, res.total_count) == (1, 2)


def test_raw_table_is_also_its_generated_table_eager_and_lazy():
    defs = generate(CAT, {"cust_box", "cust_item"}, D)
    d = with_tables(D, defs)
    raw = pd.DataFrame({"SFRAW_cust_item.externalCode": ["1"], "SFRAW_cust_item.cust_box_externalCode": ["B1"],
                        "__raw_key__": ["k"]})
    buf = io.BytesIO()
    raw.to_parquet(buf, index=False)
    for f in (raw, ParquetTable(buf.getvalue())):
        out = raw_aliases({"SFRAW_cust_item": f, "SFRAW_Unknown": raw}, d)
        assert list(out) == ["cust_item"]  # only sets with a generated table
        assert set(out["cust_item"].columns) == {"cust_item.externalCode", "cust_item.cust_box_externalCode",
                                                 "__raw_key__"}
        assert list(out["cust_item"]["cust_item.externalCode"]) == ["1"]
    assert raw_aliases({"SFRAW_cust_item": raw, "cust_item": raw}, d) == {}  # its own frame wins


def _connector(pages: dict):
    """An SF connector answering GETs from ``pages`` keyed by (path, $expand or None); a missing key is a 403."""
    calls = []

    def get(method, url, params=None, **kw):
        key = (url, (params or {}).get("$expand"))
        calls.append(key)
        if key not in pages:
            req = httpx.Request("GET", "https://sf.example" + url)
            resp = httpx.Response(403, request=req, text="[COE0020] no permission")
            raise SAPConnectorError("HTTP 403 [COE0020] no permission") from httpx.HTTPStatusError(
                "403", request=req, response=resp)
        return SimpleNamespace(json=lambda: {"d": {"results": [dict(r) for r in pages[key]]}}, headers={})

    conn = SuccessFactorsConnector()
    conn._client, conn._ensure_connected, conn._request_with_retry = httpx.Client(), lambda: None, get
    conn.metadata = lambda entity=None: EDMX
    return conn, calls


def _manager():
    mgr = ConnectivityManager.__new__(ConnectivityManager)
    mgr.tenant_id, mgr.session, mgr._sf_edmx = "t1", None, EDMX
    return mgr


def test_every_set_keeps_files_as_metadata_lists_dropped_columns_and_links_composites():
    conn, _ = _connector({
        ("/odata/v2/cust_box", None): [{"externalCode": "B1", "cust_scan": "QUFBQQ==", "cust_tags": {"__deferred": {}},
                                        "cust_shape": {"x": 1}}],
        ("/odata/v2/cust_item", None): [{"cust_box_externalCode": "B1", "externalCode": "1"}]})
    mgr, frames = _manager(), {}
    mgr._sf_family = lambda connector, prefix: ["cust_box", "cust_item"]
    cov = {c["table"]: c for c in mgr._sf_every_entity_set(conn, set(), frames)}
    box = frames["cust_box"]
    assert "cust_box.cust_scan" not in box.columns and list(box["cust_box.cust_scan@bytes"]) == [4]
    assert cov["cust_box"]["files"] == {"cust_scan": "metadata_only"}
    assert cov["cust_box"]["dropped_columns"] == ["cust_shape"]  # a deferred navigation is a link, not a loss
    assert list(frames["cust_item"][PARENT_KEY]) == ["externalCode=B1"]
    assert cov["cust_item"]["parents"] == [{"set": "cust_box", "navigation": "cust_items", "link": "composite",
                                            "columns": {"cust_box_externalCode": "externalCode"}}]


def test_file_content_goes_to_storage_only_with_the_system_setting():
    conn, _ = _connector({("/odata/v2/cust_box", None): [{"externalCode": "B1", "cust_scan": "QUFB"}]})
    mgr, frames, stored = _manager(), {}, {}
    mgr._sf_family = lambda connector, prefix: ["cust_box"]
    mgr.sf_file_content = True
    import api.services.connectivity_manager as cm
    put, cm._put_blob = cm._put_blob, stored.__setitem__
    try:
        cov = mgr._sf_every_entity_set(conn, set(), frames)
    finally:
        cm._put_blob = put
    ref = frames["cust_box"]["cust_box.cust_scan@ref"].iloc[0]
    assert ref.startswith("sf-files/t1/cust_box/") and stored[ref] == b"QUFB"
    assert cov[0]["files"] == {"cust_scan": "spooled"}
    assert "cust_box.cust_scan" not in frames["cust_box"].columns  # content never sits in a frame


def test_expand_children_land_with_the_parent_key_and_a_refusal_is_a_coverage_line():
    conn, calls = _connector({
        ("/odata/v2/cust_box", "cust_notes"): [
            {"externalCode": "B1", "cust_notes": {"results": [{"__metadata": {}, "noteId": "n1", "text": "a"},
                                                              {"noteId": "n2", "text": "b"}]}},
            {"externalCode": "B2", "cust_notes": {"results": []}}]})
    mgr, frames = _manager(), {}
    cov = {c["table"]: c for c in mgr._sf_children(conn, [{"table": "cust_box", "entity": "cust_box", "rows": 2}],
                                                    frames)}
    # both navigations asked together, refused (cust_tags), then one by one
    assert calls == [("/odata/v2/cust_box", "cust_notes,cust_tags"), ("/odata/v2/cust_box", "cust_notes"),
                     ("/odata/v2/cust_box", "cust_tags")]
    notes = frames["cust_box__cust_notes"]
    assert list(notes["cust_box__cust_notes.cust_box_externalCode"]) == ["B1", "B1"]
    assert list(notes[PARENT_KEY]) == ["externalCode=B1", "externalCode=B1"]
    assert cov["cust_box__cust_notes"]["rows"] == 2 and cov["cust_box__cust_notes"]["child"] == "Note"
    assert (cov["cust_box__cust_tags"]["status"], cov["cust_box__cust_tags"]["coe"]) == ("not_permitted", "COE0020")


def test_child_rows_keep_file_size_not_content():
    lk = {"parent_type": "P", "parent_keys": ["id"], "navigation": "files"}
    rows, dropped = child_rows([{"id": "1", "files": {"results": [{"name": "a", "body": "QUFB", "x": [1]}]}}], lk,
                               {"body"})
    assert rows == [{"name": "a", "body@bytes": 3, "P_id": "1", PARENT_KEY: "id=1"}] and dropped == {"x"}


def test_expand_pass_skips_excluded_links_and_resumes_staged_ones():
    conn, calls = _connector({})
    mgr, frames = _manager(), {}
    mgr.sf_overrides = SimpleNamespace(excluded_sets=frozenset({"cust_box__cust_tags"}))
    staged = {"cust_box__cust_notes": {"table": "cust_box__cust_notes", "status": "live", "rows": 2}}
    cov = {c["table"]: c for c in mgr._sf_children(conn, [{"table": "cust_box", "entity": "cust_box", "rows": 2}],
                                                    frames, sink=lambda *a: None, skip=staged)}
    assert calls == []  # nothing left to ask SF
    assert cov["cust_box__cust_tags"]["status"] == "excluded"
    assert cov["cust_box__cust_notes"]["resumed"] and cov["cust_box__cust_notes"]["rows"] == 2
