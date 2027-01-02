"""Slice P2.3: the S/4HANA Cloud OData loader (sap/s4_load.py) and its routes (api/routes/s4_load.py). Every call
goes to an httpx MockTransport fake of a destination built from the synthetic documents of test_s4_catalogue; no
tenant is contacted."""
from __future__ import annotations

import asyncio
import email
import email.policy
import json
import uuid
from pathlib import Path

import httpx
import pytest

from sap import s4_catalogue as s4c
from sap import s4_load as sl
from sap import s4_target_rules as s4t
from sap.s4hana_cloud import S4HanaCloudConnector

FIX = Path(__file__).parent / "fixtures" / "s4_cloud"
V4, V2 = (FIX / "v4_item.xml").read_text(), (FIX / "v2_partner.xml").read_text()
P4, P2 = "/sap/opu/odata4/sap/zapi_test_item/0001", "/sap/opu/odata/sap/ZAPI_TEST_PARTNER_SRV"
DOCS = [{"service": "ZAPI_TEST_ITEM", "scenario": "S1", "service_path": P4, "edmx": V4},
        {"service": "ZAPI_TEST_PARTNER_SRV", "scenario": "S2", "service_path": P2, "edmx": V2}]
CAT = s4c.merge(DOCS)
PATHS = sl.service_paths(DOCS)
RULES = s4t.generate(CAT)["rules"]


class Fake:
    """A destination: Item('I1') and Partner('P1') exist, a CSRF token is handed out, and a $batch change set with a
    record named FAIL is refused. Keeps every request."""

    def __init__(self, token_required_once: bool = False, drop_batch: bool = False):
        self.seen: list[httpx.Request] = []
        self.batches: list[tuple[str, bytes]] = []
        self.required_once, self.drop = token_required_once, drop_batch
        self.tokens = 0

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.seen.append(req)
        path = req.url.path
        if req.headers.get("x-csrf-token") == "Fetch":
            self.tokens += 1
            return httpx.Response(200, headers={"x-csrf-token": f"tok{self.tokens}"}, json={})
        if path.endswith("$batch"):
            if self.drop:
                raise httpx.ReadTimeout("timed out", request=req)
            if self.required_once:
                self.required_once = False
                return httpx.Response(403, headers={"x-csrf-token": "Required"})
            assert req.headers["x-csrf-token"].startswith("tok")
            self.batches.append((req.headers["content-type"], req.content))
            return self._batch(req)
        if path.endswith("/CategoryVH"):
            return httpx.Response(200, json={"value": [{"CategoryCode": "A"}, {"CategoryCode": "B"}]})
        if path.endswith("Item('I1')"):
            return httpx.Response(200, headers={"etag": 'W/"1"'}, json={"ItemID": "I1", "Name": "old"})
        if path.endswith("Partner('P1')"):
            return httpx.Response(200, json={"d": {"__metadata": {"etag": 'W/"p1"'}, "Partner": "P1"}})
        return httpx.Response(404, json={"error": {"code": "404", "message": "not found"}})

    def _batch(self, req: httpx.Request) -> httpx.Response:
        if req.headers["content-type"] == "application/json":
            out, failed = [], set()
            reqs = json.loads(req.content)["requests"]
            for r in reqs:
                if "FAIL" in json.dumps(r["body"]):
                    failed.add(r["atomicityGroup"])
            for r in reqs:
                bad = r["atomicityGroup"] in failed
                out.append({"id": r["id"], "status": 400 if "FAIL" in json.dumps(r["body"]) else (424 if bad else 201),
                            "body": {"error": {"message": "Name FAIL is refused"}} if bad else r["body"]})
            return httpx.Response(200, json={"responses": out})
        msg = email.message_from_bytes(f"Content-Type: {req.headers['content-type']}\r\n\r\n".encode() + req.content,
                                       policy=email.policy.HTTP)
        parts = []
        for cs in msg.get_payload():
            ops = [p.get_payload(decode=True).decode() for p in cs.get_payload()]
            if any("FAIL" in o for o in ops):
                err = json.dumps({"error": {"code": "X", "message": {"value": "Name FAIL is refused"},
                                            "innererror": {"errordetails": [{"message": "check the name"}]}}})
                parts.append("Content-Type: application/http\r\n\r\nHTTP/1.1 400 Bad Request\r\n"
                             f"Content-Type: application/json\r\n\r\n{err}")
                continue
            inner = []
            for o in ops:
                line = o.split("\r\n", 1)[0]
                body = o.split("\r\n\r\n", 1)[1]
                code = "201 Created" if line.startswith("POST") else "204 No Content"
                inner.append("--cs\r\nContent-Type: application/http\r\n\r\n"
                             f"HTTP/1.1 {code}\r\nContent-Type: application/json\r\n\r\n"
                             + (body if code.startswith("201") else ""))
            parts.append("Content-Type: multipart/mixed; boundary=cs\r\n\r\n" + "\r\n".join(inner) + "\r\n--cs--")
        raw = "".join(f"--rb\r\n{p}\r\n" for p in parts) + "--rb--\r\n"
        return httpx.Response(202, headers={"content-type": "multipart/mixed; boundary=rb"}, content=raw.encode())


