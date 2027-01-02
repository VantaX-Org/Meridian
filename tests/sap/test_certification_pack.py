"""The signed SAP certification evidence pack (slice C15): what it holds, that it verifies off the box, that a changed
byte fails, that the image carries its static parts, and that no customer data goes in beyond counts.

The route and database half runs with MERIDIAN_TEST_DB_URL (migrations through 260 applied)."""
from __future__ import annotations

import asyncio
import io
import json
import os
import re
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import create_engine, text

from api.services import certification_pack as cp
from api.services import signing

ROOT = Path(__file__).resolve().parents[2]
URL = os.environ.get("MERIDIAN_TEST_DB_URL", "")
pg = pytest.mark.skipif(not URL, reason="requires MERIDIAN_TEST_DB_URL")

SECRETS = ("ACME PRD BOX", "acme-sap.internal", "ACME_RFC_USER", "run-secret-42")


class _Key:
    """An Ed25519 key standing in for the tenant's evidence key (no database)."""

    def __init__(self) -> None:
        self.sk = Ed25519PrivateKey.generate()
        self.pub = self.sk.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)

    def install(self, monkeypatch) -> None:
        monkeypatch.setattr(signing, "sign", lambda s, t, tag, d: (self.sk.sign(tag + d), "k1",
                                                                  signing.fingerprint(self.pub)))
        monkeypatch.setattr(signing, "public_key_of", lambda s, t, k: self.pub)


def _offline_pack(monkeypatch, key: _Key) -> bytes:
    """A pack built without a database: the policy and ledger parts stubbed, everything else real."""
    key.install(monkeypatch)
    monkeypatch.setattr(cp, "policy_part", lambda s, t: {"deployment_default": "released",
                                                         "systems_by_type_and_policy": {"ecc": {"released": 2}}})
    monkeypatch.setattr(cp, "ledger_part", lambda s, t: {"runs_by_kind": {"extraction": 3}, "rows": [],
                                                         "calls_not_allowed_by_their_policy": 0})
    monkeypatch.setattr("api.services.purge.write_audit_row", lambda *a, **k: None)
    _block, data = cp.build(None, str(uuid.uuid4()))
    return data


def _files(data: bytes) -> dict[str, bytes]:
    z = zipfile.ZipFile(io.BytesIO(data))
    return {i.filename: z.read(i.filename) for i in z.infolist()}


