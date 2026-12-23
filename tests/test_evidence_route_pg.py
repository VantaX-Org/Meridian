"""The evidence endpoints (docs/phase2/W4-programme-spec.md section 9.4): permissions, audit rows, shapes."""
from __future__ import annotations

import io
import zipfile

import pytest
from cryptography.hazmat.primitives import serialization

from tests.m2_client import USER, headers, make_client
from tests.test_evidence_support import PG, build_and_seal, owner, q, s, seed_export, store  # noqa: F401

pytestmark = PG
SUMMARY = {"id", "edition", "run_id", "export_id", "wave_id", "wave", "stage", "filename", "records", "objects",
           "manifest_sha256", "key_fingerprint", "signature", "ledger_through_seq", "totals_agree", "last_verified",
           "supersedes", "created_at"}


async def start(monkeypatch, s):
    deps, client = make_client(monkeypatch, s["tid"], USER)
    await deps.engine.dispose()
    return client


@pytest.mark.anyio
async def test_list_get_verify_download_and_audit(s, owner, monkeypatch):
    pack = build_and_seal(owner, s, seed_export(owner, s)["export_id"])
    client = await start(monkeypatch, s)
    async with client:
        page = (await client.get("/api/v1/evidence/packs", headers=headers("viewer"))).json()
        assert set(page["items"][0]) == SUMMARY and page["next"] is None and page["items"][0]["id"] == pack["id"]
        one = (await client.get(f"/api/v1/evidence/packs/{pack['id']}", headers=headers("viewer"))).json()
        assert one["manifest"]["format"] == "meridian-evidence/1"
        assert {a["name"] for a in one["attachments"]} == {"rules.jsonl", "decisions.jsonl"}
        v = (await client.post(f"/api/v1/evidence/packs/{pack['id']}/verify", headers=headers("viewer"))).json()
        assert v["ok"] and [c["name"] for c in v["checks"]] == ["manifest_hash", "signature", "audit_anchor",
                                                                "ledger_head", "attachments", "files"]
        assert (await client.get(f"/api/v1/evidence/packs/{pack['id']}/download", headers=headers("viewer"))
                ).status_code == 403
        z = await client.get(f"/api/v1/evidence/packs/{pack['id']}/download", headers=headers("admin"))
        assert z.headers["content-type"] == "application/zip"
        assert set(zipfile.ZipFile(io.BytesIO(z.content)).namelist()) == {
            "manifest.json", "signature.json", "public_key.pem", "rules.jsonl", "decisions.jsonl"}
        assert (await client.get("/api/v1/evidence/packs/not-a-uuid", headers=headers("viewer"))).status_code == 404
    assert q(owner, s["tid"], "SELECT count(*) FROM audit_log WHERE tenant_id = :t AND action = 'evidence.download'",
             t=s["tid"])[0][0] == 1


@pytest.mark.anyio
async def test_keys_rotate_is_audited_and_the_pem_parses(s, owner, monkeypatch):
    client = await start(monkeypatch, s)
    async with client:
        first = (await client.get("/api/v1/evidence/keys", headers=headers("viewer"))).json()["items"]
        assert len(first) == 1 and first[0]["active"] and set(first[0]) == {
            "id", "fingerprint", "algorithm", "created_at", "retired_at", "active"}
        assert (await client.post("/api/v1/evidence/keys/rotate", headers=headers("viewer"))).status_code == 403
        new = (await client.post("/api/v1/evidence/keys/rotate", headers=headers("admin"))).json()
        assert new["active"] and new["fingerprint"] != first[0]["fingerprint"]
        both = (await client.get("/api/v1/evidence/keys", headers=headers("viewer"))).json()["items"]
        assert [k["active"] for k in both] == [True, False]
        pem = await client.get(f"/api/v1/evidence/keys/{first[0]['id']}/public.pem", headers=headers("viewer"))
        assert pem.headers["content-type"].startswith("application/x-pem-file")
        assert serialization.load_pem_public_key(pem.content)
        assert "PRIVATE" not in pem.text and "PRIVATE" not in str(both)
    assert q(owner, s["tid"], "SELECT count(*) FROM audit_log WHERE tenant_id = :t AND action = 'evidence.key_rotated'",
             t=s["tid"])[0][0] == 1


@pytest.mark.anyio
async def test_a_rotated_key_signs_new_packs_and_old_packs_still_verify(s, owner, monkeypatch):
    old = build_and_seal(owner, s, seed_export(owner, s)["export_id"])
    client = await start(monkeypatch, s)
    async with client:
        await client.post("/api/v1/evidence/keys/rotate", headers=headers("admin"))
        new = build_and_seal(owner, s, seed_export(owner, s)["export_id"])
        assert new["key_fingerprint"] != old["key_fingerprint"]
        for p in (old, new):
            assert (await client.post(f"/api/v1/evidence/packs/{p['id']}/verify", headers=headers())).json()["ok"]


@pytest.mark.anyio
async def test_build_endpoint_queues_and_refuses_a_second(s, owner, monkeypatch):
    from workers.celery_app import celery_app

    sent = []
    monkeypatch.setattr(celery_app, "send_task", lambda name, args=None, **kw: sent.append((name, args)) or
                        type("J", (), {"id": "job-9"})())
    ex = seed_export(owner, s)
    client = await start(monkeypatch, s)
    async with client:
        r = await client.post(f"/api/v1/migration/exports/{ex['export_id']}/evidence", json={"edition": "handover"},
                              headers=headers())
        assert r.status_code == 202 and r.json() == {"job_id": "job-9"}
        assert sent == [("workers.tasks.evidence.build_pack", [s["tid"], ex["export_id"], "handover"])]
        pack = build_and_seal(owner, s, ex["export_id"])
        again = await client.post(f"/api/v1/migration/exports/{ex['export_id']}/evidence",
                                  json={"edition": "handover"}, headers=headers())
        assert again.status_code == 409 and again.json()["detail"]["pack_id"] == pack["id"]
        assert (await client.post(f"/api/v1/migration/exports/{ex['export_id']}/evidence",
                                  json={"edition": "handover"}, headers=headers("viewer"))).status_code == 403


@pytest.mark.anyio
async def test_another_tenant_sees_no_pack(s, owner, monkeypatch):
    from tests.m2_seed import seed_m2

    pack = build_and_seal(owner, s, seed_export(owner, s)["export_id"])
    client = await start(monkeypatch, seed_m2(owner))
    async with client:
        assert (await client.get("/api/v1/evidence/packs", headers=headers())).json()["items"] == []
        assert (await client.get(f"/api/v1/evidence/packs/{pack['id']}", headers=headers())).status_code == 404
