"""Slices P2.1 and P2.2: the S/4HANA Cloud load catalogue from V2 and V4 $metadata (sap/s4_catalogue.py) and the
target rules generated from it (sap/s4_target_rules.py), stored and dry-run through the shared target-rule routes.
The fixtures are synthetic documents in the shape SAP publishes; no tenant is called."""
from __future__ import annotations

import asyncio
import uuid
from pathlib import Path

import httpx
import pytest

from sap import s4_catalogue as s4c
from sap import s4_target_rules as s4t
from sap.sf_target_rules import dry_run

FIX = Path(__file__).parent / "fixtures" / "s4_cloud"
V4 = (FIX / "v4_item.xml").read_text()
V2 = (FIX / "v2_partner.xml").read_text()
DOCS = [{"service": "ZAPI_TEST_ITEM", "scenario": "SAP_COM_TEST1", "edmx": V4},
        {"service": "ZAPI_TEST_PARTNER_SRV", "scenario": "SAP_COM_TEST2", "edmx": V2}]


def _prop(cat: dict, typ: str, prop: str) -> dict:
    return cat["types"][typ]["properties"][prop]


def test_v4_sets_and_properties_from_the_capabilities_core_and_common_vocabularies():
    cat = s4c.catalogue(V4)
    assert cat["version"] == "4.0"
    item = cat["sets"]["Item"]
    assert (item["creatable"], item["updatable"], item["deletable"]) == (True, True, False)
    assert item["required"] == ["Name"] and item["not_insertable"] == ["ItemUUID"]
    assert not cat["sets"]["ItemLog"]["creatable"] and not cat["sets"]["ItemLog"]["updatable"]
    assert _prop(cat, "ItemType", "CreatedAt")["computed"] and _prop(cat, "ItemType", "Origin")["immutable"]
    assert _prop(cat, "ItemType", "Region")["field_control"] == "mandatory"
    assert _prop(cat, "ItemType", "Note")["field_control"] == "dynamic"
    assert _prop(cat, "ItemType", "Category")["value_list"] == {"collection": "CategoryVH", "property": "CategoryCode",
                                                                "fixed": True}
    assert _prop(cat, "ItemType", "Status")["enum"] == ["Draft", "Released"]
    amount, rate = _prop(cat, "ItemType", "Amount"), _prop(cat, "ItemType", "Rate")
    assert (amount["precision"], amount["scale"], rate["scale"]) == (7, 2, "floating")
    assert _prop(cat, "ItemType", "Note")["max_length"] is None  # MaxLength="max"
    assert cat["types"]["ItemType"]["navigations"] == {"_Logs": "ItemLogType"}
    assert cat["types"]["ItemType"]["many"] == ["_Logs"]


def test_v4_loadability_per_property():
    load = s4c.loadability(s4c.catalogue(V4), "Item")
    assert load["ItemID"] == {"creatable": True, "updatable": False, "required": True}  # a key: insert only
    assert load["Name"]["required"] and load["Region"]["required"] and not load["Category"]["required"]
    assert load["CreatedAt"] == {"creatable": False, "updatable": False, "required": False}  # Core.Computed
    assert load["ItemUUID"] == {"creatable": False, "updatable": False, "required": False}  # NonInsertable+NonUpdatable
    assert load["Origin"] == {"creatable": True, "updatable": False, "required": False}  # Core.Immutable


def test_v2_sets_and_properties_from_the_sap_annotations():
    cat = s4c.catalogue(V2)
    assert cat["version"] == "2.0"
    assert (cat["sets"]["Partner"]["deletable"], cat["sets"]["PartnerRole"]["updatable"]) == (False, False)
    created = _prop(cat, "PartnerType", "CreatedBy")
    assert (created["sap_creatable"], created["sap_updatable"]) == (False, False)
    assert _prop(cat, "PartnerType", "Street")["field_control"] == "dynamic"  # sap:field-control is a path
    assert _prop(cat, "PartnerType", "Grouping")["value_list"] == {"collection": "GroupingVH", "property": "Code",
                                                                   "fixed": False}
    assert _prop(cat, "PartnerType", "Country")["value_list"]["fixed"]  # sap:value-list="fixed-values"
    assert _prop(cat, "PartnerType", "BirthDate")["display_format"] == "Date"
    assert cat["types"]["PartnerType"]["navigations"] == {"to_Role": "PartnerRoleType"}
    load = s4c.loadability(cat, "Partner")
    assert load["LegacyId"] == {"creatable": True, "updatable": False, "required": False}
    assert not load["CreatedBy"]["creatable"]


