"""Manual and Auto cleansing modes, steward routing and allocation within a team, against a real Postgres.

Auto mode accepts only high-confidence rule proposals that carry a value; every other fix is held and routed to
the steward for its data type. A steward allocates held fixes only to themselves or to people who report to them
(users.manager_id, any depth); an outsider gets 403. Undo takes back auto acceptances and keeps a person's own.

Runs with MERIDIAN_TEST_DB_URL (a throwaway database; see tests/test_rls_integration.py); skipped otherwise.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import Engine

from tests.test_rbac_escalation_pg import _grant, _tenant, owner, pytestmark  # noqa: F401  (owner is a fixture)
from tests.test_steward_lifecycle_pg import _sql

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from httpx import AsyncClient


def _serve(owner: Engine, monkeypatch: pytest.MonkeyPatch, tid: str,
           scenario: Callable[[AsyncClient], Awaitable[None]]) -> None:
    """The cleansing router over the real database; x-test-uid is the caller."""
    import asyncio

    from fastapi import FastAPI, Request
    from httpx import ASGITransport, AsyncClient
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from starlette.middleware.base import BaseHTTPMiddleware

    from api.deps import Tenant, get_db, get_tenant
    from api.routes.cleansing_mode import router

    import api.middleware.cache as cache

    monkeypatch.delenv("MERIDIAN_DEV_ROLE_HEADER", raising=False)
    monkeypatch.setattr(cache, "_memo", {})
    monkeypatch.setattr("api.routes.licence.get_cached_manifest", lambda: {})
    aeng = create_async_engine(owner.url.set(drivername="postgresql+asyncpg"))
    factory = async_sessionmaker(aeng, expire_on_commit=False)

    async def _db():
        async with factory() as s:
            yield s

    async def _as_user(request: Request, call_next):
        request.state.local_user_id = request.headers.get("x-test-uid")
        return await call_next(request)

    api = FastAPI()
    api.include_router(router)
    api.add_middleware(BaseHTTPMiddleware, dispatch=_as_user)
    api.dependency_overrides[get_db] = _db
    api.dependency_overrides[get_tenant] = lambda: Tenant(uuid.UUID(tid), "Modes", [])

    async def main() -> None:
        try:
            async with AsyncClient(transport=ASGITransport(app=api), base_url="http://test") as c:
                await scenario(c)
        finally:
            await aeng.dispose()

    asyncio.run(main())


def _org(owner: Engine) -> tuple[str, dict[str, str]]:
    """lead (steward) <- member <- sub; outsider reports to nobody; admin approves modes."""
    roles = {"admin": "admin", "lead": "data_steward", "member": "data_steward", "sub": "analyst",
             "outsider": "data_steward"}
    tid, u = _tenant(owner, roles)
    for name, role in roles.items():
        _grant(owner, tid, u[name], role)
    _sql(owner, "UPDATE users SET manager_id = :m WHERE id = :u", m=u["lead"], u=u["member"])
    _sql(owner, "UPDATE users SET manager_id = :m WHERE id = :u", m=u["member"], u=u["sub"])
    _sql(owner, "INSERT INTO steward_assignments (tenant_id, module, slice_kind, slice_value, steward_user_id) "
                "VALUES (:t, 'employee_central', 'none', '*', :s)", t=tid, s=u["lead"])
    return tid, u


def _batch(owner: Engine, tid: str) -> tuple[str, dict[str, str]]:
    """A draft batch: one auto-eligible proposal, one medium proposal, one blank high proposal, one other rule."""
    bid = str(_sql(owner, "INSERT INTO remediation_batches (tenant_id, name, status) VALUES (:t, 'Modes', 'draft') "
                          "RETURNING id", t=tid)[0][0])
    rows = {"ok": ("EC_A", "u1", "ZA", "high"), "medium": ("EC_A", "u2", "ZA", "medium"),
            "blank": ("EC_A", "u3", "", "high"), "manual_rule": ("EC_B", "u4", "NA", "high")}
    ids = {}
    for k, (check, key, value, conf) in rows.items():
        ids[k] = str(_sql(owner, "INSERT INTO remediation_items (tenant_id, batch_id, scope, module, check_id, "
                                 "record_key, field, proposed_value, proposal_source, confidence) VALUES "
                                 "(:t, :b, 'sys', 'employee_central', :c, :k, 'country', :v, 'rule', :cf) "
                                 "RETURNING id", t=tid, b=bid, c=check, k=key, v=value, cf=conf)[0][0])
    return bid, ids


def test_auto_mode_routing_allocation_and_undo(owner: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    from sqlalchemy.orm import Session

    from api.services.cleansing_mode import apply_mode

    tid, u = _org(owner)

    async def set_modes(c: AsyncClient) -> None:
        h = {"x-test-uid": u["admin"]}
        assert (await c.put("/api/v1/cleansing/modes", headers=h,
                            json={"module": "employee_central", "mode": "auto"})).status_code == 200
        assert (await c.put("/api/v1/cleansing/modes", headers=h,
                            json={"module": "employee_central", "rule_id": "EC_B", "mode": "manual"})).status_code == 200
        r = (await c.get("/api/v1/cleansing/modes", headers=h)).json()
        assert [(m["rule_id"], m["mode"]) for m in r["modes"]] == [(None, "auto"), ("EC_B", "manual")]
        # a steward may not switch a mode
        assert (await c.put("/api/v1/cleansing/modes", headers={"x-test-uid": u["member"]},
                            json={"module": "employee_central", "mode": "manual"})).status_code == 403

    _serve(owner, monkeypatch, tid, set_modes)

    bid, ids = _batch(owner, tid)
    with Session(owner) as s:
        s.execute(__import__("sqlalchemy").text("SELECT set_config('app.tenant_id', :t, false)"), {"t": tid})
        out = apply_mode(s, tid, bid)
        s.commit()
    ab = out.pop("auto_batch_id")
    assert ab and ab != bid  # the auto-accepted fix leaves for its own batch, which one steward approves
    assert out == {"auto_accepted": 1, "held": 3, "routed": 3, "unrouted": 0}
    assert [r[0] for r in _sql(owner, "SELECT id::text FROM remediation_items WHERE batch_id = :b", b=ab)] == [ids["ok"]]
    assert _sql(owner, "SELECT created_by FROM remediation_batches WHERE id = :b", b=ab)[0][0] is None
    acc = dict(_sql(owner, "SELECT id::text, accepted FROM remediation_items WHERE tenant_id = :t", t=tid))
    assert acc[ids["ok"]] and not acc[ids["medium"]] and not acc[ids["blank"]] and not acc[ids["manual_rule"]]
    held = {r[0] for r in _sql(owner, "SELECT id::text FROM remediation_items WHERE assigned_to = :l", l=u["lead"])}
    assert held == {ids["medium"], ids["blank"], ids["manual_rule"]}

    async def delegate(c: AsyncClient) -> None:
        lead, member, outsider = ({"x-test-uid": u[n]} for n in ("lead", "member", "outsider"))
        mine = (await c.get("/api/v1/cleansing/queue", headers=lead)).json()["items"]
        assert {i["id"] for i in mine} == held
        why = {i["id"]: i["held_reason"] for i in mine}
        assert why == {ids["medium"]: "low_confidence", ids["blank"]: "no_value", ids["manual_rule"]: "manual_mode"}
        team = (await c.get("/api/v1/cleansing/team", headers=lead)).json()["members"]
        assert {m["id"] for m in team} == {u["member"], u["sub"]}

        # down two levels: allowed
        r = await c.post("/api/v1/cleansing/allocate", headers=lead,
                         json={"item_ids": [ids["medium"], ids["ok"]], "to_user": u["sub"]})
        assert r.status_code == 200 and r.json()["allocated"] == 1 and r.json()["skipped"] == 1
        # to someone outside the team: refused
        r = await c.post("/api/v1/cleansing/allocate", headers=lead,
                         json={"item_ids": [ids["blank"]], "to_user": u["outsider"]})
        assert r.status_code == 403
        # an outsider cannot take the lead's fixes
        r = await c.post("/api/v1/cleansing/allocate", headers=outsider,
                         json={"item_ids": [ids["blank"]], "to_user": u["outsider"]})
        assert r.status_code == 403
        # the member re-allocates what their report holds, back to themselves
        r = await c.post("/api/v1/cleansing/allocate", headers=member,
                         json={"item_ids": [ids["medium"]], "to_user": u["member"]})
        assert r.status_code == 200 and r.json()["allocated"] == 1
        team_q = (await c.get("/api/v1/cleansing/queue?scope=team", headers=lead)).json()["items"]
        assert [i["id"] for i in team_q] == [ids["medium"]]

        gaps = (await c.get("/api/v1/cleansing/gaps", headers=lead)).json()["objects"]
        ec = next(g for g in gaps if g["module"] == "employee_central")
        assert ec["mode"] == "auto" and ec["has_steward"] and ec["unrouted"] == 0

        admin = {"x-test-uid": u["admin"]}
        b = (await c.get("/api/v1/cleansing/auto-batches?module=employee_central", headers=admin)).json()["batches"]
        assert [(x["id"], x["items"], x["auto_accepted"], x["held"], x["unrouted"]) for x in b] == [(ab, 1, 1, 0, 0)]
        assert (await c.get("/api/v1/cleansing/auto-batches?module=material_master", headers=admin)).json() == {"batches": []}
        r = await c.post(f"/api/v1/cleansing/batches/{ab}/undo-auto", headers=admin)
        assert r.status_code == 200 and r.json()["undone"] == 1
        assert (await c.post(f"/api/v1/cleansing/batches/{uuid.uuid4()}/undo-auto",
                             headers=admin)).status_code == 404

    _serve(owner, monkeypatch, tid, delegate)
    assert not _sql(owner, "SELECT accepted FROM remediation_items WHERE id = :i", i=ids["ok"])[0][0]
    acts = {r[0] for r in _sql(owner, "SELECT action FROM remediation_events WHERE batch_id IN (:b, :a)", b=bid, a=ab)}
    assert {"auto_accepted", "routed", "allocated", "auto_undone"} <= acts
