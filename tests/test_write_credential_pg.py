"""The separate SAP write credential (api/services/write_credential.py, migration 268) on a real Postgres: the system
page routes (step-up, separation from the extraction user, rotation, removal, audit without a secret), the gate's
write parameters (the write user in, the read credential never opened), the approval binding to the write user's
name, the endpoint change that drops it, and reseal_all moving it to a new data key."""
import os
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from api.services import live_write_gate as gate
from api.services import write_credential as wc
from tests.write_credential_fixture import add_write_credential

pytestmark = pytest.mark.skipif(not os.getenv("MERIDIAN_TEST_DB_URL"), reason="requires MERIDIAN_TEST_DB_URL")

ADMIN = {"X-User-Role": "admin", "Authorization": "Bearer t"}
STEWARD = {"X-User-Role": "steward", "Authorization": "Bearer t"}


@pytest.fixture
def engine():
    eng = create_engine(os.environ["MERIDIAN_TEST_DB_URL"])
    yield eng
    eng.dispose()


@pytest.fixture
def world(engine):
    """A tenant with an ECC system (extraction user READER, a read password that does not decrypt), an S/4HANA Cloud
    system on OAuth client credentials and a SuccessFactors system on SAML."""
    tid, ecc, cloud, sf = (str(uuid.uuid4()) for _ in range(4))
    with engine.begin() as c:
        c.execute(text("INSERT INTO tenants (id, name, jwt_secret) VALUES (:id, :id, 'signing')"), {"id": tid})
        c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tid})
        c.execute(text("INSERT INTO sap_systems (id, tenant_id, name, system_type, host, client, sysnr, username, "
                       "environment) VALUES (:s, :t, 'ECC', 'ecc', 'h1', '100', '00', 'READER', 'QAS')"),
                  {"s": ecc, "t": tid})
        c.execute(text("INSERT INTO system_credentials (id, system_id, encrypted_password) "
                       "VALUES (gen_random_uuid(), :s, 'not-a-ciphertext')"), {"s": ecc})
        c.execute(text("INSERT INTO sap_systems (id, tenant_id, name, system_type, base_url, token_url, auth_type, "
                       "environment) VALUES (:s, :t, 'S4C', 's4hana_cloud', 'https://my.s4.example', "
                       "'https://my.s4.example/oauth/token', 'oauth2_client_credentials', 'QAS')"), {"s": cloud, "t": tid})
        c.execute(text("INSERT INTO sap_systems (id, tenant_id, name, system_type, base_url, company_id, auth_type, "
                       "username, environment) VALUES (:s, :t, 'SF', 'successfactors', 'https://api.sf.example', "
                       "'ACME', 'oauth2_saml', 'sfapi', 'QAS')"), {"s": sf, "t": tid})
    yield {"tid": tid, "ecc": ecc, "cloud": cloud, "sf": sf}
    with engine.begin() as c:
        c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tid})
        c.execute(text("SET LOCAL app.audit_purge = 'on'"))
        c.execute(text("DELETE FROM audit_log WHERE tenant_id = :t"), {"t": tid})
        c.execute(text("DELETE FROM sap_systems WHERE tenant_id = :t"), {"t": tid})
        c.execute(text("DELETE FROM tenants WHERE id = :t"), {"t": tid})


def _session(engine, tid):  # type: ignore[no-untyped-def]
    s = Session(engine)
    s.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": tid})
    return s


def test_a_write_logs_on_with_the_write_user_and_never_opens_the_read_credential(engine, world):
    tid = world["tid"]
    with _session(engine, tid) as s:
        with pytest.raises(gate.LiveWriteRefused) as e:
            wc.write_params(s, tid, world["ecc"])
        assert (e.value.status, e.value.code, e.value.detail) == (409, "credential", wc.NO_WRITE_CREDENTIAL)
    with engine.begin() as c:
        add_write_credential(c, tid, world["ecc"], "WRITER", {"password": "write-pw"})
        add_write_credential(c, tid, world["cloud"], "", {"client_id": "write-client", "client_secret": "write-secret"})
        add_write_credential(c, tid, world["sf"], "sfwrite", {"client_id": "sf-key", "private_key": "PEM"})
    with _session(engine, tid) as s:
        # the read password is not a ciphertext: opening it would raise, so this proves it is never opened
        p = wc.write_params(s, tid, world["ecc"])
        assert (p["user"], p["password"], p["host"], p["client"], p["system_type"]) == ("WRITER", "write-pw", "h1", "100", "ecc")
        conn_params = wc.rfc_params(p)
        assert (conn_params.user, conn_params.password) == ("WRITER", "write-pw")
        p = wc.write_params(s, tid, world["cloud"])
        assert (p["client_id"], p["client_secret"], p["base_url"]) == ("write-client", "write-secret", "https://my.s4.example")
        p = wc.write_params(s, tid, world["sf"])
        assert (p["username"], p["client_id"], p["private_key"], p["company_id"]) == ("sfwrite", "sf-key", "PEM", "ACME")
        with pytest.raises(gate.LiveWriteRefused) as e:  # no staging part
            wc.write_params(s, tid, world["ecc"], "staging")
        assert e.value.detail == wc.NO_STAGING_WRITE
        # the gate reads the credential with the target and refuses a system without one before any connection
        row = gate.target_row(s, tid, world["ecc"])
        assert row["write_credential"] and row["write_username"] == "WRITER"
        s.execute(text("DELETE FROM system_write_credentials WHERE system_id = :s"), {"s": world["cloud"]})
        assert gate.target_row(s, tid, world["cloud"])["write_credential"] is False
        s.rollback()