def test_a_document_that_is_not_metadata_or_carries_entities_has_no_sets():
    assert s4c.catalogue("not xml")["sets"] == {}
    assert s4c.catalogue('<!DOCTYPE x [<!ENTITY a "a">]><x>&a;</x>')["sets"] == {}  # defusedxml refuses it


def test_merge_keeps_services_apart_and_names_a_set_two_services_expose():
    cat = s4c.merge(DOCS + [{"service": "ZAPI_TEST_ZZ", "scenario": None, "edmx": V2}])
    assert cat["sets"]["Item"]["type"] == "ZAPI_TEST_ITEM:ItemType"
    assert cat["sets"]["Partner"]["scenario"] == "SAP_COM_TEST2"
    assert cat["services"]["ZAPI_TEST_ITEM"] == {"scenario": "SAP_COM_TEST1", "version": "4.0", "sets": 3}
    assert "Partner: in ZAPI_TEST_PARTNER_SRV and ZAPI_TEST_ZZ" in cat["conflicts"]
    assert any(g.startswith("set Partner:") for g in s4t.generate(cat)["gaps"])


def test_rules_per_family_and_no_sf_only_family():
    got = s4t.generate(s4c.merge(DOCS))
    by = {(r["family"], r["field"]) for r in got["rules"]}
    for want in [("required", "Item.ItemID"), ("required", "Item.Name"), ("required", "Item.Region"),
                 ("max_length", "Item.Name"), ("type", "Item.Amount"), ("type", "Item.Rate"),
                 ("type", "Item.ValidFrom"), ("type", "Item.StartTime"), ("enum", "Item.Status"),
                 ("value_list", "Item.Category"), ("read_only", "Item.CreatedAt"), ("read_only", "Item.ItemUUID"),
                 ("key_unique", "Item.ItemID"), ("type", "Partner.BirthDate"), ("type", "Partner.OpenTime"),
                 ("read_only", "Partner.CreatedBy"), ("value_list", "Partner.Grouping"),
                 ("key_unique", "PartnerRole.Partner")]:
        assert want in by, want
    assert not any(r["set"] in ("ItemLog", "CategoryVH") for r in got["rules"])  # sets that take no write
    assert ("required", "Item.Category") not in by and ("read_only", "Item.Origin") not in by
    assert not any(r["field"] == "Item.Attachment" for r in got["rules"])  # Edm.Binary is a file
    assert {r["family"] for r in got["rules"]} <= set(s4t.FAMILIES)
    assert all(r["rule_authority"] == "target_odata" and r["id"].startswith("S4T-") for r in got["rules"])
    assert "field control Item.Note: dynamic (a path); mandatory or read-only per record is judged by the " \
           "destination only" in got["gaps"]
    assert any(g.startswith("value_list Partner.Country") for g in got["gaps"])
    assert s4t.value_lists(got["rules"]) == ["CategoryVH.CategoryCode", "GroupingVH.Code"]


def test_dry_run_fails_each_family_and_passes_a_clean_record():
    cat = s4c.merge(DOCS)
    rules = s4t.generate(cat)["rules"]
    good = {"ItemID": "I1", "Name": "n", "Region": "R1", "Category": "C1", "Amount": "12345.67", "Rate": "1.5e3",
            "ValidFrom": "2027-01-01", "StartTime": "08:30:00", "Status": "Draft"}
    bad = {"ItemID": "I2", "Region": "R1", "Category": "C9", "Amount": "123456.7", "ValidFrom": "2027-13-01",
           "StartTime": "25:00", "Status": "Open", "CreatedAt": "2027-01-01T00:00:00Z", "Origin": "ABCD"}
    values = {"codes": {"CategoryVH.CategoryCode": {"rows": [{"code": "C1", "start": None, "end": None,
                                                             "status": None}], "attrs": []}}}
    out = dry_run(cat, rules, {"Item": [("good", good), ("bad", bad)]}, values)
    assert "good" not in out["records"]["Item"]
    fams = {f["family"] for f in out["records"]["Item"]["bad"]}
    assert fams == {"required", "type", "enum", "value_list", "read_only", "max_length"}
    assert all(f["rule"] != "S4T-REQ-Item-ItemID" for f in out["records"]["Item"]["bad"])
    dup = dry_run(cat, rules, {"Item": [("a", good), ("b", good)]}, values)["records"]["Item"]
    assert [f["family"] for f in dup["a"]] == ["key_unique"]
    v2 = dry_run(cat, rules, {"Partner": [("p", {"Partner": "P1", "BirthDate": "/Date(0)/", "OpenTime": "PT8H30M"})]})
    assert v2["records"] == {}
    # no values read: the value list rule says so instead of passing
    none = dry_run(cat, rules, {"Item": [("good", good)]})
    assert none["not_run"]["S4T-VL-Item-Category"] == "CategoryVH.CategoryCode not read from the destination"


