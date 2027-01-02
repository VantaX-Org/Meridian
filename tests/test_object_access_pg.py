"""Object access against a real Postgres: a steward or analyst sees only the objects assigned to them.

Steward Bob is assigned material_master (a steward_assignments row), analyst Dan holds a module-scoped grant on
sd_customer_master, Eve has no assignment, Ann is an administrator. Every route family that returns object data is
asked for the customer object: runs, findings, failing records, exports, objects, work and Aletheia.

Runs with MERIDIAN_TEST_DB_URL (a throwaway database migrated to head); skipped otherwise.
"""
from __future__ import annotations

import json
import os
import uuid

import pytest
from sqlalchemy import create_engine, text

from api.services import object_access
from tests.m2_client import make_client
from tests.m2_seed import seed_m2

pytestmark = pytest.mark.skipif(not os.environ.get("MERIDIAN_TEST_DB_URL"), reason="MERIDIAN_TEST_DB_URL not set")

CUST = "sd_customer_master"
CUST_CHECK = next(r["rid"] for r in __import__("api.services.tenant_seed", fromlist=["x"]).rule_catalogue()
                  if r["module"] == CUST)
H = {"Authorization": "Bearer test-token"}
SF = "employee_central"


@pytest.fixture(scope="module")
def owner():
    eng = create_engine(os.environ["MERIDIAN_TEST_DB_URL"])
    yield eng
    eng.dispose()


@pytest.fixture(scope="module")
def world(owner):
    s = seed_m2(owner)
    tid, run = s["tid"], s["run"]
    eve = str(uuid.uuid4())
    with owner.begin() as c:
        c.execute(text("INSERT INTO users (id, tenant_id, email, name, role) VALUES (:u, :t, :e, 'Eve Analyst', 'analyst')"),
                  {"u": eve, "t": tid, "e": f"eve-{tid[:8]}@example.com"})
        c.execute(text("INSERT INTO findings (version_id, tenant_id, module, check_id, severity, dimension, affected_count, "
                       "total_count, details) VALUES (:v, :t, :m, :c, 'high', 'completeness', 2, 10, CAST('{}' AS jsonb))"),
                  {"v": run, "t": tid, "m": CUST, "c": CUST_CHECK})
        for k in ("C1", "C2"):
            c.execute(text("INSERT INTO finding_records (tenant_id, version_id, check_id, module, grain, record_key, field_values) "
                           "VALUES (:t, :v, :c, :m, 'KNA1', :k, CAST('{}' AS jsonb))"),
                      {"t": tid, "v": run, "c": CUST_CHECK, "m": CUST, "k": k})
        c.execute(text("UPDATE analysis_versions SET dqs_summary = dqs_summary || CAST(:s AS jsonb), "
                       "metadata = jsonb_set(metadata, '{modules}', (metadata->'modules') || CAST(:m AS jsonb)) WHERE id = :v"),
                  {"s": json.dumps({CUST: {"composite_score": 60.0}}), "m": json.dumps([CUST]), "v": run})
        c.execute(text("INSERT INTO steward_assignments (tenant_id, module, slice_kind, slice_value, steward_user_id, source) "
                       "VALUES (:t, 'material_master', 'plant', '3000', :u, 'manual')"), {"t": tid, "u": s["bob"]})
        c.execute(text("INSERT INTO user_role_scopes (tenant_id, user_id, module, role_key) VALUES (:t, :u, :m, 'analyst')"),
                  {"t": tid, "u": s["dan"], "m": CUST})
        # managers and auditors: Max (manager) and Aud (auditor) unassigned, Pia (programme_lead) assigned to SF
        for key, role in (("max", "manager"), ("aud", "auditor"), ("pia", "programme_lead")):
            s[key] = str(uuid.uuid4())
            c.execute(text("INSERT INTO users (id, tenant_id, email, name, role) VALUES (:u, :t, :e, :n, :r)"),
                      {"u": s[key], "t": tid, "e": f"{key}-{tid[:8]}@example.com", "n": key.title(), "r": role})
        c.execute(text("INSERT INTO steward_assignments (tenant_id, module, slice_kind, slice_value, steward_user_id, source) "
                       "VALUES (:t, :m, 'none', '', :u, 'manual')"), {"t": tid, "m": SF, "u": s["pia"]})
    s["eve"] = eve
    return s


async def _client(monkeypatch, tid: str, sub: str, role: str):
    deps, client = make_client(monkeypatch, tid, sub)
    monkeypatch.delenv("MERIDIAN_DEV_ROLE_HEADER", raising=False)
    monkeypatch.setattr("api.middleware.local_auth.decode_access_token",
                        lambda *_a, **_k: {"sub": sub, "email": f"{sub}@example.com", "role": role, "tenant_id": tid})
    object_access._cache.clear()
    await deps.engine.dispose()
    return client