def test_a_credential_set_for_another_sign_in_method_or_another_key_is_refused(engine, world, monkeypatch):
    tid = world["tid"]
    with engine.begin() as c:
        add_write_credential(c, tid, world["cloud"], "", {"password": "only-a-password"})  # OAuth needs a client
    with _session(engine, tid) as s:
        with pytest.raises(gate.LiveWriteRefused) as e:
            wc.write_params(s, tid, world["cloud"])
        assert e.value.detail == wc.NO_WRITE_CREDENTIAL
    with engine.begin() as c:
        c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tid})
        c.execute(text("UPDATE system_write_credentials SET secret_sealed = 'garbage' WHERE system_id = :s"),
                  {"s": world["cloud"]})
    with _session(engine, tid) as s:
        with pytest.raises(gate.LiveWriteRefused) as e:
            wc.write_params(s, tid, world["cloud"])
        assert e.value.detail == wc.UNREADABLE


def test_the_approval_binds_the_write_user_name_not_its_password(engine, world):
    tid, sid = world["tid"], world["ecc"]
    with engine.begin() as c:
        add_write_credential(c, tid, sid, "WRITER", {"password": "one"})
    with _session(engine, tid) as s:
        bound = gate.fingerprint(gate.target_row(s, tid, sid))
    with engine.begin() as c:
        add_write_credential(c, tid, sid, "WRITER", {"password": "rotated"})
    with _session(engine, tid) as s:
        assert gate.fingerprint(gate.target_row(s, tid, sid)) == bound
    with engine.begin() as c:
        add_write_credential(c, tid, sid, "OTHER_WRITER", {"password": "two"})
    with _session(engine, tid) as s:
        assert gate.fingerprint(gate.target_row(s, tid, sid)) != bound


def test_reseal_all_moves_the_write_credential_to_the_data_key(engine, world, monkeypatch):
    from cryptography.fernet import Fernet

    from api.services import crypto

    tid, sid = world["tid"], world["ecc"]
    monkeypatch.delenv("MERIDIAN_DATA_KEY", raising=False)
    with engine.begin() as c:  # sealed with the legacy jwt-derived key: no data key yet
        add_write_credential(c, tid, sid, "WRITER", {"password": "pw"})
    monkeypatch.setenv("MERIDIAN_DATA_KEY", "a-long-random-data-key-for-this-test")
    tenants_before: dict = {}
    with engine.connect() as c:  # reseal_all touches every tenant: put the others back afterwards
        tenants_before = {r[0]: r[1] for r in c.execute(text("SELECT id::text, jwt_secret FROM tenants")).fetchall()}
    try:
        assert crypto.reseal_all(engine) >= 1
        with engine.begin() as c:
            c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tid})
            sealed = c.execute(text("SELECT secret_sealed FROM system_write_credentials WHERE system_id = :s"),
                               {"s": sid}).scalar()
        key = crypto._data_fernets()[0]
        assert isinstance(key, Fernet) and key.decrypt(sealed.encode())  # on the data key now
        with _session(engine, tid) as s:
            assert wc.write_params(s, tid, sid)["password"] == "pw"
    finally:
        with engine.begin() as c:
            for t, v in tenants_before.items():
                c.execute(text("UPDATE tenants SET jwt_secret = :v WHERE id = CAST(:t AS uuid)"), {"v": v, "t": t})


