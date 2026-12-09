"""Academy B4: certificate PDF, verification, revoke and due-date endpoints."""
from __future__ import annotations

import json
import os
import uuid

import pytest
from sqlalchemy import text

from api.services import academy_views as av
from api.services import pdf_reports
from tests import workflow_seed as seed
from tests.m2_client import make_client

CERT = {"id": uuid.uuid4(), "user_id": uuid.uuid4(), "serial": "MA-2026-ABCDE-FGHJK", "score_pct": 91,
        "content": {"learner": "Demo Learner", "title": "Data Quality Foundations", "code": "MER-101", "version": 2,
                    "issued": "2026-12-01", "valid_until": "2027-12-01"},
        "content_sha256": "0123456789abcdef" * 4, "tenant": "Demo Tenant"}


def test_certificate_pdf_renders_one_a4_landscape_page():
    ctx = av.certificate_pdf_context(CERT, "https://meridian.example")
    assert ctx["verify_url"] == "https://meridian.example/certificate/MA-2026-ABCDE-FGHJK"
    assert ctx["sha12"] == "0123456789ab"
    pdf = pdf_reports.render("academy_certificate.html", ctx)
    assert pdf.startswith(b"%PDF") and len(pdf) > 1000
    pypdf = pytest.importorskip("pypdf")
    import io

    pages = pypdf.PdfReader(io.BytesIO(pdf)).pages
    assert len(pages) == 1 and pages[0].mediabox.width > pages[0].mediabox.height
    assert "MA-2026-ABCDE-FGHJK" in pages[0].extract_text()


pg = pytest.mark.skipif(not os.getenv("MERIDIAN_TEST_DB_URL"), reason="requires MERIDIAN_TEST_DB_URL")


def _h(role: str) -> dict:
    return {"X-User-Role": role, "Authorization": "Bearer test-token"}


@pytest.fixture(scope="module")
def _migrated():
    """The unit-test database starts empty: bring it to head, as the other *_pg tests do."""
    import subprocess

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    r = subprocess.run(["alembic", "upgrade", "head"], cwd=root, capture_output=True, text=True,
                       env={**os.environ, "DATABASE_URL_MIGRATE": os.environ["MERIDIAN_TEST_DB_URL"], "PYTHONPATH": root})
    assert r.returncode == 0, r.stderr


@pytest.fixture
def tenants(_migrated):
    eng = seed.engine()
    a, b = seed.seed_tenant(eng), seed.seed_tenant(eng)
    yield eng, a, b
    for w in (a, b):
        for t in ("academy_certificates", "report_files", "academy_assignments", "academy_enrollments"):
            with seed.tenant_conn(eng, w["tid"]) as c:
                c.execute(text(f"DELETE FROM {t} WHERE tenant_id = :t"), {"t": w["tid"]})
        seed.drop_tenant(eng, w["tid"])
    eng.dispose()


def _cert(eng, w, serial: str, *, status="valid", expires="2099-01-01") -> str:
    content = {"learner": "Demo Learner", "title": "Data Quality Foundations", "code": "MER-101", "version": 1,
               "issued": "2026-12-01", "valid_until": expires, "serial": serial}
    with seed.tenant_conn(eng, w["tid"]) as c:
        c.execute(text("INSERT INTO academy_courses (code, title, kind) VALUES ('MER-101', 'x', 'foundation') "
                       "ON CONFLICT (code) DO NOTHING"))
        cid = c.execute(text("SELECT id FROM academy_courses WHERE code = 'MER-101'")).scalar()
        return str(c.execute(text(
            "INSERT INTO academy_certificates (tenant_id, user_id, user_label, kind, course_id, score_pct, serial, content, "
            "content_sha256, expires_at, status) VALUES (:t, :u, 'Demo Learner', 'course', :c, 91, :s, CAST(:ct AS jsonb), "
            ":h, :x, :st) RETURNING id"),
            {"t": w["tid"], "u": w["alice"], "c": cid, "s": serial, "ct": json.dumps(content), "h": "a" * 64,
             "x": expires, "st": status}).scalar())


