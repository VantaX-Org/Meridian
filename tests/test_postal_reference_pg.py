"""Postal code reference lists against a real Postgres (MERIDIAN_TEST_DB_URL): migration 237's forced tenant policy on
config_snapshots, per-country replace, the load time per country, the audit row and tenant isolation."""
from __future__ import annotations

import os
from urllib.parse import urlparse, urlunparse

import pytest
from sqlalchemy import create_engine, text

from tests.m2_client import headers, make_client
from tests.m2_seed import seed_m2

pytestmark = pytest.mark.skipif(not os.environ.get("MERIDIAN_TEST_DB_URL"), reason="MERIDIAN_TEST_DB_URL not set")

ROLE, PW = "meridian_postal_rls_app", "postal_rls_app_pw"


@pytest.fixture(scope="module")
def owner():
    eng = create_engine(os.environ["MERIDIAN_TEST_DB_URL"])
    yield eng
    eng.dispose()


def q(owner, sql, **p):
    with owner.begin() as c:
        res = c.execute(text(sql), p)
        return res.fetchall() if res.returns_rows else []


def test_config_snapshots_rls_is_forced_with_one_tenant_isolation_policy(owner):
    forced = q(owner, "SELECT relrowsecurity AND relforcerowsecurity FROM pg_class WHERE relname = 'config_snapshots'")
    policies = q(owner, "SELECT policyname, qual, with_check FROM pg_policies WHERE tablename = 'config_snapshots'")
    assert forced == [(True,)]
    assert [p[0] for p in policies] == ["tenant_isolation"]
    assert "app.tenant_id" in policies[0][1] and "app.tenant_id" in policies[0][2]


def test_an_application_role_sees_only_its_tenants_reference_lists(owner):
    with owner.begin() as c:
        if c.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": ROLE}).first():
            c.execute(text(f"DROP OWNED BY {ROLE} CASCADE"))
        c.execute(text(f"DROP ROLE IF EXISTS {ROLE}"))
        c.execute(text(f"CREATE ROLE {ROLE} LOGIN PASSWORD '{PW}' NOSUPERUSER NOBYPASSRLS"))
        c.execute(text(f"GRANT USAGE ON SCHEMA public TO {ROLE}"))
        c.execute(text(f"GRANT ALL ON ALL TABLES IN SCHEMA public TO {ROLE}"))
    u = urlparse(os.environ["MERIDIAN_TEST_DB_URL"])
    app = create_engine(urlunparse((u.scheme, f"{ROLE}:{PW}@{u.hostname or ''}" + (f":{u.port}" if u.port else ""),
                                    u.path, u.params, u.query, u.fragment)))
    a, b = seed_m2(owner), seed_m2(owner)
    try:
        for s in (a, b):
            q(owner, "INSERT INTO config_snapshots (id, tenant_id, system_id, module, config_table, config_data, "
                     "record_count, source) VALUES (gen_random_uuid(), :t, :s, 'reference', 'REF_POSTAL', "
                     "'[{\"COUNTRY\": \"ZA\", \"POSTCODE\": \"2196\"}]', 1, 'reference')", t=s["tid"], s=s["ecc"])
        with app.begin() as c:
            assert c.execute(text("SELECT count(*) FROM config_snapshots")).scalar() == 0  # no tenant: nothing
            c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": a["tid"]})
            assert {r[0] for r in c.execute(text("SELECT tenant_id::text FROM config_snapshots"))} == {a["tid"]}
            n = c.execute(text("UPDATE config_snapshots SET record_count = 9 WHERE tenant_id = :t"), {"t": b["tid"]})
            assert n.rowcount == 0
        with pytest.raises(Exception, match="row-level security"), app.begin() as c:
            c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": a["tid"]})
            c.execute(text("INSERT INTO config_snapshots (id, tenant_id, system_id, module, config_table, config_data, "
                           "record_count, source) VALUES (gen_random_uuid(), :t, :s, 'reference', 'REF_BIC', '[]', 0, "
                           "'reference')"), {"t": b["tid"], "s": b["ecc"]})
    finally:
        app.dispose()
        with owner.begin() as c:
            c.execute(text(f"DROP OWNED BY {ROLE} CASCADE"))
            c.execute(text(f"DROP ROLE IF EXISTS {ROLE}"))


