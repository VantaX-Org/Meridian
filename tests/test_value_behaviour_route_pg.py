"""Lane D routes on Postgres: value behaviour shapes of spec 13.4, permissions, tenant isolation."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text

from api.routes.value_behaviour import router
from tests.test_config_pairing_behaviour_pg import ATTRS, _it
from tests.test_config_pairing_pg import _client_run, _load, _system, _tenant, app_engine, pg  # noqa: F401


@pg
def test_value_behaviour_routes(app_engine, monkeypatch):
    owner, app = app_engine
    tid = _tenant(owner)
    tgt = _system(app, tid, "S4D", "s4hana_onprem", "target")
    src = _system(app, tid, "PRD", "ecc", target=tgt)
    other = {k: "Q" + v for k, v in ATTRS.items()}
    _load(app, tid, src, [_it("AUART=ZNEW", TXT30="C", **ATTRS), _it("AUART=or", TXT30="S", **ATTRS)])
    _load(app, tid, tgt, [_it("AUART=ZYYY", TXT30="Z", **ATTRS), _it("AUART=OR", TXT30="S", **other)])

    async def calls(c):
        got = await c.get(f"/api/v1/value-behaviour/{src}")
        filtered = await c.get(f"/api/v1/value-behaviour/{src}", params={"field": "T161.BSART"})
        viewer = await c.post(f"/api/v1/value-behaviour/{src}/propose", json={}, headers={"X-User-Role": "viewer"})
        bad = await c.post(f"/api/v1/value-behaviour/{src}/propose", json={"min_score": 0.1})
        prop = await c.post(f"/api/v1/value-behaviour/{src}/propose", json={"min_score": 0.85})
        nosys = await c.get(f"/api/v1/value-behaviour/{uuid.uuid4()}")
        return got, filtered, viewer, bad, prop, nosys

    got, filtered, viewer, bad, prop, nosys = _client_run(app, tid, router, calls, monkeypatch)
    body = got.json()
    assert set(body) == {"target", "observed", "items"} and body["observed"] is False
    by = {i["source_value"]: i for i in body["items"]}
    assert set(by["ZNEW"]) == {"field", "source_value", "target_value", "basis", "behaviour_score",
                               "attributes_compared", "conflict", "detail"}
    assert by["ZNEW"]["basis"] == "behaviour" and by["ZNEW"]["target_value"] == "ZYYY" and by["ZNEW"]["conflict"] is False
    assert by["or"]["conflict"] is True and by["or"]["basis"] == "key"
    assert filtered.json()["items"] == [] and viewer.status_code == 403 and bad.status_code == 422
    assert prop.json() == {"proposed": 1, "skipped": 0, "conflicts": 1} and nosys.status_code == 404


@pg
def test_value_behaviour_is_tenant_isolated(app_engine, monkeypatch):
    owner, app = app_engine
    a, b = _tenant(owner), _tenant(owner)
    sa = _system(app, a, "PRD", "ecc")

    async def calls(c):
        return await c.get(f"/api/v1/value-behaviour/{sa}"), await c.post(f"/api/v1/value-behaviour/{sa}/propose", json={})

    got, prop = _client_run(app, b, router, calls, monkeypatch)
    assert got.status_code == 404 and prop.status_code == 404