def _zip(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n, b in files.items():
            z.writestr(n, b)
    return buf.getvalue()


def test_the_pack_holds_every_part_and_verifies_off_the_box(monkeypatch):
    key = _Key()
    data = _offline_pack(monkeypatch, key)
    files = _files(data)
    for name in ("manifest.json", "signature.json", "public_key.pem", "README.txt", "interface-register.json",
                 "clean-core-policy.json", "interface-calls.json", "live-write-gate.json", "security-summary.json",
                 "authorisations/authorisations.md", "authorisations/ecc_read.csv", "live-write-gate-coverage.json",
                 "load-architecture.md", "sbom/python.cdx.json", "sbom/frontend.cdx.json",
                 "licences/THIRD_PARTY_NOTICES.md", "licences/licences-python.md"):
        assert name in files, name
    manifest = json.loads(files["manifest.json"])
    assert manifest["format"] == cp.FORMAT and manifest["product"]["name"] == "Meridian"
    s = manifest["summary"]
    assert s["interfaces"] == len(json.loads(files["interface-register.json"])["interfaces"]) > 40
    assert s["release_state_commit"].startswith("f5ca7597")
    assert s["live_write_gate"] == {"proof_matches_running_gate": True, "write_sites": 17, "write_sites_outside_gate": 0}
    assert s["authorisation_grants"]["rows"] == sum(s["authorisation_grants"][k] for k in
                                                    ("cited", "meridian", "unverified"))
    out = cp.verify_bundle(data)
    assert out["ok"], out
    pem = files["public_key.pem"]
    assert cp.verify_bundle(data, pem)["ok"]


def test_a_changed_file_a_changed_manifest_or_another_key_fails(monkeypatch):
    data = _offline_pack(monkeypatch, _Key())
    files = _files(data)

    changed = dict(files, **{"load-architecture.md": files["load-architecture.md"] + b"\nedited"})
    out = cp.verify_bundle(_zip(changed))
    assert not out["ok"] and {c["name"]: c["ok"] for c in out["checks"]}["files"] is False

    m = json.loads(files["manifest.json"])
    m["summary"]["calls_not_allowed_by_their_policy"] = 0 if m["summary"]["calls_not_allowed_by_their_policy"] else 1
    out = cp.verify_bundle(_zip(dict(files, **{"manifest.json": cp.canonical(m)})))
    assert {c["name"]: c["ok"] for c in out["checks"]}["manifest_hash"] is False

    extra = dict(files, **{"smuggled.txt": b"x"})
    assert "not in the manifest: smuggled.txt" in next(c["detail"] for c in cp.verify_bundle(_zip(extra))["checks"]
                                                        if c["name"] == "files")

    other = Ed25519PrivateKey.generate().public_key().public_bytes(serialization.Encoding.PEM,
                                                                    serialization.PublicFormat.SubjectPublicKeyInfo)
    out = cp.verify_bundle(data, other)  # the installation's published key is not the one that signed
    checks = {c["name"]: c["ok"] for c in out["checks"]}
    assert not out["ok"] and checks["signature"] is False and checks["key_fingerprint"] is False
    assert not cp.verify_bundle(b"not a zip")["ok"]


def test_the_cli_verifies_a_pack(monkeypatch, tmp_path, capsys):
    from scripts.certification_pack import main

    p = tmp_path / "pack.zip"
    p.write_bytes(_offline_pack(monkeypatch, _Key()))
    assert main(["verify", str(p)]) == 0
    assert "verified" in capsys.readouterr().out
    bad = _files(p.read_bytes())
    bad["interface-calls.json"] = b"{}"
    p.write_bytes(_zip(bad))
    assert main(["verify", str(p)]) == 1


def test_the_live_write_gate_proof_is_current_and_leaves_no_write_outside_the_gate():
    from scripts.certification_pack import PROOF, main

    assert main(["proof", "--check"]) == 0
    doc = json.loads(PROOF.read_text())
    assert doc["counts"]["outside_gate"] == 0 and doc["counts"]["write_sites"] >= 14
    assert all(s["reached_through"] != "NOTHING" for s in doc["sites"])


def test_the_api_image_carries_every_static_part():
    docker = (ROOT / "docker/Dockerfile.api.prod").read_text()
    copies = re.findall(r"^COPY (\S+) (\S+)$", docker, re.M)
    needed = [*cp.STATIC.values(), cp.AUTH_DOC, f"{cp.AUTH_DIR}/ecc_read.csv", f"{cp.AUDITS}/pip-audit.json"]
    for rel in needed:
        assert (ROOT / rel).is_file(), rel
        assert any(rel == src.rstrip("/") or (src.endswith("/") and rel.startswith(src)) for src, dst in copies
                   if src == dst or src.rstrip("/") == dst.rstrip("/")), f"docker/Dockerfile.api.prod does not copy {rel}"


# ── the route over Postgres ──────────────────────────────────────────────────────────────────────────────────────

@pg
def test_the_route_builds_a_signed_pack_with_counts_only(monkeypatch):
    from httpx import ASGITransport, AsyncClient

    from api import deps as api_deps
    from api.main import app
    from api.utils import crypto
    from tests.route_auth import patch_tenant

    monkeypatch.setenv("LLM_KEK", Fernet.generate_key().decode())
    monkeypatch.setattr(crypto, "_encryptor", None)
    monkeypatch.delenv("MERIDIAN_INTERFACE_POLICY", raising=False)
    engine = create_engine(URL)
    tid, sid = str(uuid.uuid4()), str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    with engine.begin() as c:
        c.execute(text("INSERT INTO tenants (id, name) VALUES (:id, :id)"), {"id": tid})
        c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tid})
        c.execute(text("INSERT INTO sap_systems (id, tenant_id, name, system_type, host, client, sysnr, "
                       "interface_policy) VALUES (:s, :t, :n, 'ecc', :h, '100', '00', 'released')"),
                  {"s": sid, "t": tid, "n": SECRETS[0], "h": SECRETS[1]})
        for iface, state, calls, refused in (("RFC_READ_TABLE", "noAPI", 0, 4), ("DDIF_FIELDINFO_GET", "classicAPI",
                                                                                  7, 0)):
            c.execute(text(
                "INSERT INTO sap_interface_calls (tenant_id, system_id, run_kind, run_id, interface, kind, method, "
                "state, policy, system_type, technical_user, calls, refused, errors, first_at, last_at) VALUES "
                "(:t, :s, 'extraction', :r, :i, 'rfc', 'RFC', :st, 'released', 'rfc', :u, :c, :rf, 0, :a, :a)"),
                {"t": tid, "s": sid, "r": SECRETS[3], "i": iface, "st": state, "u": SECRETS[2], "c": calls,
                 "rf": refused, "a": now})
    try:
        patch_tenant(monkeypatch, tid)

        async def post(role):
            await api_deps.engine.dispose()
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
                return await c.post("/api/v1/evidence/certification-pack",
                                    headers={"X-User-Role": role, "Authorization": "Bearer test-token"})

        assert asyncio.run(post("viewer")).status_code == 403
        r = asyncio.run(post("admin"))
        assert r.status_code == 200, r.text
        assert r.headers["content-type"] == "application/zip"
        files = _files(r.content)
        assert cp.verify_bundle(r.content)["ok"]
        blob = b"\n".join(files.values())
        for s in SECRETS + (sid, tid):
            assert s.encode() not in blob, f"customer data in the pack: {s}"
        calls = json.loads(files["interface-calls.json"])
        by = {x["interface"]: x for x in calls["rows"]}
        assert by["RFC_READ_TABLE"]["refused"] == 4 and by["RFC_READ_TABLE"]["runs"] == 1
        assert calls["calls_not_allowed_by_their_policy"] == 0 and by["DDIF_FIELDINFO_GET"]["calls"] == 7
        assert json.loads(files["clean-core-policy.json"])["systems_by_type_and_policy"] == {"ecc": {"released": 1}}
        sig = json.loads(files["signature.json"])
        with engine.begin() as c:
            c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tid})
            audit = c.execute(text("SELECT after_json FROM audit_log WHERE tenant_id = :t AND action = "
                                   "'certification.pack_built'"), {"t": tid}).scalar()
            pub = c.execute(text("SELECT public_key FROM signing_keys WHERE tenant_id = :t AND purpose = 'evidence'"),
                            {"t": tid}).scalar()
        assert audit["manifest_sha256"] == sig["manifest_sha256"] == r.headers["x-meridian-manifest-sha256"]
        assert sig["key_fingerprint"] == signing.fingerprint(bytes(pub))
        assert cp.verify_bundle(r.content, signing.pem(bytes(pub)).encode())["ok"]  # the published key
    finally:
        with engine.begin() as c:
            c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tid})
            # the audit chain is append-only, so the tenant stays with its audit row and key; its system goes
            c.execute(text("DELETE FROM sap_systems WHERE tenant_id = :t"), {"t": tid})
        engine.dispose()
