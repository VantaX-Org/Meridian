"""SAP Fieldglass as a load destination (phase P4, R14): layouts, catalogue with the tenant's template, target rules,
dry run, upload file, connector (token, upload, download) with a fake transport, read-back, and the route guards.
Synthetic values only; no Fieldglass tenant is called."""
from __future__ import annotations

import asyncio
import base64
import uuid

import httpx
import pytest

from sap import fieldglass as fg
from sap.base import CloudConnectionParams

STORED = {"cost_center": {"connector_name": "Upload Cost Centers API", "download_name": "Cost Center Download",
                          "version": "API-V1.0"}}


def _cat(stored=None):
    return fg.catalogue(stored if stored is not None else STORED)


def test_six_documented_connectors_each_cited_with_a_unique_identifier():
    lay = fg.layouts()
    assert list(lay) == ["legal_entity", "site", "location", "business_unit", "cost_center", "job_code"]
    for k, c in lay.items():
        names = [x["name"] for x in c["columns"]]
        assert c["unique"] in names and c["type_header"] and c["section"] and c["download"]["name"], k
        assert names[0].lower() == "modification type", k  # the first detail column of every one
        assert all(isinstance(x["page"], int) for x in c["columns"]), k
    assert lay["cost_center"]["type_header"] == "Upload Cost Centers"  # not the connector name ([LIB] p.100)
    assert fg.order(["location", "site", "job_code"]) == ["site", "location", "job_code"]


def test_template_decides_columns_and_labels_custom_and_missing():
    tpl = ("Type=Upload Cost Centers\r\n\r\nModification Type,cost center code,Cost Center Name,Currency,"
           "[c] Region,Something Else\r\n")
    cat = _cat({"cost_center": {**STORED["cost_center"], "template": tpl}})
    m = cat["sets"]["cost_center"]
    assert [c["name"] for c in m["columns"]][:2] == ["Modification Type", "cost center code"]
    assert m["unique"] == "cost center code" and m["custom"] == ["[c] Region"] and m["extra"] == ["Something Else"]
    assert "Owner" in m["missing"] and m["template"] is True


def test_rules_and_dry_run_judge_each_row_by_its_modification_type():
    cat = _cat()
    got = fg.generate(cat)
    ids = {r["id"] for r in got["rules"]}
    assert "FGT-REQ-cost_center-Cost Center Code" in ids and "FGT-UNIQ-cost_center-Cost Center Code" in ids
    reason = next(r for r in got["rules"] if r["id"] == "FGT-REQ-cost_center-Reason")
    assert reason["ops"] == ["D", "I"] and "p.107" in reason["source"]
    assert any("conditional" in g and "Owner" in g for g in got["gaps"])
    base = {"Cost Center Code": "CC1", "Cost Center Name": "One", "Currency": "USD"}
    rows = [
        {"Modification Type": "A", **base},
        {"Modification Type": "D", **base, "Cost Center Code": "CC2"},  # no Reason on a delete: error
        {"Modification Type": "A", **base, "Cost Center Code": "CC3", "Cost Center Start Date": "01/02/2026"},
        {"Modification Type": "X", **base, "Cost Center Code": "CC4"},
    ]
    out = fg.dry_run(cat, got["rules"], {"cost_center": rows})
    s = out["sets"]["cost_center"]
    assert not out["ok"] and s["errors"] == 3 and s["bad_modification_types"] == ["X"]
    recs = out["records"]["cost_center"]
    assert "Cost Center Code=CC1" not in recs
    assert [f["family"] for f in recs["Cost Center Code=CC2"]] == ["required"]
    assert [f["family"] for f in recs["Cost Center Code=CC3"]] == ["type"]
    assert [f["family"] for f in recs["Cost Center Code=CC4"]] == ["enum"]  # X is no modification type
    ok = fg.dry_run(cat, got["rules"], {"cost_center": rows[:1]})
    assert ok["ok"] and "Nothing was sent" in ok["test_run"]
    assert not fg.dry_run(cat, got["rules"], {"cost_center": rows[:1] * 2})["ok"]  # duplicate code
    assert not fg.dry_run(cat, got["rules"], {"cost_center": [{**rows[0], "Colour": "x"}]})["ok"]
    assert not fg.dry_run(cat, got["rules"], {"nope": []})["ok"]


