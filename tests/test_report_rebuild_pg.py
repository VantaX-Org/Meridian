"""Rebuild a stored report byte for byte (docs/phase2/W6 section 2) against real Postgres.

The world is the stored run of tests/test_replay_pg.py (rules, dataset, findings, a replay that matches). Reports are
downloaded through the real report routes, so the render record travels the way it does in production: the route class
sets it, the builders write to it from a worker thread, and the background task stores it. The rebuild runs through
the report library route.
"""
from __future__ import annotations

import os

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from tests import test_replay_support as sup
from tests.test_replay_pg import analyse, replay, w  # noqa: F401  (w is a fixture)

pytestmark = pytest.mark.skipif(not os.getenv("MERIDIAN_TEST_DB_URL"), reason="requires MERIDIAN_TEST_DB_URL")
pytest.importorskip("weasyprint")


@pytest.fixture(autouse=True)
def world(monkeypatch, w):  # noqa: F811
    import workers.db as wdb
    from checks import runner
    from api.services import report_history as rh

    monkeypatch.setenv("MERIDIAN_DEV_ROLE_HEADER", "1")
    monkeypatch.setattr(wdb, "get_sync_engine", lambda: w.eng)
    objects: dict[str, bytes] = {}
    monkeypatch.setattr(rh.storage, "upload_file", lambda b, k, d, ct="": objects.__setitem__(k, d) or k)
    monkeypatch.setattr(rh.storage, "download_file", lambda b, k: objects[k])
    # the audit row of a download is written by the audit middleware's own connection; the owner's is enough here
    from api.middleware import audit
    monkeypatch.setattr(audit, "_insert_audit_row", lambda row: None)
    real_rules = __import__("pathlib").Path(runner.__file__).parent / "rules"
    analyse(w)
    monkeypatch.setattr(runner, "RULES_DIR", real_rules)         # the reports read the real catalogue, the engine the bundle
    return objects


def _app(w, users):
    from api.routes.report_library import router as library
    from api.routes.reports import router as reports
    return sup.route_app(w.eng, w.tid, [reports, library], users)


def _file(w, kind):
    with sup.session(w.eng, w.tid) as s:
        r = s.execute(text("SELECT id::text, sha256, render_at, render_inputs, renderer FROM report_files "
                           "WHERE kind = :k AND tenant_id = :t ORDER BY created_at DESC LIMIT 1"),
                      {"k": kind, "t": w.tid}).first()
    return r


def _download(w, adm, path, kind):
    app, aeng = _app(w, {adm: "adm"})

    async def go():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
            r = await c.get(path, headers=sup.headers(adm))
            assert r.status_code == 200, r.text
            return r.content

    body = sup.go(go(), aeng)
    f = _file(w, kind)
    assert f is not None, "the download was not stored"
    return body, f


def _rebuild(w, adm, file_id, body=None, role="admin"):
    app, aeng = _app(w, {adm: "adm"})

    async def go():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
            return await c.post(f"/api/v1/reports/history/{file_id}/rebuild", json=body or {}, headers=sup.headers(adm, role))

    return sup.go(go(), aeng)


def test_past_report_rebuilds_byte_for_byte(w):
    adm = sup.user(w.eng, w.tid, "adm")
    replay(w)                                                    # the replay the guarantee links to
    board, bf = _download(w, adm, f"/api/v1/reports/board/{w.vid}.pdf", "board")
    assert bf.render_at is not None and bf.render_inputs["keys"] and bf.renderer.startswith("meridian ")
    book, wf = _download(w, adm, f"/api/v1/reports/{w.vid}/workbook.xlsx", "workbook")
    import time
    time.sleep(2.1)                                              # the clock has moved since both were made
    for body, f in ((board, bf), (book, wf)):
        r = _rebuild(w, adm, f.id)
        assert r.status_code == 200, r.text
        out = r.json()
        assert out["status"] == "match" and out["sha256"] == f.sha256 == out["original_sha256"], out
        assert out["inputs_changed"] == [] and out["findings_match"] is True
        assert out["guarantee"]["byte_exact"] is True, out["guarantee"]
    # both checks are on record, and the stored file is untouched
    with sup.session(w.eng, w.tid) as s:
        assert s.execute(text("SELECT count(*) FROM report_rebuilds WHERE tenant_id = :t"), {"t": w.tid}).scalar() == 2
        assert s.execute(text("SELECT count(*) FROM audit_log WHERE tenant_id = :t AND action = 'report.rebuilt'"),
                         {"t": w.tid}).scalar() == 2
    assert _file(w, "board").sha256 == bf.sha256