def _modules(payload) -> set[str]:
    """Every module named anywhere in a JSON answer."""
    out: set[str] = set()

    def walk(n):
        if isinstance(n, dict):
            for k, v in n.items():
                # a module under an object key; the same keys also carry SAP names (a rule's "object": "LAND1")
                if k in object_access._ITEM_KEYS and isinstance(v, str) and v in object_access.known_modules():
                    out.add(v)
                if k in object_access.known_modules():
                    out.add(k)
                walk(v)
        elif isinstance(n, list):
            for x in n:
                walk(x)
    walk(payload)
    return out


@pytest.mark.anyio
async def test_steward_sees_only_material(world, monkeypatch):
    tid, run = world["tid"], world["run"]
    c = await _client(monkeypatch, tid, world["bob"], "steward")
    async with c:
        assert await object_access.allowed_modules(tid, world["bob"]) == {"material_master"}

        # direct access to the customer object answers 403 in every route family
        for path, params in (
            ("/api/v1/findings", {"version_id": run, "module": CUST}),
            ("/api/v1/findings", {"version_id": run, "check_id": CUST_CHECK}),
            (f"/api/v1/findings/rules/{CUST_CHECK}/records", {"version_id": run}),
            ("/api/v1/findings/export", {"version_id": run, "module": CUST, "format": "csv"}),
            ("/api/v1/runs/export", {"module": CUST, "format": "csv"}),
            (f"/api/v1/objects/{CUST}", {}),
            (f"/api/v1/objects/{CUST}/export", {}),
            ("/api/v1/versions", {"module": CUST}),
            ("/api/v1/work/export", {"module": CUST}),
        ):
            r = await c.get(path, params=params, headers=H)
            assert r.status_code == 403, (path, params, r.status_code, r.text[:200])
        r = await c.post("/api/v1/assistant/ask", json={"question": "why?", "module": CUST}, headers=H)
        assert r.status_code == 403, r.text

        # lists are filtered: the run's findings carry material only
        r = await c.get("/api/v1/findings", params={"version_id": run, "limit": 200}, headers=H)
        assert r.status_code == 200, r.text
        mods = _modules(r.json())
        assert CUST not in mods and "fi_gl" not in mods and "material_master" in mods
        r = await c.get(f"/api/v1/versions/{run}", headers=H)
        if r.status_code == 200:
            assert CUST not in _modules(r.json())

        # an export without an object filter keeps working, scoped to the caller's objects
        r = await c.get("/api/v1/runs/export", params={"format": "csv"}, headers=H)
        assert r.status_code == 200, r.text[:200]
        r = await c.get("/api/v1/findings/export", params={"version_id": run, "module": "material_master", "format": "csv"}, headers=H)
        assert r.status_code == 200, r.text[:200]
        assert CUST_CHECK not in r.text


@pytest.mark.anyio
async def test_analyst_grant_opens_customer_only(world, monkeypatch):
    tid, run = world["tid"], world["run"]
    c = await _client(monkeypatch, tid, world["dan"], "viewer")
    async with c:
        assert await object_access.allowed_modules(tid, world["dan"]) == {CUST}
        r = await c.get(f"/api/v1/findings/rules/{CUST_CHECK}/records", params={"version_id": run}, headers=H)
        assert r.status_code == 200, r.text
        r = await c.get("/api/v1/findings", params={"version_id": run, "limit": 200}, headers=H)
        assert r.status_code == 200 and _modules(r.json()) <= {CUST}
        assert (await c.get("/api/v1/findings", params={"version_id": run, "module": "material_master"},
                            headers=H)).status_code == 403


@pytest.mark.anyio
async def test_admin_sees_every_object(world, monkeypatch):
    tid, run = world["tid"], world["run"]
    c = await _client(monkeypatch, tid, world["user"], "admin")
    async with c:
        assert await object_access.allowed_modules(tid, world["user"]) is None
        r = await c.get("/api/v1/findings", params={"version_id": run, "limit": 200}, headers=H)
        assert r.status_code == 200
        assert {CUST, "material_master", "fi_gl"} <= _modules(r.json())
        r = await c.get(f"/api/v1/findings/rules/{CUST_CHECK}/records", params={"version_id": run}, headers=H)
        assert r.status_code == 200
        r = await c.get("/api/v1/findings/export", params={"version_id": run, "module": CUST, "format": "csv"}, headers=H)
        assert r.status_code == 200 and CUST_CHECK in r.text


@pytest.mark.anyio
async def test_unassigned_user_sees_nothing(world, monkeypatch):
    tid, run = world["tid"], world["run"]
    c = await _client(monkeypatch, tid, world["eve"], "analyst")
    async with c:
        assert await object_access.allowed_modules(tid, world["eve"]) == frozenset()
        r = await c.get("/api/v1/findings", params={"version_id": run, "limit": 200}, headers=H)
        assert r.status_code in (200, 403)
        if r.status_code == 200:
            assert not (_modules(r.json()) & object_access.known_modules())
        for path, params in (("/api/v1/findings/export", {"version_id": run, "format": "csv"}),
                             ("/api/v1/runs/export", {"format": "csv"}),
                             ("/api/v1/objects/material_master", {})):
            assert (await c.get(path, params=params, headers=H)).status_code == 403, path