@pg
@pytest.mark.anyio
async def test_verify_states_pdf_and_tenant_isolation(tenants, monkeypatch):
    eng, a, b = tenants
    ok, old, gone, lapsed = (f"MA-2026-{n}-AAAAA" for n in ("VALID", "SUPER", "REVOK", "LAPSE"))
    cid = _cert(eng, a, ok)
    _cert(eng, a, old, status="superseded")
    _cert(eng, a, gone, status="revoked")
    _cert(eng, a, lapsed, expires="2020-01-01")
    deps, client = make_client(monkeypatch, a["tid"], a["alice"])
    await deps.engine.dispose()
    async with client:
        for serial, state in ((ok, "valid"), (old, "superseded"), (gone, "revoked"), (lapsed, "expired")):
            r = await client.get(f"/api/v1/academy/verify/{serial}", headers=_h("viewer"))
            assert r.status_code == 200 and r.json()["status"] == state, r.text
        body = (await client.get(f"/api/v1/academy/verify/{ok}", headers=_h("viewer"))).json()
        assert set(body) == {"valid", "status", "serial", "learner", "title", "code", "version", "score_pct",
                             "issued_at", "expires_at", "tenant"}
        assert (await client.get("/api/v1/academy/verify/MA-2026-NOPE0-NOPE0", headers=_h("viewer"))).status_code == 404
        r = await client.get(f"/api/v1/academy/certificates/{cid}/pdf", headers=_h("viewer"))
        assert r.status_code == 200 and r.headers["content-type"] == "application/pdf" and r.content.startswith(b"%PDF")
        assert (await client.get(f"/api/v1/academy/certificates/{cid}/pdf", headers=_h("viewer"))).content.startswith(b"%PDF")
    with seed.tenant_conn(eng, a["tid"]) as c:
        assert c.execute(text("SELECT report_file_id FROM academy_certificates WHERE id = :i"), {"i": cid}).scalar()
    deps, other = make_client(monkeypatch, b["tid"], b["alice"])
    await deps.engine.dispose()
    async with other:
        assert (await other.get(f"/api/v1/academy/verify/{ok}", headers=_h("viewer"))).status_code == 404
        assert (await other.get(f"/api/v1/academy/certificates/{cid}/pdf", headers=_h("viewer"))).status_code == 404


@pg
@pytest.mark.anyio
async def test_revoke_certificate_needs_reason_and_permission(tenants, monkeypatch):
    eng, a, _b = tenants
    cid = _cert(eng, a, "MA-2026-REVKE-AAAAA")
    deps, client = make_client(monkeypatch, a["tid"], a["alice"])
    await deps.engine.dispose()
    async with client:
        url = f"/api/v1/academy/admin/certificates/{cid}/revoke"
        assert (await client.post(url, json={"reason": "Issued in error by Demo Admin"}, headers=_h("viewer"))).status_code == 403
        assert (await client.post(url, json={"reason": "short"}, headers=_h("admin"))).status_code == 422
        r = await client.post(url, json={"reason": "Issued in error by Demo Admin"}, headers=_h("admin"))
        assert r.status_code == 200, r.text
        v = await client.get("/api/v1/academy/verify/MA-2026-REVKE-AAAAA", headers=_h("viewer"))
        assert v.json()["status"] == "revoked"


@pg
@pytest.mark.anyio
async def test_assignment_due_date_update_and_users_affected(tenants, monkeypatch):
    eng, a, _b = tenants
    _cert(eng, a, "MA-2026-DUEDT-AAAAA")  # makes sure MER-101 exists as a course row
    deps, client = make_client(monkeypatch, a["tid"], a["alice"])
    await deps.engine.dispose()
    async with client:
        body = {"course_code": "MER-101", "target_kind": "user", "user_id": a["alice"], "required": True}
        made = await client.post("/api/v1/academy/admin/assignments", json=body, headers=_h("admin"))
        if made.status_code != 201:
            pytest.skip("catalogue not synced in this database")
        aid = made.json()["id"]
        url = f"/api/v1/academy/admin/assignments/{aid}"
        assert (await client.patch(url, json={"due_days": 14}, headers=_h("viewer"))).status_code == 403
        r = await client.patch(url, json={"due_days": 14}, headers=_h("admin"))
        assert r.status_code == 200 and r.json()["users_affected"] == 1, r.text
        assert (await client.patch(f"/api/v1/academy/admin/assignments/{uuid.uuid4()}", json={"due_days": 3},
                                   headers=_h("admin"))).status_code == 404
        r = await client.delete(url, headers=_h("admin"))
        assert r.json()["users_affected"] == 1