class _Result(list):
    def first(self):
        return self[0] if self else None

    def fetchall(self):
        return list(self)


class _Db:
    """Answers the routes' statements for one S/4HANA Cloud system; documents and rules written are kept."""

    def __init__(self, system_type: str = "s4hana_cloud"):
        self.system_type = system_type
        self.docs: dict[str, tuple] = {}
        self.stored: list[dict] = []

    async def run_sync(self, fn):
        return fn(None)

    async def execute(self, stmt, params=None):
        sql = str(stmt)
        if "system_type FROM sap_systems" in sql:
            return _Result([(self.system_type,)])
        if sql.startswith("SELECT 1 FROM sap_systems"):
            return _Result([(1,)])
        if sql.startswith("INSERT INTO s4_service_documents"):
            old = self.docs.get(params["service"])
            self.docs[params["service"]] = (params["service"], params["scenario"], params["path"],
                                            params["edmx"] or (old[3] if old else None),
                                            params["h"] or (old[4] if old else None), params["at"])
        if sql.startswith("DELETE FROM s4_service_documents"):
            self.docs.pop(params["service"], None)
        if sql.startswith("SELECT service, scenario"):
            return _Result([self.docs[k] for k in sorted(self.docs)])
        if sql.startswith("DELETE FROM sf_target_rules"):
            self.stored = []
        if sql.startswith("INSERT INTO sf_target_rules"):
            self.stored.append(params)
        if sql.startswith("SELECT set_name, rules"):
            return _Result([(p["n"], p["r"], p["h"], p["p"], p["g"], None) for p in self.stored])
        return _Result()

    def fetchall(self):
        return []

    async def commit(self):
        return None


@pytest.fixture
def route(monkeypatch):
    from api.routes import sf_target_rules as r

    async def _audit(*_a, **_k):
        return None
    monkeypatch.setattr(r, "write_audit", _audit)
    return r