def _conn(fake: Fake) -> S4HanaCloudConnector:
    c = S4HanaCloudConnector()
    c._client = httpx.Client(base_url="https://s4.example", transport=httpx.MockTransport(fake))
    return c


ITEMS = [{"ItemID": "I1", "Name": "renamed", "Origin": "X", "CreatedAt": "2020-01-01T00:00:00Z"},
         {"ItemID": "I2", "Name": "new", "Region": "R", "Origin": "Y"},
         {"ItemID": "I3", "Name": "FAIL", "Region": "R"}]


def test_key_read_decides_create_or_update_and_only_loadable_properties_are_sent():
    fake = Fake()
    got = sl.load(_conn(fake), CAT, PATHS, {"Item": ITEMS})
    by = {r["key"]: r for r in got["records"]}
    assert (by["ItemID=I1"]["op"], by["ItemID=I1"]["status"]) == ("update", "updated")
    assert (by["ItemID=I2"]["op"], by["ItemID=I2"]["status"]) == ("create", "created")
    assert by["ItemID=I2"]["target_key"] == "ItemID=I2"
    # the update does not send the immutable Origin or the computed CreatedAt, and says so
    assert "not sent (not updatable): CreatedAt, Origin" in by["ItemID=I1"]["message"]
    # one record per change set: I3's failure does not touch the others, and carries SAP's messages
    assert by["ItemID=I3"]["status"] == "failed" and by["ItemID=I3"]["http_code"] == 400
    assert "Name FAIL is refused; check the name" in by["ItemID=I3"]["message"]
    assert got["sets"]["Item"] == {"updated": 1, "created": 1, "failed": 1}
    ctype, body = fake.batches[0]
    text = body.decode()
    assert ctype.startswith("multipart/mixed; boundary=batch_")
    assert "PATCH Item('I1') HTTP/1.1" in text and "If-Match: W/\"1\"" in text and "POST Item HTTP/1.1" in text
    assert text.count("Content-ID:") == 3 and text.count("boundary=changeset_") == 3
    patch = text.split("PATCH Item('I1') HTTP/1.1")[1].split("--changeset")[0]
    assert '"Name": "renamed"' in patch and "Origin" not in patch and "CreatedAt" not in patch and "ItemID" not in patch


def test_a_change_set_fails_whole_and_each_record_says_so():
    got = sl.load(_conn(Fake()), CAT, PATHS, {"Item": ITEMS[1:]}, changeset_size=2)
    assert [r["status"] for r in got["records"]] == ["failed", "failed"]
    assert all("its change set failed, nothing of it applied" in r["message"] for r in got["records"])


def test_json_batch_fails_the_atomicity_group():
    fake = Fake()
    got = sl.load(_conn(fake), CAT, PATHS, {"Item": ITEMS}, changeset_size=2, fmt="json")
    reqs = json.loads(fake.batches[0][1])["requests"]
    assert [(r["method"], r["url"], r["atomicityGroup"]) for r in reqs] == [
        ("patch", "Item('I1')", "g1"), ("post", "Item", "g1"), ("post", "Item", "g2")]
    assert reqs[0]["headers"]["if-match"] == 'W/"1"'
    assert [r["status"] for r in got["records"]] == ["updated", "created", "failed"]


