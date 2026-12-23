"""Replay endpoints (docs/phase2 section 10.5) against real Postgres: shapes, status codes, permissions, tenant
isolation. The world (rules, dataset, stored run) is the one of tests/test_replay_pg.py."""
from __future__ import annotations

import os

import pytest
from httpx import ASGITransport, AsyncClient

from tests import test_replay_support as sup
from tests.test_replay_pg import RULES, analyse, replay, w  # noqa: F401  (w is a fixture)

pytestmark = pytest.mark.skipif(not os.getenv("MERIDIAN_TEST_DB_URL"), reason="requires MERIDIAN_TEST_DB_URL")

REPLAY_KEYS = {"id", "version_id", "kind", "rules", "status", "ledger_seq", "modules", "rule_set", "engine_version",
               "manifest_sha256", "result_sha256", "findings_sha256", "records_sha256", "worklist_sha256", "counts",
               "matches_original", "diff", "guarantee", "error", "requested_by_label", "created_at", "finished_at"}


@pytest.fixture(autouse=True)
def dev_roles(monkeypatch):
    monkeypatch.setenv("MERIDIAN_DEV_ROLE_HEADER", "1")


def _app(w, users):
    from api.routes.replays import router
    return sup.route_app(w.eng, w.tid, [router], users)


def test_start_list_get_diff_download(w):
    analyse(w)
    adm, viewer = sup.user(w.eng, w.tid, "adm"), sup.user(w.eng, w.tid, "vw", "viewer")
    w.rule_file.write_text(RULES.replace("'^[A-Z0-9-]+$'", "'^[A-Za-z0-9-]+$'"))
    app, aeng = _app(w, {adm: "adm", viewer: "vw"})
    done, files = replay(w, rules="current")

    async def scenario():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
            h = sup.headers(adm)
            r = await c.post("/api/v1/replays", json={"version_id": w.vid, "rules": "as_run"}, headers=h)
            assert r.status_code == 202 and set(r.json()) == {"id", "job_id"}
            assert (await c.post("/api/v1/replays", json={"version_id": w.vid}, headers=sup.headers(viewer, "viewer"))
                    ).status_code == 403
            assert (await c.post("/api/v1/replays", json={"version_id": "00000000-0000-0000-0000-000000000000"},
                                 headers=h)).status_code == 404
            assert (await c.post("/api/v1/replays", json={"version_id": w.vid, "rules": "bogus"}, headers=h)
                    ).status_code == 422

            items = (await c.get(f"/api/v1/replays?version_id={w.vid}", headers=sup.headers(viewer, "viewer"))).json()["items"]
            assert {i["kind"] for i in items} == {"original", "replay"} and all(set(i) == REPLAY_KEYS for i in items)
            assert [i["created_at"] for i in items] == sorted((i["created_at"] for i in items), reverse=True)

            one = (await c.get(f"/api/v1/replays/{done['id']}", headers=h)).json()
            assert one["status"] == "done" and one["matches_original"] is False
            assert one["guarantee"]["reasons"] == ["current_rules"] and one["diff"]["records_gone"] == 2

            d = (await c.get(f"/api/v1/replays/{done['id']}/diff?kind=records&change=gone&limit=1", headers=h)).json()
            assert len(d["items"]) == 1 and d["next"] is not None
            assert d["items"][0]["original"]["check_id"] == "MM002" and d["items"][0]["replay"] is None
            nxt = (await c.get(f"/api/v1/replays/{done['id']}/diff", headers=h,
                               params={"kind": "records", "change": "gone", "limit": 5, "after": d["next"]})).json()
            assert [i["key"] for i in nxt["items"]] and nxt["items"][0]["key"] != d["items"][0]["key"]
            ch = (await c.get(f"/api/v1/replays/{done['id']}/diff?kind=findings&change=changed", headers=h)).json()
            assert "MM002" in [i["key"][1] for i in ch["items"]]  # the DDIC case finding follows the same rule edit
            assert (await c.get(f"/api/v1/replays/{done['id']}/diff?kind=other&change=new", headers=h)).status_code == 422

            dl = await c.get(f"/api/v1/replays/{done['id']}/download?part=records", headers=h)
            assert dl.status_code == 200 and dl.headers["content-type"].startswith("application/x-ndjson")
            assert dl.content == files["records"]
            assert (await c.get(f"/api/v1/replays/{done['id']}/download?part=nope", headers=h)).status_code == 422

    sup.go(scenario(), aeng)


def test_refusals_are_409_and_410(w):
    adm = sup.user(w.eng, w.tid, "adm")
    app, aeng = _app(w, {adm: "adm"})

    async def scenario():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
            h = sup.headers(adm)
            r = await c.post("/api/v1/replays", json={"version_id": w.vid}, headers=h)
            assert r.status_code == 409 and "detail" in r.json()                # nothing recorded for "as run"
            w.man["purged"] = True
            r = await c.post("/api/v1/replays", json={"version_id": w.vid, "rules": "current"}, headers=h)
            assert r.status_code == 410

    sup.go(scenario(), aeng)


def test_another_tenant_sees_nothing(w):
    analyse(w)
    done, _ = replay(w)
    other = sup.tenant(w.eng)
    stranger = sup.user(w.eng, other, "x")
    from api.routes.replays import router
    app, aeng = sup.route_app(w.eng, other, [router], {stranger: "x"})

    async def scenario():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
            h = sup.headers(stranger)
            assert (await c.get(f"/api/v1/replays/{done['id']}", headers=h)).status_code == 404
            assert (await c.get(f"/api/v1/replays/{done['id']}/download?part=findings", headers=h)).status_code == 404
            assert (await c.get(f"/api/v1/replays/{done['id']}/diff?kind=records&change=new", headers=h)).status_code == 404
            assert (await c.get(f"/api/v1/replays?version_id={w.vid}", headers=h)).json() == {"items": []}

    sup.go(scenario(), aeng)