def test_filter_json_and_module_of():
    allowed = frozenset({"material_master"})
    assert object_access.module_of("material_master:R1") == "material_master"
    assert object_access.module_of("MM014") == "material_master"
    assert object_access.module_of("nothing") is None
    out = object_access.filter_json({"items": [{"module": "material_master"}, {"module": CUST}],
                                     "by_module": {"material_master": 1, CUST: 2}, "modules": ["material_master", CUST]},
                                    allowed)
    assert out == {"items": [{"module": "material_master"}], "by_module": {"material_master": 1},
                   "modules": ["material_master"]}
    with pytest.raises(object_access._Deny):
        object_access.filter_json({"module": CUST, "score": 1}, allowed)


@pytest.mark.anyio
@pytest.mark.parametrize("who,role", [("max", "manager"), ("aud", "auditor")])
async def test_unassigned_manager_or_auditor_reads_all_but_successfactors(world, monkeypatch, who, role):
    tid, run = world["tid"], world["run"]
    c = await _client(monkeypatch, tid, world[who], role)
    async with c:
        read = await object_access.allowed_modules(tid, world[who])
        assert {CUST, "material_master"} <= read and not (read & object_access.sf_modules())
        for mod in (CUST, "material_master"):
            r = await c.get("/api/v1/findings", params={"version_id": run, "module": mod}, headers=H)
            assert r.status_code == 200, (mod, r.text[:200])
        r = await c.get(f"/api/v1/findings/rules/{CUST_CHECK}/records", params={"version_id": run}, headers=H)
        assert r.status_code == 200, r.text[:200]
        r = await c.get("/api/v1/findings", params={"version_id": run, "limit": 200}, headers=H)
        assert r.status_code == 200 and {CUST, "material_master"} <= _modules(r.json())
        for path, params in (("/api/v1/findings", {"version_id": run, "module": SF}),
                             (f"/api/v1/objects/{SF}", {}), (f"/api/v1/objects/{SF}/export", {})):
            assert (await c.get(path, params=params, headers=H)).status_code in (403, 404), path
        r = await c.post("/api/v1/assistant/ask", json={"question": "why?", "module": SF}, headers=H)
        assert r.status_code == 403, r.text


@pytest.mark.anyio
async def test_unassigned_manager_cannot_write(world, monkeypatch):
    tid = world["tid"]
    c = await _client(monkeypatch, tid, world["max"], "manager")
    async with c:
        r = await c.post("/api/v1/migration/templates/material_master", headers=H,
                         files={"file": ("t.xlsx", b"x", "application/octet-stream")})
        assert r.status_code == 403 and r.json()["detail"]["error"] == "object_not_assigned", r.text[:200]


@pytest.mark.anyio
async def test_manager_assigned_to_sf_reads_and_writes_sf(world, monkeypatch):
    tid, run = world["tid"], world["run"]
    c = await _client(monkeypatch, tid, world["pia"], "programme_lead")
    async with c:
        acc = await object_access.access_sets(tid, world["pia"])
        assert acc is not None and SF in acc[0] and acc[1] == {SF}
        assert not (acc[0] & (object_access.sf_modules() - {SF}))
        r = await c.get("/api/v1/findings", params={"version_id": run, "module": SF}, headers=H)
        assert r.status_code == 200, r.text[:200]
        r = await c.post(f"/api/v1/migration/templates/{SF}", headers=H,
                         files={"file": ("t.xlsx", b"x", "application/octet-stream")})
        assert r.status_code != 403, r.text[:200]  # past the write guard (the bad file is refused later)
        r = await c.post("/api/v1/migration/templates/material_master", headers=H,
                         files={"file": ("t.xlsx", b"x", "application/octet-stream")})
        assert r.status_code == 403, r.text[:200]  # material is read only for her


def test_write_denied_rules():
    from types import SimpleNamespace

    def req(read, write, named=()):
        return SimpleNamespace(state=SimpleNamespace(object_scope=read, object_write_scope=write, object_named=named))
    reader = frozenset({CUST, "material_master"})
    assert object_access.write_denied(req(reader, frozenset()), "apply")
    assert not object_access.write_denied(req(reader, frozenset()), "view")
    assert not object_access.write_denied(req(reader, frozenset()), "export")
    assert object_access.write_denied(req(reader | {SF}, frozenset({SF}), (CUST,)), "apply")
    assert not object_access.write_denied(req(reader | {SF}, frozenset({SF}), (SF,)), "apply")
    assert not object_access.write_denied(req(frozenset({CUST}), frozenset({CUST}), (CUST,)), "apply")  # steward
    assert not object_access.write_denied(SimpleNamespace(state=SimpleNamespace()), "apply")  # admin
    assert "employee_central" in object_access.sf_modules() and CUST not in object_access.sf_modules()
    assert "hcm" in object_access.sf_modules()