def test_blank_modification_type_gets_add_rules_as_warnings():
    cat = _cat()
    rules = fg.generate(cat)["rules"]
    out = fg.dry_run(cat, rules, {"location": [{"Modification Type": "", "Code": "L1"}]})
    s = out["sets"]["location"]
    assert out["ok"] and s["errors"] == 0 and s["warnings"] == 1
    assert {f["severity"] for f in out["records"]["location"]["Code=L1"]} == {"medium"}


def test_upload_file_layout_round_trips():
    m = _cat()["sets"]["cost_center"]
    rows = [{"Modification Type": "A", "Cost Center Code": "CC1", "Cost Center Name": "A, B", "Currency": "USD~EUR",
             "Cost Center Start Date": "2026-01-01"}]
    data = fg.write_file(m, rows)
    text = data.decode()
    assert text.startswith("Type=Upload Cost Centers\r\nDate Format=YYYY-MM-DD\r\n\r\n")
    assert "Owner" not in text.splitlines()[3]  # blank optional columns left out ([LIB] p.6)
    back = fg.read_file(data)
    assert back["header"] == {"Type": "Upload Cost Centers", "Date Format": "YYYY-MM-DD"}
    assert back["rows"][0]["Cost Center Name"] == "A, B" and back["rows"][0]["Currency"] == "USD~EUR"
    assert fg.read_file("Code,Name\r\nX,Y\r\n")["rows"] == [{"Code": "X", "Name": "Y"}]  # no header section


def test_bulk_full_and_unset_connectors_are_refused():
    m = _cat()["sets"]["cost_center"]
    assert fg.upload_refusal(m) is None
    assert "BULK-FULL" in fg.upload_refusal({**m, "version": fg.BULK_FULL})
    assert "not a version" in fg.upload_refusal({**m, "version": "API-V9"})
    assert "connector name" in fg.upload_refusal(_cat({})["sets"]["cost_center"])


def _connector(handler):
    c = fg.FieldglassConnector()
    tokens = []

    def token_post(url, headers):
        tokens.append((url, headers))
        return httpx.Response(200, json={"access_token": "tok", "expires_in": 7200},
                              request=httpx.Request("POST", url))
    c._token_post = token_post  # type: ignore[method-assign]
    c.connect(CloudConnectionParams(base_url="https://fg.example", company_id="", auth_type="oauth2_client_credentials",
                                    client_id="user1", client_secret="key1", api_key="app1"))
    assert c._client is not None
    c._client = httpx.Client(base_url="https://fg.example", headers=c._client.headers,
                             transport=httpx.MockTransport(handler))
    return c, tokens


def test_connector_token_upload_and_download_as_the_rest_guide_says():
    seen = []

    def handler(req):
        seen.append(req)
        if req.method == "POST":
            return httpx.Response(200, text="ok")
        return httpx.Response(200, text="Cost Center Code,Cost Center Name\r\nCC1,One\r\n")
    c, tokens = _connector(handler)
    url, headers = tokens[0]
    assert url == "https://fg.example/api/oauth2/v2.0/token"
    assert headers["Authorization"] == "Basic " + base64.b64encode(b"user1:key1").decode()
    assert headers["X-ApplicationKey"] == "app1" and c.ping()
    m = _cat()["sets"]["cost_center"]
    got = fg.upload(c, m, b"Type=Upload Cost Centers\r\n\r\nCost Center Code\r\nCC1\r\n")
    assert got["status"] == "received" and got["http_code"] == 200
    assert seen[0].url.raw_path == b"/api/vc/connector/Upload%20Cost%20Centers%20API"
    assert seen[0].headers["authorization"] == "Bearer tok" and seen[0].headers["x-applicationkey"] == "app1"
    rows = [{"Modification Type": "A", "Cost Center Code": "CC1", "Cost Center Name": "Two"},
            {"Modification Type": "A", "Cost Center Code": "CC9", "Cost Center Name": "Nine"}]
    rec = fg.reconcile(c, _cat(), {"cost_center": rows}, {"cost_center": "received"})
    assert rec["summary"]["found"] == 1 and rec["summary"]["missing"] == 1
    assert rec["records"][0]["diff_fields"] == ["Cost Center Name"] and seen[-1].method == "GET"


