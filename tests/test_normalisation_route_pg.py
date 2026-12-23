"""Normalisation routes against a real database (skipped without MERIDIAN_TEST_DB_URL): the shapes of section 11.3 of
docs/phase2/W2-semantic-spec.md, the permission and four-eyes rules, and tenant isolation."""
from __future__ import annotations

import os

import pytest
from sqlalchemy import text

from tests import workflow_seed as seed
from tests.m2_client import headers, make_client

pytestmark = [pytest.mark.skipif(not os.getenv("MERIDIAN_TEST_DB_URL"), reason="requires MERIDIAN_TEST_DB_URL"),
              pytest.mark.anyio]

BASE = "/api/v1/normalisation"
BODY = {"parts": [{"part": "noun", "source": "token", "required": True}, {"part": "modifier", "source": "token"}],
        "case": "upper", "abbreviate": True, "max_len": 40}


@pytest.fixture(scope="module", autouse=True)
def _migrated():
    import subprocess

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    r = subprocess.run(["alembic", "upgrade", "head"], cwd=root, capture_output=True, text=True,
                       env={**os.environ, "DATABASE_URL_MIGRATE": os.environ["MERIDIAN_TEST_DB_URL"], "PYTHONPATH": root})
    assert r.returncode == 0, r.stderr


@pytest.fixture
def two():
    eng = seed.engine()
    a, b = seed.seed_tenant(eng), seed.seed_tenant(eng)
    yield a, b
    eng.dispose()


async def test_term_shapes_decision_and_isolation(two, monkeypatch):
    a, b = two
    deps, client = make_client(monkeypatch, a["tid"], a["requester"])
    await deps.engine.dispose()
    async with client:
        r = await client.post(f"{BASE}/terms", json={"kind": "noun", "term": "Gasket"}, headers=headers("data_steward"))
        assert r.status_code == 201, r.text
        term = r.json()
        assert set(term) >= {"id", "kind", "language", "material_type", "term", "preferred", "status", "origin", "support",
                             "against", "conflict", "impact_n", "proposed_by_label", "decided_by_label", "decided_at"}
        assert term["status"] == "proposed" and term["origin"] == "steward"
        assert (await client.post(f"{BASE}/terms", json={"kind": "noun", "term": "gasket"},
                                  headers=headers("data_steward"))).status_code == 409
        assert (await client.post(f"{BASE}/terms", json={"kind": "unit", "term": "x", "preferred": "NOPE"},
                                  headers=headers("data_steward"))).status_code == 400
        lst = (await client.get(f"{BASE}/terms", params={"status": "proposed"}, headers=headers("viewer"))).json()
        assert set(lst) == {"items", "next", "proposed"} and lst["proposed"] >= 1
        out = (await client.post(f"{BASE}/terms/decide", json={"ids": [term["id"]], "decision": "activate"},
                                 headers=headers("admin"))).json()
        assert out["updated"] + len(out["skipped"]) == 1
        assert (await client.post(f"{BASE}/terms/decide", json={"ids": [], "decision": "activate"},
                                  headers=headers("admin"))).status_code == 422
        assert (await client.post(f"{BASE}/terms/decide", json={"ids": [term["id"]], "decision": "retire"},
                                  headers=headers("viewer"))).status_code == 403
    deps, client = make_client(monkeypatch, b["tid"], b["requester"])
    await deps.engine.dispose()
    async with client:
        other = (await client.get(f"{BASE}/terms", params={"q": "gasket"}, headers=headers("viewer"))).json()
        assert other["items"] == []


async def test_template_routes_units_conformance_and_learn(two, monkeypatch):
    a, _b = two
    deps, client = make_client(monkeypatch, a["tid"], a["requester"])
    await deps.engine.dispose()
    async with client:
        body = {"name": "Fasteners", "material_type": "", "language": "E", "body": BODY}
        r = await client.post(f"{BASE}/templates", json=body, headers=headers("admin"))
        assert r.status_code == 201, r.text
        tpl = r.json()
        assert set(tpl) >= {"id", "name", "material_type", "material_group", "language", "version", "state", "body", "note",
                            "created_by_label", "approved_by_label", "approved_at"}
        bad = {**body, "body": {**BODY, "parts": [{"part": "attribute", "source": "MARA.ERNAM"}]}}
        assert (await client.post(f"{BASE}/templates", json=bad, headers=headers("admin"))).status_code == 400
        assert (await client.put(f"{BASE}/templates/{tpl['id']}", json={"note": "n"}, headers=headers("admin"))).json()["note"] == "n"
        t = await client.post(f"{BASE}/templates/{tpl['id']}/transition", json={"to": "in_review"}, headers=headers("admin"))
        assert t.status_code == 200 and t.json()["state"] == "in_review"
        assert (await client.put(f"{BASE}/templates/{tpl['id']}", json={"note": "m"}, headers=headers("admin"))).status_code == 409
        # the author cannot approve
        assert (await client.post(f"{BASE}/templates/{tpl['id']}/transition", json={"to": "active"},
                                  headers=headers("admin"))).status_code == 403
        pv = await client.post(f"{BASE}/templates/preview", json={"body": BODY, "sample": 5}, headers=headers("viewer"))
        assert pv.status_code == 200 and set(pv.json()) == {"items", "conforming", "total_sampled"}
        assert (await client.get(f"{BASE}/templates", params={"state": "in_review"}, headers=headers("viewer"))).json()["items"]
        u = (await client.get(f"{BASE}/units", headers=headers("viewer"))).json()
        assert u["source"] == "built_in" and set(u) == {"source", "units", "dimensions", "languages", "synonyms"}
        assert (await client.get(f"{BASE}/conformance", params={"object_type": "material"}, headers=headers("viewer"))).status_code == 404
        with pytest.MonkeyPatch.context() as mp:
            class _Job:
                id = "job-1"
            mp.setattr("workers.celery_app.celery_app.send_task", lambda *a, **k: _Job())
            r = await client.post(f"{BASE}/learn", headers=headers("admin"))
            assert r.status_code == 202 and r.json() == {"job_id": "job-1"}
        assert (await client.post(f"{BASE}/learn", headers=headers("data_steward"))).status_code == 403