def test_v2_sends_merge_with_the_v2_etag_and_a_multipart_batch():
    fake = Fake()
    got = sl.load(_conn(fake), CAT, PATHS, {"Partner": [{"Partner": "P1", "Street": "S", "LegacyId": "L"},
                                                        {"Partner": "P2", "LegacyId": "L2", "CreatedBy": "me"}]},
                  fmt="json")  # a V2 service ignores json: always multipart
    text = fake.batches[0][1].decode()
    assert "MERGE Partner('P1') HTTP/1.1" in text and 'If-Match: W/"p1"' in text and "POST Partner HTTP/1.1" in text
    assert "LegacyId" not in text.split("MERGE")[1].split("--changeset")[0]  # sap:updatable="false"
    assert [r["status"] for r in got["records"]] == ["updated", "created"]
    assert "not sent (not insertable): CreatedBy" in got["records"][1]["message"]


def test_a_refused_csrf_token_is_fetched_once_more_and_a_lost_batch_is_in_doubt():
    fake = Fake(token_required_once=True)
    got = sl.load(_conn(fake), CAT, PATHS, {"Item": ITEMS[1:2]})
    assert got["records"][0]["status"] == "created" and fake.tokens == 2
    lost = Fake(drop_batch=True)
    got = sl.load(_conn(lost), CAT, PATHS, {"Item": ITEMS[1:2]})
    assert got["records"][0]["status"] == "in_doubt" and "read it back before resending" in got["records"][0]["message"]
    assert sum(1 for r in lost.seen if r.url.path.endswith("$batch")) == 1  # never sent twice


def test_a_set_that_takes_no_insert_and_a_blank_update_are_not_sent():
    fake = Fake()
    got = sl.load(_conn(fake), CAT, PATHS, {"PartnerRole": [{"Partner": "P9", "Role": "R"}],
                                            "Item": [{"ItemID": "I1", "Origin": "X"}]})
    by = {r["set"]: r for r in got["records"]}
    assert by["Item"]["status"] == "skipped" and "nothing updatable" in by["Item"]["message"]
    assert by["PartnerRole"]["status"] == "created"  # PartnerRole takes inserts (sap:updatable="false" only)


def test_key_predicates_per_version():
    assert sl.key_path(CAT, "ItemLog", {"ItemID": "A'B", "LogNo": 7}, "4.0") == "ItemLog(ItemID='A''B',LogNo=7)"
    assert sl._literal("2020-01-01", "Edm.DateTime", "2.0") == "datetime'2020-01-01T00:00:00'"
    assert sl._literal("x", "Edm.Guid", "2.0") == "guid'x'" and sl._literal("x", "Edm.Guid", "4.0") == "x"
    assert sl._literal("5", "Edm.Int64", "2.0") == "5L"


def test_value_lists_are_read_by_get_and_let_the_value_list_rule_run():
    fake = Fake()
    refs = sl.value_list_refs(RULES)
    assert refs == {"ZAPI_TEST_ITEM": ["CategoryVH.CategoryCode"], "ZAPI_TEST_PARTNER_SRV": ["GroupingVH.Code"]}
    missing = sl.read_value_lists(_conn(fake), CAT, PATHS, refs["ZAPI_TEST_PARTNER_SRV"], "ZAPI_TEST_PARTNER_SRV")
    assert missing == {"codes": {}, "errors": {
        "GroupingVH.Code": "GroupingVH is not a set of the stored document of ZAPI_TEST_PARTNER_SRV"}}
    assert not fake.seen  # a collection the document does not have is not guessed at
    got = sl.read_value_lists(_conn(fake), CAT, PATHS, refs["ZAPI_TEST_ITEM"], "ZAPI_TEST_ITEM")
    assert [r["code"] for r in got["codes"]["CategoryVH.CategoryCode"]["rows"]] == ["A", "B"]
    assert {r.method for r in fake.seen} == {"GET"}
    assert fake.seen[0].url.params["$select"] == "CategoryCode"
    # the stored shape: per service, with the document hash it was read against; an older one is left out
    stored = [("ZAPI_TEST_ITEM", "h1", json.dumps({"metadata_hash": "h1", "values": got})),
              ("ZAPI_TEST_PARTNER_SRV", "h2", json.dumps({"metadata_hash": "old", "values": {"codes": {"X.Y": {}}}}))]
    values = sl.merged_values(stored)
    assert list(values["codes"]) == ["CategoryVH.CategoryCode"]
    dry = sl.dry_run(CAT, RULES, {"Item": [{"ItemID": "I9", "Name": "n", "Region": "R", "Category": "Z"},
                                           {"ItemID": "I8", "Name": "n", "Region": "R", "Category": "A"}]}, values)
    assert [f["family"] for f in dry["records"]["Item"]["ItemID=I9"]] == ["value_list"]
    assert "ItemID=I8" not in dry["records"]["Item"] and "S4T-VL-Item-Category" not in dry["not_run"]
    assert dry["ok"] and "no test-run mode" in dry["test_run"]  # value_list is medium: a warning
    none = sl.dry_run(CAT, RULES, {"Item": [{"ItemID": "I9", "Name": "n", "Region": "R", "Category": "Z"}]}, None)
    assert "S4T-VL-Item-Category" in none["not_run"]