def test_upload_is_never_retried_and_a_lost_answer_is_in_doubt():
    calls = []

    def handler(req):
        calls.append(req)
        raise httpx.ConnectError("reset")
    c, _ = _connector(handler)
    got = fg.upload(c, _cat()["sets"]["cost_center"], b"x")
    assert got["status"] == "in_doubt" and len(calls) == 1

    def refused(req):
        return httpx.Response(400, text="Required data missing")
    c2, _ = _connector(refused)
    assert fg.upload(c2, _cat()["sets"]["cost_center"], b"x")["status"] == "failed"


def test_fieldglass_system_type_connects_through_the_dispatch(monkeypatch):
    from api.services import connectivity_manager as cm
    assert "fieldglass" in cm.CLOUD_SYSTEM_TYPES
    made = []
    monkeypatch.setattr(fg.FieldglassConnector, "connect", lambda self, p: made.append(p))
    conn = cm.connect_sap_system("fieldglass", {"base_url": "https://fg.example", "client_id": "u",
                                                "client_secret": "k", "api_key": "a"})
    assert isinstance(conn, fg.FieldglassConnector) and made[0].api_key == "a"


# ── routes: the guards ───────────────────────────────────────────────────────


class _Wb:
    def __init__(self, **kw):
        self.kw = kw

    def model_dump(self):
        return self.kw


class _Approval:
    def __init__(self, wb):
        self.workbook = wb


class _Db:
    async def execute(self, *a, **k):
        return None

    async def commit(self):
        return None


@pytest.fixture
def live(monkeypatch):
    from api.config import settings
    from api.routes import fieldglass_load as r
    monkeypatch.setattr(settings, "live_writeback_enabled", True)
    monkeypatch.setattr(r, "_set_rls", lambda *a: asyncio.sleep(0))
    monkeypatch.setattr(r, "_audit", lambda *a, **k: asyncio.sleep(0))
    monkeypatch.setattr("api.services.sandbox.held_back", lambda *a, **k: asyncio.sleep(0, False))
    monkeypatch.setattr(r, "current_user_id", lambda req: "starter")
    sent = []
    monkeypatch.setattr(r, "_upload_work", lambda t, run, body, starter=None: sent.append(body) or {"status": "completed"})
    return r, sent


def _call(r, body, wb, monkeypatch):
    from api.deps import Tenant

    async def appr(*a):
        return _Approval(wb)
    monkeypatch.setattr(r, "_load_approval", appr)
    return asyncio.run(r.fieldglass_upload(uuid.uuid4(), body, None, _Db(), Tenant(uuid.uuid4(), "T", []), "admin"))


def test_upload_needs_the_flag_a_second_users_approval_of_these_records_and_no_sandbox(live, monkeypatch):
    from datetime import datetime, timezone

    from fastapi import HTTPException

    from api.config import settings
    r, sent = live
    body = r.FgRecords(records={"cost_center": [{"Modification Type": "A", "Cost Center Code": "CC1"}]})
    sha = fg.records_hash(body.records)
    now = datetime.now(timezone.utc)
    with pytest.raises(HTTPException) as e:
        _call(r, body, None, monkeypatch)
    assert e.value.status_code == 409
    mine = _Wb(sha256=sha, name="n", decision="approved", decided_by="starter", uploaded_at=now, decided_at=now)
    with pytest.raises(HTTPException) as e:
        _call(r, body, mine, monkeypatch)
    assert e.value.status_code == 403  # four eyes
    ok = _Wb(sha256=sha, name="n", decision="approved", decided_by="other", uploaded_at=now, decided_at=now)
    assert _call(r, body, ok, monkeypatch) == {"status": "completed"} and len(sent) == 1
    other = r.FgRecords(records={"cost_center": [{"Modification Type": "A", "Cost Center Code": "CC2"}]})
    with pytest.raises(HTTPException) as e:
        _call(r, other, ok, monkeypatch)
    assert e.value.status_code == 409 and len(sent) == 1  # the approval names other records
    monkeypatch.setattr("api.services.sandbox.held_back", lambda *a, **k: asyncio.sleep(0, True))
    assert _call(r, body, ok, monkeypatch) == {"status": "skipped", "reason": "sandbox"}
    monkeypatch.setattr(settings, "live_writeback_enabled", False)
    with pytest.raises(HTTPException) as e:
        _call(r, body, ok, monkeypatch)
    assert e.value.status_code == 403 and len(sent) == 1