def test_changed_input_is_named_not_matched(w):
    adm = sup.user(w.eng, w.tid, "adm")
    _, f = _download(w, adm, f"/api/v1/reports/board/{w.vid}.pdf", "board")
    with w.eng.begin() as c:
        c.execute(text("UPDATE tenants SET name = 'Renamed Ltd' WHERE id = :t"), {"t": w.tid})
    out = _rebuild(w, adm, f.id).json()
    assert out["status"] == "inputs_changed" and out["sha256"] != f.sha256
    assert "scope_label" in out["inputs_changed"], out["inputs_changed"]
    assert out["guarantee"]["byte_exact"] is False and "inputs_changed" in out["guarantee"]["reasons"]


def test_file_stored_before_wave_6_is_refused(w):
    from api.services import report_history as rh
    adm = sup.user(w.eng, w.tid, "adm")
    with sup.session(w.eng, w.tid) as s:
        fid = rh.store_report_file(s, w.tid, kind="board", data=b"%PDF old", file_name="old.pdf", version_id=w.vid)
        s.commit()
    r = _rebuild(w, adm, fid)
    assert r.status_code == 409 and r.json() == {"detail": "not_rebuildable", "reason": "stored_before_wave_6"}


def test_replay_carries_into_the_guarantee(w):
    adm = sup.user(w.eng, w.tid, "adm")
    _, f = _download(w, adm, f"/api/v1/reports/board/{w.vid}.pdf", "board")
    without = _rebuild(w, adm, f.id).json()
    assert without["status"] == "match" and without["findings_match"] is None
    assert without["guarantee"] == {"byte_exact": False, "reasons": ["no_replay"]}
    row, _files = replay(w)
    with_replay = _rebuild(w, adm, f.id, {"replay_id": str(row["id"])}).json()
    assert with_replay["guarantee"]["byte_exact"] is True and with_replay["replay_id"] == str(row["id"])
    # a replay of another run is not usable
    other = sup.version(w.eng, w.tid)
    with w.eng.begin() as c:
        sup.as_tenant(c, w.tid)
        c.execute(text("UPDATE replay_runs SET version_id = :o WHERE id = :i"), {"o": other, "i": row["id"]})
    r = _rebuild(w, adm, f.id, {"replay_id": str(row["id"])})
    assert r.status_code == 409 and r.json()["detail"] == "replay_not_usable"


def test_history_list_and_rebuild_list(w):
    adm = sup.user(w.eng, w.tid, "adm")
    _, f = _download(w, adm, f"/api/v1/reports/board/{w.vid}.pdf", "board")
    _rebuild(w, adm, f.id)
    app, aeng = _app(w, {adm: "adm"})

    async def go():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
            h = sup.headers(adm)
            page = (await c.get("/api/v1/reports/history", headers=h)).json()
            rb = (await c.get(f"/api/v1/reports/history/{f.id}/rebuilds", headers=h)).json()
            return page, rb

    page, rb = sup.go(go(), aeng)
    item = next(i for i in page["items"] if i["id"] == f.id)
    assert item["rebuildable"] is True and item["sha256"] == f.sha256
    assert len(rb["items"]) == 1 and rb["items"][0]["status"] == "match"


def test_tenant_isolation_and_permission(w):
    adm = sup.user(w.eng, w.tid, "adm")
    _, f = _download(w, adm, f"/api/v1/reports/board/{w.vid}.pdf", "board")
    other = sup.tenant(w.eng)
    oadm = sup.user(w.eng, other, "oadm")
    from api.routes.report_library import router as library
    app, aeng = sup.route_app(w.eng, other, [library], {oadm: "oadm"})

    async def go():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
            h = sup.headers(oadm)
            return ((await c.post(f"/api/v1/reports/history/{f.id}/rebuild", json={}, headers=h)).status_code,
                    (await c.get(f"/api/v1/reports/history/{f.id}/rebuilds", headers=h)).status_code)

    assert sup.go(go(), aeng) == (404, 404)
    # a role without view_audit may not rebuild
    assert _rebuild(w, adm, f.id, role="viewer").status_code == 403


def test_flag_off_is_404(w, monkeypatch):
    from api.config import settings
    adm = sup.user(w.eng, w.tid, "adm")
    _, f = _download(w, adm, f"/api/v1/reports/board/{w.vid}.pdf", "board")
    monkeypatch.setattr(settings, "report_rebuild", False)
    assert _rebuild(w, adm, f.id).status_code == 404
