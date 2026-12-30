"""SuccessFactors sign-in that works on any tenant: SAML 2.0 bearer (assertion signed locally or by /oauth/idp), token
kept until expiry and renewed once on 401, data centre host and base URL normalisation, secrets never in messages.
Mocked HTTP and a throwaway key only."""

import base64
import time
import urllib.parse

import httpx
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from lxml import etree

from sap.base import CloudConnectionParams, SAPConnectorError
from sap.successfactors import SuccessFactorsConnector, normalise_base_url, saml_assertion

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PEM = KEY.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                        serialization.NoEncryption()).decode()
HOST = "https://api2.successfactors.eu"
NS = {"s": "urn:oasis:names:tc:SAML:2.0:assertion", "ds": "http://www.w3.org/2000/09/xmldsig#"}


def _params(auth="oauth2_saml", **kw) -> CloudConnectionParams:
    base = dict(base_url=HOST + "/odata/v2/", company_id="acmeT1", auth_type=auth, client_id="APIKEY123",
                username="sfapi", private_key=PEM)
    return CloudConnectionParams(**{**base, **kw})


def _c14n(el) -> bytes:
    return etree.tostring(el, method="c14n", exclusive=True, with_comments=False)


# ── URL normalisation ────────────────────────────────────────────────────────

@pytest.mark.parametrize("raw", [
    "https://api2.successfactors.eu", "https://api2.successfactors.eu/", "https://api2.successfactors.eu/odata/v2",
    "https://api2.successfactors.eu/odata/v2/$metadata?x=1#f", " api2.successfactors.eu/odata/v2/ ",
    "https://API2.SuccessFactors.EU:443/odata/v2",
])
def test_base_url_is_the_host_root(raw):
    assert normalise_base_url(raw) == "https://api2.successfactors.eu"


@pytest.mark.parametrize("raw", ["https://api17.sapsf.com", "https://api15.sapsf.cn/odata/v2",
                                 "https://api12preview.sapsf.eu", "https://api4.successfactors.com"])
def test_other_data_centres_are_accepted(raw):
    assert normalise_base_url(raw).startswith("https://api")


@pytest.mark.parametrize("raw,why", [
    ("http://api2.successfactors.eu", "https"),
    ("https://user:pw@api2.successfactors.eu", "user and password"),
    ("https://evil.example.com/odata/v2", "not a SuccessFactors API host"),
    ("https://successfactors.eu.evil.com", "not a SuccessFactors API host"),
    ("", "not a SuccessFactors API host"),
])
def test_bad_base_urls_are_refused(raw, why):
    with pytest.raises(ValueError, match=why):
        normalise_base_url(raw)


def test_connect_refuses_a_non_sf_host_before_any_request(monkeypatch):
    monkeypatch.setattr(httpx, "post", lambda *a, **k: pytest.fail("no request may be sent"))
    with pytest.raises(SAPConnectorError, match="not a SuccessFactors API host"):
        SuccessFactorsConnector().connect(_params(base_url="https://attacker.example"))


def test_saml_token_url_on_another_host_is_refused(monkeypatch):
    monkeypatch.setattr(httpx, "post", lambda *a, **k: pytest.fail("the assertion may not leave for that host"))
    with pytest.raises(SAPConnectorError, match="Token URL"):
        SuccessFactorsConnector().connect(_params(token_url="https://attacker.example/oauth/token"))


# ── The assertion ────────────────────────────────────────────────────────────