def test_dry_run_blocks_errors_unknown_sets_and_properties():
    got = sl.dry_run(CAT, RULES, {"Item": [{"ItemID": "I1"}], "Nope": [{}], "ItemLog": [{"ItemID": "x"}]}, None)
    assert not got["ok"] and got["sets"]["Item"]["errors"] == 1  # Name and Region are required
    assert got["sets"]["Nope"]["error"].endswith("not in the stored service documents")
    assert got["sets"]["ItemLog"]["error"].endswith("takes neither insert nor update")
    odd = sl.dry_run(CAT, RULES, {"Item": [{"ItemID": "I1", "Name": "n", "Region": "R", "Bogus": 1}]}, None)
    assert odd["sets"]["Item"]["unknown_properties"] == ["Bogus"] and not odd["ok"]


def test_reconcile_reads_back_by_the_target_key():
    fake = Fake()
    loaded = {("Item", "ItemID=I1"): {"op": "update", "status": "updated", "target_key": "ItemID=I1"},
              ("Item", "ItemID=I2"): {"op": "create", "status": "created", "target_key": "ItemID=I2"},
              ("Item", "ItemID=I3"): {"op": "create", "status": "failed", "target_key": None}}
    got = sl.reconcile(_conn(fake), CAT, PATHS, {"Item": ITEMS}, loaded)
    rows = {r["record_key"]: r for r in got["records"]}
    assert rows["ItemID=I1"]["found"] and rows["ItemID=I1"]["diff_fields"] == ["Name"]  # the fake keeps "old"
    assert rows["ItemID=I2"]["found"] is False and rows["ItemID=I3"]["found"] is None
    assert got["summary"]["kind"] == "odata" and got["summary"]["missing"] == 1
    assert {r.method for r in fake.seen} == {"GET"}


def test_connector_send_is_never_retried():
    calls = []

    def handler(req):
        calls.append(req)
        return httpx.Response(503)
    c = S4HanaCloudConnector()
    c._client = httpx.Client(base_url="https://s4.example", transport=httpx.MockTransport(handler))
    assert c.send("POST", "/x/$batch", content=b"").status_code == 503 and len(calls) == 1


# ── routes: the guards ───────────────────────────────────────────────────────


class _Approval:
    def __init__(self, wb):
        self.workbook = wb


class _Wb:
    def __init__(self, **kw):
        self.kw = kw

    def model_dump(self):
        return self.kw


class _Db:
    async def execute(self, *a, **k):
        return None

    async def commit(self):
        return None


@pytest.fixture
def live(monkeypatch):
    from api.config import settings
    from api.routes import s4_load as r
    monkeypatch.setattr(settings, "live_writeback_enabled", True)
    monkeypatch.setattr(r, "_set_rls", lambda *a: asyncio.sleep(0))
    monkeypatch.setattr(r, "_audit", lambda *a, **k: asyncio.sleep(0))
    monkeypatch.setattr("api.services.sandbox.held_back", lambda *a, **k: asyncio.sleep(0, False))
    monkeypatch.setattr(r, "current_user_id", lambda req: "starter")
    sent = []
    monkeypatch.setattr(r, "_load_work", lambda t, run, body, starter=None: sent.append(body) or {"status": "completed"})
    return r, sent


