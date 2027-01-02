"""C11/C12: the Ariba and Concur reads on SAP's public APIs, against fake transports that replay the response shapes
the public guides print. Offline: httpx.MockTransport only.

Ariba: Supplier Data API with Pagination (vendorDataRequests), Contract Workspace Retrieval, Operational Reporting for
Procurement. Concur: Identity v4.1 (users), Request v4 (travel requests), Expense v3.0 (reports, entries).
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

import httpx
import pytest

from sap import ariba, egress
from sap import interface_register as ir
from sap.ariba import AribaConnector
from sap.base import CloudConnectionParams, SAPConnectorError
from sap.concur import CONCUR_MODULE_ENDPOINTS, ConcurConnector

BASE = "https://api.example.test"
RUNTIME = json.dumps({"contract_workspace_retrieval": "/api/contract-retrieval/v1/prod",
                      "operational_reporting_procurement": "/api/procurement-reporting/v2/prod"})

# Supplier Data API with Pagination, JSON sample (p.23), trimmed to the keys Meridian maps plus two it does not.
SDP_RECORD = {"Supplier Name": "Sample Supplier", "SM Vendor ID": "S10113105", "ERP Vendor ID": "1801236",
              "ACM ID": "ACM_59304", "Registration Status": "NotInvited", "Qualification Status": "NotQualified",
              "Record Created Date": "1692776751863", "Last Review Date": "0", "Last Update Date": "1692776768868",
              "Approved": "true"}


def _ariba(handler, policy: str = "any") -> AribaConnector:
    c = AribaConnector()
    c._params = CloudConnectionParams(base_url=BASE, company_id="realm1", auth_type="oauth2", interface_policy=policy)
    c._client = egress.pinned_client(BASE, "SAP Ariba", transport=httpx.MockTransport(handler))
    c.interface_guard.bind(policy)
    c._ensure_token = lambda: None
    return c


def _concur(handler, policy: str = "released") -> ConcurConnector:
    c = ConcurConnector()
    c._params = CloudConnectionParams(base_url=BASE, company_id="", auth_type="oauth2", interface_policy=policy)
    c._client = egress.pinned_client(BASE, "SAP Concur", transport=httpx.MockTransport(handler))
    c.interface_guard.bind(policy)
    c._ensure_token = lambda: None
    return c


# ── Ariba: suppliers ───────────────────────────────────────────────────────────────────────────────────────────

def test_suppliers_page_by_top_and_skip_with_the_realm_and_json_body_under_released() -> None:
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        page = [dict(SDP_RECORD, **{"SM Vendor ID": f"S{i}"}) for i in range(1000)] if len(seen) == 1 else [SDP_RECORD]
        return httpx.Response(200, json=page)

    df = _ariba(handler, "released").read_entity_set("/api/supplierdatapagination/v4/prod/vendorDataRequests")
    assert len(df) == 1001 and len(seen) == 2
    assert all(r.method == "POST" and r.url.path == "/api/supplierdatapagination/v4/prod/vendorDataRequests"
               for r in seen)
    assert dict(seen[0].url.params) == {"$top": "1000", "realm": "realm1"}
    assert dict(seen[1].url.params) == {"$top": "1000", "$skip": "1000", "realm": "realm1"}
    assert json.loads(seen[0].content) == {"outputFormat": "JSON", "withQuestionnaire": False}
    last = df.iloc[-1]
    assert last["Record Created Date"] == "2023-08-23T07:45:51Z"  # 1692776751863 ms
    assert last["Last Review Date"] is None                      # "0": never reviewed


def test_a_repeated_supplier_page_stops_instead_of_looping() -> None:
    page = [dict(SDP_RECORD, **{"SM Vendor ID": f"S{i}"}) for i in range(1000)]
    with pytest.raises(SAPConnectorError, match="same page twice"):
        _ariba(lambda r: httpx.Response(200, json=page))._read_suppliers(0)


def test_a_429_is_waited_out_then_sent_again(monkeypatch) -> None:
    waits: list[float] = []
    monkeypatch.setattr(ariba, "_sleep", waits.append)
    answers = [httpx.Response(429, headers={"Retry-After": "2"}), httpx.Response(200, json=[SDP_RECORD])]
    df = _ariba(lambda r: answers.pop(0)).read_entity_set("/api/supplierdatapagination/v4/prod/vendorDataRequests")
    assert len(df) == 1 and waits == [2.0]


def test_an_error_status_fails_the_read_with_the_path() -> None:
    with pytest.raises(SAPConnectorError, match=r"\(403\).*vendorDataRequests"):
        _ariba(lambda r: httpx.Response(403, json={})).read_entity_set(
            "/api/supplierdatapagination/v4/prod/vendorDataRequests")


# ── Ariba: contracts and operational reporting (unverified: runtime path from the Developer Portal) ─────────────

def test_contracts_need_the_runtime_path_and_never_guess_it(monkeypatch) -> None:
    monkeypatch.delenv(ariba.RUNTIME_ENV, raising=False)
    sent: list[httpx.Request] = []
    with pytest.raises(SAPConnectorError, match="Developer Portal"):
        _ariba(lambda r: sent.append(r) or httpx.Response(200, json=[])).read_entity_set("/contractWorkspaces")
    assert sent == []


@pytest.mark.parametrize("value", ['{"contract_workspace_retrieval": "https://elsewhere.example/api"}',
                                   '{"contract_workspace_retrieval": "/api/x y"}', '{"other": "/api/x"}', "not json"])
def test_the_runtime_setting_is_a_path_on_the_base_host_only(monkeypatch, value) -> None:
    monkeypatch.setenv(ariba.RUNTIME_ENV, value)
    with pytest.raises(SAPConnectorError, match=ariba.RUNTIME_ENV):
        ariba.runtime_paths()


def test_contract_workspaces_page_by_skip_with_the_documented_select(monkeypatch) -> None:
    monkeypatch.setenv(ariba.RUNTIME_ENV, RUNTIME)
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        n = 500 if len(seen) == 1 else 2
        return httpx.Response(200, json=[{"ContractId": f"CW{i}", "Title": "T", "ContractStatus": "Published"}
                                         for i in range(n)])

    df = _ariba(handler, "classic").read_entity_set("/contractWorkspaces")
    assert len(df) == 502
    assert seen[0].url.path == "/api/contract-retrieval/v1/prod/contractWorkspaces"
    p0, p1 = dict(seen[0].url.params), dict(seen[1].url.params)
    assert (p0["$top"], p0["$skip"], p1["$skip"], p0["realm"]) == ("500", "0", "500", "realm1")
    assert p0["$select"].split(",")[:3] == ["ContractId", "Title", "ContractStatus"]


def test_released_policy_refuses_the_unverified_ariba_apis_before_sending(monkeypatch) -> None:
    monkeypatch.setenv(ariba.RUNTIME_ENV, RUNTIME)
    sent: list[httpx.Request] = []
    c = _ariba(lambda r: sent.append(r) or httpx.Response(200, json=[]), "released")
    for path in ("/contractWorkspaces", "/views/ERPOrder_SAP_updatedRange"):
        with pytest.raises(ir.InterfacePolicyError, match="SAP state unverified"):
            c.read_entity_set(path)
    assert sent == []


def test_operational_reporting_reads_a_year_in_31_day_windows_and_follows_page_tokens(monkeypatch) -> None:
    monkeypatch.setenv(ariba.RUNTIME_ENV, RUNTIME)
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        if "pageToken" in req.url.params:
            return httpx.Response(200, json={"Records": [{"UniqueName": "EP2", "TotalCost": {"Amount": 5}}]})
        if len(seen) == 1:  # the first window has a second page
            return httpx.Response(200, json={"Records": [{"UniqueName": "EP1", "StatusString": "Ordered",
                                                          "TotalCost": {"Amount": 80, "Currency": {"UniqueName": "USD"}}}],
                                             "PageToken": "t2"})
        return httpx.Response(200, json={"Records": []})

    rows = _ariba(handler, "classic")._read_view("/views/ERPOrder_SAP_updatedRange", 0,
                                                 today=datetime(2027, 1, 2, tzinfo=timezone.utc))
    assert rows[0] == {"UniqueName": "EP1", "StatusString": "Ordered", "TotalCost.Amount": 80,
                       "TotalCost.Currency.UniqueName": "USD"}
    assert rows[1]["UniqueName"] == "EP2"
    assert seen[0].url.path == "/api/procurement-reporting/v2/prod/views/ERPOrder_SAP_updatedRange"
    windows = [json.loads(r.url.params["filters"]) for r in seen if "pageToken" not in r.url.params]
    assert len(windows) == 12 and seen[1].url.params["pageToken"] == "t2"
    for w in windows:
        start, end = (datetime.fromisoformat(w[k].replace("Z", "+00:00")) for k in ("updatedDateFrom", "updatedDateTo"))
        assert 0 < (end - start).days <= 31
    assert windows[0]["updatedDateFrom"] == "2026-01-02T00:00:00Z" and windows[-1]["updatedDateTo"] == "2027-01-02T00:00:00Z"


def test_a_repeated_page_token_stops(monkeypatch) -> None:
    monkeypatch.setenv(ariba.RUNTIME_ENV, RUNTIME)
    with pytest.raises(SAPConnectorError, match="same page token"):
        _ariba(lambda r: httpx.Response(200, json={"Records": [{"UniqueName": "X"}], "pageToken": "same"}),
               "classic")._read_view("/views/Invoice_SAP_updatedRange", 0)


def test_spend_is_not_read_and_says_why() -> None:
    sent: list[httpx.Request] = []
    with pytest.raises(SAPConnectorError, match="no public SAP page names the spend fact"):
        _ariba(lambda r: sent.append(r) or httpx.Response(200, json=[])).read_module("ariba_spend")
    assert sent == []


# ── Concur: Identity v4.1 users ────────────────────────────────────────────────────────────────────────────────

def _user(i: int) -> dict:
    """A Retrieve Users resource as the Identity v4.1 reference prints it."""
    return {"id": f"id-{i}", "userName": f"user{i}@example.test", "active": True,
            "name": {"familyName": "Doe", "givenName": "John"},
            "emails": [{"type": "home", "value": f"home{i}@example.test"}, {"type": "work", "value": f"w{i}@example.test"}],
            "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User": {"employeeNumber": f"E{i}", "costCenter": "CC1"}}


def test_identity_users_page_by_cursor_until_next_cursor_is_absent() -> None:
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        if "cursor" not in req.url.params:
            return httpx.Response(200, json={"totalResults": 2, "Resources": [_user(1)], "nextCursor": "c2"})
        return httpx.Response(200, json={"totalResults": 2, "Resources": [_user(2)]})

    df = _concur(handler).read_entity_set("/profile/identity/v4.1/Users")
    assert [dict(r.url.params) for r in seen] == [{"count": "1000"}, {"count": "1000", "cursor": "c2"}]
    assert list(df["userName"]) == ["user1@example.test", "user2@example.test"]
    assert df.iloc[0]["emails.value"] == "w1@example.test"  # the work address, not the first
    assert df.iloc[0]["urn:ietf:params:scim:schemas:extension:enterprise:2.0:User.employeeNumber"] == "E1"


def test_a_repeated_cursor_stops() -> None:
    with pytest.raises(SAPConnectorError, match="same cursor twice"):
        _concur(lambda r: httpx.Response(200, json={"Resources": [_user(1)], "nextCursor": "c"}))._read_users()


# ── Concur: Request v4 ─────────────────────────────────────────────────────────────────────────────────────────

def _request(rid: str, owner: str) -> dict:
    """An item of GET /travelrequest/v4/requests as the Request v4 reference prints it (trimmed)."""
    return {"href": f"{BASE}/travelrequest/v4/requests/{rid}", "id": rid, "name": "Trip",
            "approvalStatus": {"code": "SUBMITTED", "name": "Submitted"}, "businessPurpose": "Visit",
            "owner": {"firstName": "John", "id": owner, "lastName": "Doe"}, "startDate": "2027-01-10",
            "endDate": "2027-01-12", "totalPostedAmount": {"value": 120.5, "currency": "USD"}}


def test_requests_are_read_per_user_following_the_next_operation_and_carry_the_owner_login() -> None:
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        if req.url.path == "/profile/identity/v4.1/Users":
            return httpx.Response(200, json={"Resources": [_user(1), _user(2)]})
        uid, start = req.url.params["userId"], req.url.params.get("start", "0")
        if uid == "id-1" and start == "0":
            return httpx.Response(200, json={"data": [_request("A1", "id-1")], "operations": [
                {"rel": "next", "href": f"{BASE}/travelrequest/v4/requests?userId=id-1&view=ALL&limit=100&start=100"},
                {"rel": "last", "href": f"{BASE}/travelrequest/v4/requests?userId=id-1&start=100"}]})
        if uid == "id-1":
            return httpx.Response(200, json={"data": [_request("A2", "id-1")], "operations": []})
        return httpx.Response(200, json={"data": [_request("B1", "id-2")]})

    df = _concur(handler).read_entity_set("/travelrequest/v4/requests")
    assert list(df["id"]) == ["A1", "A2", "B1"]
    assert list(df["owner.userName"]) == ["user1@example.test", "user1@example.test", "user2@example.test"]
    assert df.iloc[0]["totalPostedAmount.value"] == 120.5 and df.iloc[0]["approvalStatus.code"] == "SUBMITTED"
    first = [r for r in seen if r.url.path == "/travelrequest/v4/requests"][0]
    assert dict(first.url.params) == {"userId": "id-1", "view": "ALL", "limit": "100"}


def test_the_decommissioned_concur_apis_are_gone_and_expense_v3_stays() -> None:
    paths = [p for ps in CONCUR_MODULE_ENDPOINTS.values() for p in ps]
    assert paths == ["/api/v3.0/expense/reports", "/api/v3.0/expense/entries", "/travelrequest/v4/requests",
                     "/profile/identity/v4.1/Users"]
    reg = ir.register()
    assert reg.http("concur", "GET", "/profile/identity/v4.1/Users").state == "documented-rest"
    assert reg.http("concur", "GET", "/travelrequest/v4/requests").state == "documented-rest"
    assert reg.http("concur", "GET", "/api/v3.0/expense/reports").state == "documented-rest"
    assert reg.http("concur", "GET", "/api/v3.0/expense/expensegroupconfigurations").state == "deprecated"
    assert reg.http("ariba", "POST", "/api/supplierdatapagination/v4/prod/vendorDataRequests").access == "read"
    assert reg.http("ariba", "PATCH", "/api/supplierdatapagination/v4/prod/vendors").access == "write"


def test_concur_ping_reads_one_identity_user() -> None:
    seen: list[httpx.Request] = []
    c = _concur(lambda r: seen.append(r) or httpx.Response(200, json={"Resources": []}))
    assert c.ping() is True
    assert seen[0].url.path == "/profile/identity/v4.1/Users" and dict(seen[0].url.params) == {"count": "1"}


def test_module_extraction_reads_through_read_entity_set_for_both_connectors() -> None:
    """ConnectivityManager._extract_target reads Ariba and Concur targets through read_entity_set (the Ariba
    connector has no generic endpoint reader any more)."""
    from api.services.connectivity_manager import ConnectivityManager
    from sap.extraction_registry import get_extraction_targets

    sup = get_extraction_targets("ariba", "ariba_supplier")[0]
    df = ConnectivityManager._extract_target(object.__new__(ConnectivityManager),
                                             _ariba(lambda r: httpx.Response(200, json=[SDP_RECORD])), "ariba", sup, 0)
    assert df.iloc[0]["SM Vendor ID"] == "S10113105" and "ACM ID" not in df.columns
    users = get_extraction_targets("concur", "concur_users")[0]
    df = ConnectivityManager._extract_target(object.__new__(ConnectivityManager), _concur(
        lambda r: httpx.Response(200, json={"Resources": [_user(1)]})), "concur", users, 0)
    assert df.iloc[0]["userName"] == "user1@example.test"