def test_routes_store_documents_generate_and_dry_run(route):
    from api.deps import Tenant
    from fastapi import HTTPException
    db, tenant, sid = _Db(), Tenant(uuid.uuid4(), "T", []), str(uuid.uuid4())
    run = asyncio.run
    for d in DOCS:
        out = run(route.put_service_document(sid, d["service"], route.ServiceDocumentBody(
            scenario=d["scenario"], edmx=d["edmx"]), None, db, tenant, "admin"))
        assert out["sets"] > 0 and out["metadata_hash"]
    listed = run(route.list_service_documents(sid, db, tenant, "admin"))
    assert [(d["service"], d["version"], d["loadable_sets"]) for d in listed] == [
        ("ZAPI_TEST_ITEM", "4.0", 1), ("ZAPI_TEST_PARTNER_SRV", "2.0", 2)]
    cat = run(route.get_s4_catalogue(sid, "Item", db, tenant, "admin"))
    assert cat["sets"]["ItemLog"]["creatable"] is False and cat["properties"]["Origin"]["updatable"] is False
    gen = run(route.generate_target_rules(sid, route.TargetRulesBody(), None, db, tenant, "admin"))
    assert gen["metadata_hash"].startswith("odata:")
    assert gen["summary"]["by_module"].keys() == {"ZAPI_TEST_ITEM", "ZAPI_TEST_PARTNER_SRV"}
    assert {p["n"] for p in db.stored} == {"Item", "Partner", "PartnerRole"}
    got = run(route.dry_run_target_rules(sid, route.DryRunBody(records={"Item": [{"ItemID": "I1", "Name": "n",
                                                                                  "Region": "R", "Status": "X"}]}),
                                         db, tenant, "admin"))
    assert [f["family"] for f in got["records"]["Item"]["ItemID=I1"]] == ["enum"] and "stale" not in got
    # a new document makes the stored rules stale
    run(route.put_service_document(sid, "ZAPI_TEST_ITEM", route.ServiceDocumentBody(
        edmx=V4.replace('MaxLength="40"', 'MaxLength="41"')), None, db, tenant, "admin"))
    again = run(route.dry_run_target_rules(sid, route.DryRunBody(records={"Item": [{"ItemID": "I1"}]}), db, tenant,
                                           "admin"))
    assert "stale" in again
    run(route.delete_service_document(sid, "ZAPI_TEST_ITEM", None, db, tenant, "admin"))
    assert list(db.docs) == ["ZAPI_TEST_PARTNER_SRV"]
    with pytest.raises(HTTPException) as e:
        run(route.put_service_document(sid, "X", route.ServiceDocumentBody(edmx="<x/>"), None, db, tenant, "admin"))
    assert e.value.status_code == 422
    with pytest.raises(HTTPException) as e:
        run(route.list_service_documents(sid, _Db("successfactors"), tenant, "admin"))
    assert e.value.status_code == 422


def test_no_documents_is_a_conflict_and_a_path_names_no_host(route):
    from api.deps import Tenant
    from fastapi import HTTPException
    from pydantic import ValidationError
    with pytest.raises(HTTPException) as e:
        asyncio.run(route.generate_target_rules(str(uuid.uuid4()), route.TargetRulesBody(), None, _Db(),
                                                Tenant(uuid.uuid4(), "T", []), "admin"))
    assert e.value.status_code == 409
    route.ServiceDocumentBody(service_path="/sap/opu/odata4/sap/zapi_test/srvd_a2x/sap/item/0001")
    for bad in ("//evil.example/x", "https://evil.example/sap/opu/odata/x", "/sap/opu/odata/../../x"):
        with pytest.raises(ValidationError):
            route.ServiceDocumentBody(service_path=bad)


class _Session:
    def __init__(self, rows):
        self.rows, self.writes = rows, []

    def execute(self, stmt, params=None):
        if str(stmt).startswith("INSERT"):
            self.writes.append(params)
        return _Result(self.rows)

    def commit(self):
        return None


class _Conn:
    def service_metadata(self, path):
        if "broken" in path:
            raise RuntimeError("HTTP 403")
        return V4


def test_refresh_reads_each_registered_service_and_keeps_an_unchanged_one():
    from api.services import s4_service_documents as s4d
    rows = [("A", "S1", "/sap/opu/odata4/sap/a", None, None, None),
            ("B", "S1", "/sap/opu/odata4/sap/b", V4, s4d.digest(V4), None),
            ("C", None, "/sap/opu/odata4/sap/broken", None, None, None), ("D", None, None, V2, "h", None)]
    sess = _Session(rows)
    got = s4d.refresh(sess, uuid.uuid4(), uuid.uuid4(), _Conn())
    assert got == {"A": "updated", "B": "unchanged", "C": "failed: HTTP 403", "D": "no service path"}
    assert [w["service"] for w in sess.writes] == ["A"] and sess.writes[0]["h"] == s4d.digest(V4)


def test_connector_reads_a_service_metadata_as_xml():
    from sap.s4hana_cloud import S4HanaCloudConnector
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen.update(url=str(req.url), accept=req.headers["accept"], method=req.method)
        return httpx.Response(200, text=V4)
    conn = S4HanaCloudConnector()
    conn._client = httpx.Client(base_url="https://s4.example", transport=httpx.MockTransport(handler))
    assert conn.service_metadata("/sap/opu/odata4/sap/zapi_test/srvd_a2x/sap/item/0001/") == V4
    assert seen == {"url": "https://s4.example/sap/opu/odata4/sap/zapi_test/srvd_a2x/sap/item/0001/$metadata",
                    "accept": "application/xml", "method": "GET"}