def test_assertion_names_user_client_and_recipient_and_its_signature_verifies():
    xml = etree.fromstring(base64.b64decode(saml_assertion("APIKEY123", "sfapi", HOST + "/oauth/token", PEM)))
    assert xml.findtext("s:Subject/s:NameID", namespaces=NS) == "sfapi"
    assert xml.find("s:Subject/s:SubjectConfirmation/s:SubjectConfirmationData", NS).get("Recipient") == HOST + "/oauth/token"
    assert xml.findtext("s:Conditions/s:AudienceRestriction/s:Audience", namespaces=NS) == "www.successfactors.com"
    assert xml.findtext("s:AttributeStatement/s:Attribute[@Name='api_key']/s:AttributeValue", namespaces=NS) == "APIKEY123"
    assert etree.QName(xml[1]).localname == "Signature"  # after Issuer

    sig = xml.find("ds:Signature", NS)
    assert sig.find("ds:SignedInfo/ds:Reference", NS).get("URI") == "#" + xml.get("ID")
    signed_info = sig.find("ds:SignedInfo", NS)
    KEY.public_key().verify(base64.b64decode(sig.findtext("ds:SignatureValue", namespaces=NS)), _c14n(signed_info),
                            padding.PKCS1v15(), hashes.SHA256())  # raises if the signature is wrong
    xml.remove(sig)  # enveloped-signature transform
    d = hashes.Hash(hashes.SHA256())
    d.update(_c14n(xml))
    assert base64.b64encode(d.finalize()).decode() == sig.findtext("ds:SignedInfo/ds:Reference/ds:DigestValue", namespaces=NS)


def test_assertion_escapes_xml_in_the_user_id():
    xml = etree.fromstring(base64.b64decode(saml_assertion("K", 'a<b&"c', HOST + "/oauth/token", PEM)))
    assert xml.findtext("s:Subject/s:NameID", namespaces=NS) == 'a<b&"c'


def test_bare_base64_key_body_is_accepted():
    body = "".join(PEM.splitlines()[1:-1])
    assert saml_assertion("K", "u", HOST + "/oauth/token", body)


def test_unreadable_key_is_named_without_echoing_it():
    with pytest.raises(SAPConnectorError, match="private key could not be read") as e:
        saml_assertion("K", "u", HOST + "/oauth/token", "not-a-key-SECRETVALUE")
    assert "SECRETVALUE" not in str(e.value)


# ── Token endpoint (mocked) ──────────────────────────────────────────────────

class _Token:
    """A mock /oauth/token (and /oauth/idp) that records each form it receives."""

    def __init__(self, status=200, expires_in=3600, body=None):
        self.calls: list[tuple[str, dict]] = []
        self.status, self.expires_in, self.body = status, expires_in, body
        self.n = 0

    def __call__(self, url, data=None, timeout=None):
        self.calls.append((url, dict(data)))
        req = httpx.Request("POST", url)
        if url.endswith("/oauth/idp"):
            return httpx.Response(200, text="SURQUEFTU0VSVElPTg==", request=req)
        self.n += 1
        if self.status != 200:
            return httpx.Response(self.status, text=self.body or "", request=req)
        return httpx.Response(200, json={"access_token": f"tok-{self.n}", "token_type": "Bearer",
                                         "expires_in": self.expires_in}, request=req)


def _connected(monkeypatch, handler, token=None, **kw) -> tuple[SuccessFactorsConnector, _Token]:
    token = token or _Token()
    monkeypatch.setattr(httpx, "post", token)
    c = SuccessFactorsConnector()
    c.connect(_params(**kw))
    c._client = httpx.Client(base_url=HOST, headers=dict(c._client.headers), transport=httpx.MockTransport(handler))
    return c, token


def test_saml_bearer_posts_the_standard_sf_token_form(monkeypatch):
    c, token = _connected(monkeypatch, lambda r: httpx.Response(200, text="<edmx/>"))
    url, form = token.calls[0]
    assert url == HOST + "/oauth/token"  # derived from the data centre host when none is stored
    assert form["grant_type"] == "urn:ietf:params:oauth:grant-type:saml2-bearer"
    assert form["client_id"] == "APIKEY123" and form["company_id"] == "acmeT1"
    assert base64.b64decode(form["assertion"]).startswith(b"<saml2:Assertion")
    assert "client_secret" not in form and "private_key" not in form  # the key never leaves Meridian
    assert str(c._client.base_url).rstrip("/") == HOST and c._client.headers["Authorization"] == "Bearer tok-1"
    assert c.ping() is True