@pytest.mark.anyio
async def test_an_upload_replaces_its_countries_keeps_the_others_and_is_audited(owner, monkeypatch):
    s, other = seed_m2(owner), seed_m2(owner)
    deps, client = make_client(monkeypatch, s["tid"], s["user"])
    await deps.engine.dispose()
    base = f"/api/v1/systems/{s['ecc']}/reference"
    async with client:
        r = await client.post(f"{base}/postal-codes", headers=headers(),
                              content=b"country,postcode,city,region\nZA,2196,Sandton,GP\nZA,0700,Polokwane,LP\n"
                                      b"DE,10115,Berlin,11\n")
        assert r.status_code == 200, r.text
        first = r.json()
        assert first["records"] == 3 and first["countries"] == ["DE", "ZA"] and first["loaded_at"]
        assert {c["country"]: c["records"] for c in first["by_country"]} == {"DE": 1, "ZA": 2}
        de_loaded = next(c["loaded_at"] for c in first["by_country"] if c["country"] == "DE")
        # a second file for ZA only: ZA's rows are replaced, DE's stay with their own load time
        r = await client.post(f"{base}/postal-codes", headers=headers(), content=b"ZA,2196,Sandton,GP\n")
        assert r.status_code == 200, r.text
        assert {c["country"]: c["records"] for c in r.json()["by_country"]} == {"DE": 1, "ZA": 1}
        assert next(c["loaded_at"] for c in r.json()["by_country"] if c["country"] == "DE") == de_loaded
        assert r.json()["records"] == 2
        # a bad header stores nothing; a viewer cannot upload; another tenant's system is not found
        bad = await client.post(f"{base}/postal-codes", headers=headers(), content=b"postcode,country\n2196,ZA\n")
        assert bad.status_code == 400
        assert (await client.post(f"{base}/postal-codes", headers=headers("viewer"), content=b"ZA,1\n")).status_code == 403
        assert (await client.post(f"/api/v1/systems/{other['ecc']}/reference/postal-codes", headers=headers(),
                                  content=b"ZA,2196\n")).status_code == 404
        listed = (await client.get(base, headers=headers("viewer"))).json()
        assert [x["kind"] for x in listed] == ["postal-codes"] and listed[0]["records"] == 2
        # the merged list is capped, not just one upload: DE's row stays, so two more FR rows make 3 > 2
        monkeypatch.setattr("api.routes.system_objects._REF_MAX_ROWS", 2)
        full = await client.post(f"{base}/postal-codes", headers=headers(), content=b"FR,75001\nFR,75002\n")
        assert full.status_code == 413 and "already loaded" in full.json()["detail"]
        monkeypatch.setattr("api.routes.system_objects._REF_MAX_ROWS", 2_000_000)
    stored = q(owner, "SELECT e->>'COUNTRY', e->>'POSTCODE', e->>'CITY' FROM config_snapshots, "
                      "jsonb_array_elements(config_data) e WHERE tenant_id = :t AND config_table = 'REF_POSTAL' "
                      "ORDER BY 1, 2", t=s["tid"])
    assert [tuple(r) for r in stored] == [("DE", "10115", "Berlin"), ("ZA", "2196", "Sandton")]
    rows = q(owner, "SELECT entity_id, before_json, after_json FROM audit_log WHERE tenant_id = :t "
                    "AND action = 'reference_list.upload' ORDER BY created_at", t=s["tid"])
    assert [r[0] for r in rows] == [f"{s['ecc']}:postal-codes"] * 2
    assert rows[0][1] is None and rows[1][1] == {"records": 3}
    assert rows[1][2]["replaced_countries"] == ["ZA"] and rows[1][2]["records"] == 2 and rows[1][2]["loaded"] == 1
    assert q(owner, "SELECT count(*) FROM config_snapshots WHERE tenant_id = :t", t=other["tid"])[0][0] == 0