@pytest.mark.anyio
async def test_the_system_page_sets_rotates_and_removes_it(engine, world, monkeypatch):
    from httpx import ASGITransport, AsyncClient

    from api import deps as api_deps
    from api.main import app
    from tests.route_auth import patch_tenant

    tid, sid = world["tid"], world["ecc"]
    patch_tenant(monkeypatch, tid)
    monkeypatch.setattr("api.middleware.audit._insert_audit_row", lambda row: None)
    path = f"/api/v1/systems/{sid}/write-credential"
    await api_deps.engine.dispose()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        state = (await c.get(path, headers=STEWARD)).json()
        assert (state["set"], state["needs_username"], state["needed"], state["read_username"]) == \
            (False, True, ["password"], "READER")
        assert (await c.put(path, json={"username": "W", "password": "x"}, headers=STEWARD)).status_code == 403
        # the extraction user cannot be the write user, in any case
        r = await c.put(path, json={"username": "reader", "password": "x"}, headers=ADMIN)
        assert r.status_code == 422 and "different SAP user" in r.json()["detail"]
        r = await c.put(path, json={"username": "WRITER"}, headers=ADMIN)
        assert r.status_code == 422 and "password" in r.json()["detail"]
        r = await c.put(path, json={"username": "WRITER", "password": "first-pw"}, headers=ADMIN)
        assert r.status_code == 200, r.text
        body = r.json()
        assert (body["set"], body["username"], body["stored"]) == (True, "WRITER", ["password"])
        assert "first-pw" not in r.text
        # rotation: the password alone, the user stays
        r = await c.put(path, json={"password": "second-pw"}, headers=ADMIN)
        assert r.status_code == 200 and r.json()["username"] == "WRITER"
        with _session(engine, tid) as s:
            assert wc.write_params(s, tid, sid)["password"] == "second-pw"
        # a new user needs its own password
        r = await c.put(path, json={"username": "WRITER2"}, headers=ADMIN)
        assert r.status_code == 422
        # no staging schema on this system: no staging write user
        r = await c.put(path, json={"staging_user": "MIGW", "staging_password": "s"}, headers=ADMIN)
        assert r.status_code == 422 and "staging schema" in r.json()["detail"]
        # a step-up older than five minutes is refused before anything is stored
        monkeypatch.setattr("api.services.step_up.step_up_fresh", lambda claims: False)  # conftest turns it on
        r = await c.put(path, json={"password": "third"}, headers=ADMIN)
        assert r.status_code == 401 and r.headers.get("X-Meridian-Step-Up") == "required"
        monkeypatch.setattr("api.services.step_up.step_up_fresh", lambda claims: True)
        with _session(engine, tid) as s:
            assert wc.write_params(s, tid, sid)["password"] == "second-pw"
        r = await c.delete(path, headers=ADMIN)
        assert r.status_code == 200 and r.json()["set"] is False
        assert (await c.get("/api/v1/systems/not-a-uuid/write-credential", headers=ADMIN)).status_code == 404
    with engine.begin() as c:
        c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tid})
        rows = c.execute(text("SELECT before_json::text, after_json::text FROM audit_log WHERE tenant_id = :t AND "
                              "action = 'write_credential' ORDER BY created_at"), {"t": tid}).fetchall()
    assert len(rows) == 3  # set, rotate, remove
    assert not any(pw in (b or "") + (a or "") for b, a in rows for pw in ("first-pw", "second-pw"))
    assert '"rotated": ["password"]' in rows[1][1]


@pytest.mark.anyio
async def test_a_new_endpoint_drops_the_write_credential(engine, world, monkeypatch):
    from httpx import ASGITransport, AsyncClient

    from api import deps as api_deps
    from api.main import app
    from tests.route_auth import patch_tenant

    tid, sid = world["tid"], world["ecc"]
    with engine.begin() as c:
        add_write_credential(c, tid, sid, "WRITER", {"password": "pw"})
    monkeypatch.setenv("CREDENTIAL_MASTER_KEY", "test-master-key")
    patch_tenant(monkeypatch, tid)
    monkeypatch.setattr("api.middleware.audit._insert_audit_row", lambda row: None)
    await api_deps.engine.dispose()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        r = await c.put(f"/api/v1/systems/{sid}", json={"host": "attacker.example", "credentials": {"password": "n"}},
                        headers=ADMIN)
        assert r.status_code == 200, r.text
        state = (await c.get(f"/api/v1/systems/{sid}/write-credential", headers=ADMIN)).json()
        assert state["set"] is False  # the stored write secret never goes to the new host


def test_a_create_through_the_gateway_logs_on_with_the_write_user(engine, world, monkeypatch):
    """api/services/change_requests.target_gateway: the S/4HANA on-premise Gateway used for a create takes the write
    credential, like the RFC connection the gate opened; without one it is not set up at all."""
    from api.services import change_requests as crs

    tid, sid = world["tid"], str(uuid.uuid4())
    with engine.begin() as c:
        c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tid})
        c.execute(text("INSERT INTO sap_systems (id, tenant_id, name, system_type, host, client, sysnr, base_url, "
                       "username, environment) VALUES (:s, :t, 'S4', 's4hana_onprem', 'h4', '100', '00', "
                       "'https://gw.example', 'READER', 'QAS')"), {"s": sid, "t": tid})
    seen: list[dict] = []
    monkeypatch.setattr("api.services.connectivity_manager.connect_onprem_odata", lambda p: seen.append(dict(p)) or "gw")
    with _session(engine, tid) as s:
        assert crs.target_gateway(s, tid, sid) == ("s4hana_onprem", None) and seen == []
    with engine.begin() as c:
        add_write_credential(c, tid, sid, "WRITER", {"password": "write-pw"})
    with _session(engine, tid) as s:
        assert crs.target_gateway(s, tid, sid) == ("s4hana_onprem", "gw")
    assert (seen[0]["user"], seen[0]["password"], seen[0]["base_url"]) == ("WRITER", "write-pw", "https://gw.example")
