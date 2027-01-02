"""The systems API stores and sends the SuccessFactors SAML bearer fields: base URL normalised to the data centre host,
the private key encrypted like the other secrets and asked for again on an endpoint change, and passed to the
connector. Mocked database and connector only."""

import uuid

import pytest
from fastapi import HTTPException

from api.deps import Tenant
from api.routes.systems import UpdateSystemRequest, _missing_secrets, _needed_secrets, _sf_urls, update_system

TENANT = Tenant(uuid.uuid4(), "Acme", [])
SID = str(uuid.uuid4())
HOST = "https://api2.successfactors.eu"


def test_sf_urls_normalise_and_refuse():
    assert _sf_urls("successfactors", HOST + "/odata/v2/", None) == {"base_url": HOST}
    assert _sf_urls("btp", "https://anything.example/x", None) == {}  # other types unchanged
    assert _sf_urls("successfactors", None, "") == {}  # not sent / cleared stays as is
    for bad in ("http://api2.successfactors.eu", "https://evil.example.com"):
        with pytest.raises(HTTPException) as e:
            _sf_urls("successfactors", bad, None)
        assert e.value.status_code == 400
    with pytest.raises(HTTPException):
        _sf_urls("successfactors", HOST, "https://evil.example.com/oauth/token")


def test_saml_needs_client_id_and_private_key():
    assert _needed_secrets("successfactors", "oauth2_saml") == ("client_id", "private_key")
    assert _needed_secrets("successfactors", "oauth2_saml_idp") == ("client_id", "private_key")
    assert _needed_secrets("successfactors", "basic") == ("password",)
    stored = {"client_id": "enc", "private_key": "enc"}
    assert _missing_secrets(stored, "successfactors", "oauth2_saml", {"client_id": "x"}) == ["private_key"]


class _Res:
    def __init__(self, row):
        self.row = row

    def fetchone(self):
        return self.row


class _DB:
    def __init__(self):
        self.calls: list[tuple[str, dict | None]] = []

    async def execute(self, stmt, params=None):
        sql = " ".join(str(stmt).split())
        self.calls.append((sql, params))
        if "client_id_encrypted" in sql and sql.startswith("SELECT"):  # _stored_connection
            return _Res(("successfactors", "oauth2_saml", "enc-id", None, None, None, None, None, None, HOST, None,
                         None, False, None, None, None, "enc-key"))
        return _Res((SID, "SF", "successfactors", None, None, None, "sfapi", HOST, "acme", "oauth2_saml", None, "PRD",
                     True, "2026-01-01", "2026-01-02", "source", None, None, "table_reader", None, None, False, None,
                     None, None, None))

    async def commit(self):
        pass


@pytest.fixture(autouse=True)
def _plain_encrypt(monkeypatch):
    import api.services.credential_store as store
    monkeypatch.setattr(store, "encrypt_password", lambda tid, value: f"enc:{value}")


async def _update(db, **body):
    return await update_system(SID, UpdateSystemRequest(**body), request=None, db=db, tenant=TENANT, role="admin")


@pytest.mark.asyncio
async def test_new_private_key_is_stored_encrypted():
    db = _DB()
    await _update(db, credentials={"private_key": "-----BEGIN PRIVATE KEY-----\nABC\n-----END PRIVATE KEY-----"})
    upd = next(p for sql, p in db.calls if "private_key_encrypted = :private_key_encrypted" in sql)
    assert upd["private_key_encrypted"].startswith("enc:-----BEGIN PRIVATE KEY")


@pytest.mark.asyncio
async def test_base_url_is_normalised_and_same_host_needs_no_secrets():
    db = _DB()
    await _update(db, base_url=HOST + "/odata/v2/")  # same host once normalised: not an endpoint change
    upd = next(p for sql, p in db.calls if sql.startswith("UPDATE sap_systems SET") and p and "base_url" in p)
    assert upd["base_url"] == HOST


@pytest.mark.asyncio
async def test_moving_to_another_data_centre_needs_the_key_again():
    with pytest.raises(HTTPException) as e:
        await _update(_DB(), base_url="https://api17.sapsf.com", credentials={"client_id": "K"})
    assert e.value.status_code == 422 and "private key" in e.value.detail


def test_connector_receives_the_private_key_and_user(monkeypatch):
    from api.services.connectivity_manager import connect_sap_system
    from sap.successfactors import SuccessFactorsConnector

    got = {}
    monkeypatch.setattr(SuccessFactorsConnector, "connect", lambda self, p: got.setdefault("p", p))
    connect_sap_system("successfactors", {"base_url": HOST, "company_id": "acme", "auth_type": "oauth2_saml",
                                          "username": "sfapi", "client_id": "K", "private_key": "PEM"})
    assert got["p"].private_key == "PEM" and got["p"].username == "sfapi" and got["p"].auth_type == "oauth2_saml"