def test_idp_variant_gets_the_assertion_from_sf(monkeypatch):
    _, token = _connected(monkeypatch, lambda r: httpx.Response(200), auth="oauth2_saml_idp")
    (idp_url, idp), (tok_url, form) = token.calls
    assert idp_url == HOST + "/oauth/idp" and tok_url == HOST + "/oauth/token"
    assert idp == {"client_id": "APIKEY123", "user_id": "sfapi", "token_url": HOST + "/oauth/token",
                   "private_key": "".join(PEM.splitlines()[1:-1])}
    assert form["assertion"] == "SURQUEFTU0VSVElPTg=="


def test_missing_saml_fields_are_named(monkeypatch):
    monkeypatch.setattr(httpx, "post", lambda *a, **k: pytest.fail("no request without the fields"))
    with pytest.raises(SAPConnectorError, match="API user ID, private key"):
        SuccessFactorsConnector().connect(_params(username="", private_key=""))


def test_token_is_kept_until_it_expires_then_renewed(monkeypatch):
    c, token = _connected(monkeypatch, lambda r: httpx.Response(200, json={"d": {"results": []}}))
    c.read_entity_set("User")
    c.read_entity_set("User")
    assert token.n == 1
    c._token_expires_at = time.monotonic() - 1  # expiry reached
    c.read_entity_set("User")
    assert token.n == 2 and c._client.headers["Authorization"] == "Bearer tok-2"


def test_short_lived_token_is_renewed_ahead_of_expiry(monkeypatch):
    c, _ = _connected(monkeypatch, lambda r: httpx.Response(200), token=_Token(expires_in=100))
    assert c._token_expires_at - time.monotonic() <= 31  # never later than SF's expiry


def test_401_renews_the_token_once_and_retries(monkeypatch):
    seen: list[str] = []

    def handler(r):
        seen.append(r.headers["Authorization"])
        return httpx.Response(401) if r.headers["Authorization"] == "Bearer tok-1" else httpx.Response(200, text="<edmx/>")

    c, token = _connected(monkeypatch, handler)
    assert c.ping() is True  # ping has one attempt; the renewal does not use it up
    assert seen == ["Bearer tok-1", "Bearer tok-2"] and token.n == 2


def test_second_401_after_renewal_stops_all_requests(monkeypatch):
    calls: list[int] = []

    def handler(r):
        calls.append(1)
        return httpx.Response(401)

    c, token = _connected(monkeypatch, handler)
    with pytest.raises(SAPConnectorError, match="refused the sign-in"):
        c.read_entity_set("User")
    with pytest.raises(SAPConnectorError, match="refused the sign-in"):
        c.read_entity_set("User")
    assert len(calls) == 2 and token.n == 2  # one renewal, then the lockout guard sends nothing more


def test_refused_token_request_masks_the_key_and_token(monkeypatch):
    body = PEM.splitlines()[3] + " invalid_grant"
    monkeypatch.setattr(httpx, "post", _Token(status=401, body=body))
    with pytest.raises(SAPConnectorError, match="HTTP 401") as e:
        SuccessFactorsConnector().connect(_params())
    assert PEM.splitlines()[3] not in str(e.value) and "invalid_grant" in str(e.value)


def test_mask_hides_the_private_key_and_bearer_token(monkeypatch):
    c, _ = _connected(monkeypatch, lambda r: httpx.Response(200))
    text = f"{PEM} {''.join(PEM.splitlines()[1:-1])} Authorization: Bearer tok-1 {c._access_token}"
    masked = c._mask(text)
    assert "tok-1" not in masked and PEM.splitlines()[1] not in masked and "".join(PEM.splitlines()[1:-1]) not in masked


def test_basic_auth_still_works(monkeypatch):
    monkeypatch.setattr(httpx, "post", lambda *a, **k: pytest.fail("basic auth needs no token"))
    c = SuccessFactorsConnector()
    c.connect(_params(auth="basic", password="pw"))
    assert c._client.auth is not None and str(c._client.base_url).rstrip("/") == HOST


def test_token_form_is_url_encoded_standard_names_only(monkeypatch):
    _, token = _connected(monkeypatch, lambda r: httpx.Response(200))
    assert set(token.calls[0][1]) == {"client_id", "company_id", "grant_type", "assertion"}
    assert urllib.parse.urlencode(token.calls[0][1])  # plain form values
