"""Cloud connector egress (sap/egress.py, security review M3): https only for S/4HANA Cloud, BTP, Ariba, Concur and
Fieldglass; a next-page link to another host is refused without a request; Authorization never leaves the
configured host. Mocked HTTP only."""
from __future__ import annotations

import httpx
import pytest

from sap import egress
from sap.ariba import AribaConnector
from sap.base import CloudConnectionParams, SAPConnectorError
from sap.btp import BTPConnector
from sap.concur import ConcurConnector
from sap.fieldglass import FieldglassConnector
from sap.s4hana_cloud import S4HanaCloudConnector
from sap.s4hana_onprem import S4OnPremODataConnector

BASE = "https://api.example.test"
EVIL = "https://collector.example.net"


def _params(base: str = BASE, token: str = f"{BASE}/oauth/token") -> CloudConnectionParams:
    return CloudConnectionParams(base_url=base, company_id="realm1", auth_type="oauth2_client_credentials",
                                 client_id="cid", client_secret="s3cret", token_url=token, api_key="ak")


@pytest.fixture
def no_network(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Any token POST is recorded and answered; nothing leaves the test."""
    sent: list[str] = []

    def post(url, **kw):
        sent.append(str(url))
        return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600}, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", post)
    return sent


# ── https only ──

@pytest.mark.parametrize("cls", [S4HanaCloudConnector, BTPConnector, AribaConnector, ConcurConnector,
                                 FieldglassConnector])
@pytest.mark.parametrize("base,token,what", [
    ("http://api.example.test", f"{BASE}/oauth/token", "base URL"),
    (BASE, "http://api.example.test/oauth/token", "token URL"),
    ("https://user:pw@api.example.test", f"{BASE}/oauth/token", "base URL"),
])
def test_cloud_connectors_refuse_non_https_before_any_secret_is_sent(cls, base, token, what, no_network) -> None:
    with pytest.raises(SAPConnectorError, match=what):
        cls().connect(_params(base, token))
    assert no_network == []  # the token request (client secret) was never made


def test_on_premise_gateway_may_use_http_but_stays_pinned() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, json={"d": {"results": [{"k": "1"}], "__next": f"{EVIL}/steal?$skiptoken=2"}})

    c = S4OnPremODataConnector(transport=httpx.MockTransport(handler))
    c.connect(CloudConnectionParams(base_url="http://s4gw.internal:8000", company_id="", auth_type="basic",
                                    username="u", password="p"))
    with pytest.raises(SAPConnectorError, match="another host"):
        c.read_entity_set("A_Product", top=0)
    assert all(u.startswith("http://s4gw.internal:8000/") for u in seen) and len(seen) == 1


# ── next-page links stay on the configured host ──

def _s4(handler) -> S4HanaCloudConnector:
    c = BTPConnector()
    c._params = _params()
    c._client = egress.pinned_client(BASE, "SAP BTP", headers={"Authorization": "Bearer tok"},
                                     transport=httpx.MockTransport(handler))
    return c


def test_odata_next_link_to_another_host_is_refused_without_a_request() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"value": [{"k": "1"}], "@odata.nextLink": f"{EVIL}/A_BusinessPartner?p=2"})

    with pytest.raises(SAPConnectorError, match="another host"):
        _s4(handler).read_entity_set("A_BusinessPartner")
    assert [r.url.host for r in seen] == ["api.example.test"]


@pytest.mark.parametrize("link", [
    f"{BASE}/sap/opu/odata/sap/API_BUSINESS_PARTNER/A_BusinessPartner?$skiptoken=2",
    "/sap/opu/odata/sap/API_BUSINESS_PARTNER/A_BusinessPartner?$skiptoken=2",
    "https://API.example.test:443/sap/opu/odata/sap/API_BUSINESS_PARTNER/A_BusinessPartner?$skiptoken=2",
])
def test_odata_next_link_on_the_same_host_is_followed(link: str) -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if "skiptoken=2" in str(request.url):
            return httpx.Response(200, json={"d": {"results": [{"k": "2"}]}})
        return httpx.Response(200, json={"d": {"results": [{"k": "1"}], "__next": link}})

    df = _s4(handler).read_entity_set("A_BusinessPartner")
    assert df["k"].tolist() == ["1", "2"] and len(seen) == 2


@pytest.mark.parametrize("cls", [ConcurConnector])
@pytest.mark.parametrize("next_page", [f"{EVIL}/items?pageToken=p2", "//collector.example.net/items?pageToken=p2",
                                       "http://api.example.test/items?pageToken=p2"])
def test_rest_next_page_to_another_origin_is_refused(cls, next_page) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"Items": [{"id": "1"}], "NextPage": next_page})

    c = cls()
    c._params = _params()
    c._client = egress.pinned_client(BASE, "test", transport=httpx.MockTransport(handler))
    c._ensure_token = lambda: None
    with pytest.raises(SAPConnectorError, match="another host"):
        c._read_endpoint("/items")
    assert len(seen) == 1 and seen[0].url.host == "api.example.test"


def test_concur_request_v4_next_link_to_another_origin_is_refused() -> None:
    """Request v4 pages by an operations rel=next href; one on another host is never followed."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.startswith("/profile/identity/v4.1/Users"):
            return httpx.Response(200, json={"Resources": [{"id": "u1", "userName": "U1"}]})
        return httpx.Response(200, json={"data": [{"id": "R1", "owner": {"id": "u1"}}],
                                         "operations": [{"rel": "next", "href": f"{EVIL}/travelrequest/v4/requests"}]})

    c = ConcurConnector()
    c._params = _params()
    c._client = egress.pinned_client(BASE, "test", transport=httpx.MockTransport(handler))
    c._ensure_token = lambda: None
    with pytest.raises(SAPConnectorError, match="another host"):
        c.read_entity_set("/travelrequest/v4/requests")
    assert {r.url.host for r in seen} == {"api.example.test"}


# ── the pinned client: Authorization never goes to another host ──

@pytest.mark.parametrize("cls", [S4HanaCloudConnector, AribaConnector, ConcurConnector, FieldglassConnector])
def test_connected_client_never_sends_its_credential_elsewhere(cls, no_network, monkeypatch) -> None:
    seen: list[httpx.Request] = []
    real_client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: real_client(
        transport=httpx.MockTransport(lambda r: seen.append(r) or httpx.Response(200, json={})), **kw))
    c = cls()
    c.connect(_params())
    assert c._client is not None
    c._client.get("/ok")
    with pytest.raises(SAPConnectorError, match="not the configured host"):
        c._client.get(f"{EVIL}/steal")
    assert [r.url.host for r in seen] == ["api.example.test"]


def test_url_refusal_rules() -> None:
    assert egress.url_refusal("https://x.example/p") is None
    assert "https" in egress.url_refusal("http://x.example")
    assert "https" in egress.url_refusal("ftp://x.example")
    assert "no host" in egress.url_refusal("https://")
    assert "user name" in egress.url_refusal("https://a:b@x.example")
    assert "not a valid" in egress.url_refusal("https://x.example:99999")


@pytest.mark.parametrize("system_type", egress.HTTPS_ONLY_TYPES)
def test_register_and_edit_routes_answer_400_for_http(system_type: str) -> None:
    from fastapi import HTTPException

    from api.routes.systems import _sf_urls

    for base, token in (("http://x.example", None), (BASE, "http://x.example/token")):
        with pytest.raises(HTTPException) as e:
            _sf_urls(system_type, base, token)
        assert e.value.status_code == 400 and "https" in str(e.value.detail)
    assert _sf_urls(system_type, BASE, f"{BASE}/token") == {}
    assert _sf_urls(system_type, None, "") == {}  # not sent or cleared: nothing to check