def _call(r, body, wb=None, monkeypatch=None):
    from api.deps import Tenant

    async def appr(*a):
        return _Approval(wb)
    monkeypatch.setattr(r, "_load_approval", appr)
    return asyncio.run(r.s4_load_live(uuid.uuid4(), body, None, _Db(), Tenant(uuid.uuid4(), "T", []), "admin"))


def test_live_load_needs_the_flag_a_second_users_approval_of_these_records_and_no_sandbox(live, monkeypatch):
    from datetime import datetime, timezone

    from api.config import settings
    from fastapi import HTTPException
    r, sent = live
    body = r.S4LoadIn(records={"Item": ITEMS[1:2]})
    sha = sl.records_hash(body.records)
    now = datetime.now(timezone.utc)
    with pytest.raises(HTTPException) as e:
        _call(r, body, None, monkeypatch)
    assert e.value.status_code == 409  # nothing checked and approved
    other = _Wb(sha256="0" * 64, name="n", decision="approved", decided_by="other", uploaded_at=now, decided_at=now)
    with pytest.raises(HTTPException) as e:
        _call(r, body, other, monkeypatch)
    assert e.value.status_code == 409  # approved, but other records
    mine = _Wb(sha256=sha, name="n", decision="approved", decided_by="starter", uploaded_at=now, decided_at=now)
    with pytest.raises(HTTPException) as e:
        _call(r, body, mine, monkeypatch)
    assert e.value.status_code == 403  # the approver starts it: four eyes
    ok = _Wb(sha256=sha, name="n", decision="approved", decided_by="other", uploaded_at=now, decided_at=now)
    assert _call(r, body, ok, monkeypatch) == {"status": "completed"} and len(sent) == 1
    monkeypatch.setattr("api.services.sandbox.held_back", lambda *a, **k: asyncio.sleep(0, True))
    assert _call(r, body, ok, monkeypatch) == {"status": "skipped", "reason": "sandbox"} and len(sent) == 1
    monkeypatch.setattr(settings, "live_writeback_enabled", False)
    with pytest.raises(HTTPException) as e:
        _call(r, body, ok, monkeypatch)
    assert e.value.status_code == 403 and len(sent) == 1


def test_production_and_unflagged_targets_are_refused_before_any_call():
    from api.services.migration.staging_load import target_refusal
    src = {"id": "a", "base_url": "https://src.example"}
    assert "production" in target_refusal(src, {"id": "b", "base_url": "https://t.example", "environment": "PRD",
                                                "migration_target": True}, write=True)
    assert "migration target" in target_refusal(src, {"id": "b", "base_url": "https://t.example"}, write=True)
    assert target_refusal(src, {"id": "b", "base_url": "https://t.example", "migration_target": True},
                          write=True) is None


def test_read_values_keeps_each_services_lists_with_its_document_hash(monkeypatch):
    from api.services import s4_service_documents as s4d
    from api.services import sf_target_rules_store as store

    class _R(list):
        def fetchall(self):
            return list(self)

    class _S:
        writes: list = []

        def execute(self, stmt, p=None):
            if str(stmt).startswith("UPDATE s4_service_documents"):
                self.writes.append(p)
            return _R([(d["service"], d["scenario"], d["service_path"], d["edmx"], f"h-{d['service']}", None)
                       for d in DOCS])

        def commit(self):
            return None
    monkeypatch.setattr(store, "load", lambda s, t, sid: {"rules": RULES})
    sess = _S()
    got = s4d.read_values(sess, uuid.uuid4(), uuid.uuid4(), _conn(Fake()))
    assert got["ZAPI_TEST_ITEM"] == {"read": 1, "errors": {}} and got["ZAPI_TEST_PARTNER_SRV"]["read"] == 0
    kept = {w["service"]: json.loads(w["v"]) for w in sess.writes}
    assert kept["ZAPI_TEST_ITEM"]["metadata_hash"] == "h-ZAPI_TEST_ITEM"
    assert sl.merged_values([(w["service"], f"h-{w['service']}", w["v"]) for w in sess.writes])["codes"]
