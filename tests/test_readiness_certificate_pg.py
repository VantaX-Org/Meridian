"""The certificate carries readiness, forecast and shadow figures per object and a signature that verifies with the
tenant's public key. Lane D's signing module is faked here with a real Ed25519 key until it merges; after the merge the
same test can drop the fake and read the key through signing.public_keys."""
from __future__ import annotations

import pytest
from cryptography.hazmat.primitives.asymmetric import ed25519

from api.services import readiness_certificate as rc
from api.services import readiness_forecast as rf
from api.services import signing
from tests._w4b_seed import issue, seed, session, today
from tests.m2_client import headers, make_client
from tests.test_ledger_support import PG, owner, q  # noqa: F401
from tests.test_m2_certificate_pg import CLEAN, no_object_store  # noqa: F401

pytestmark = PG


async def as_user(monkeypatch, tid, sub):
    deps, client = make_client(monkeypatch, tid, sub)
    await deps.engine.dispose()
    return client


@pytest.mark.anyio
async def test_certificate_carries_readiness_forecast_shadow_and_a_verifying_signature(owner, monkeypatch):
    key = ed25519.Ed25519PrivateKey.generate()
    monkeypatch.setattr(signing, "sign", lambda _s, _t, tag, digest: (key.sign(tag + digest), "k-1", "ab:cd"))
    s = seed(owner, findings=CLEAN)
    for n in range(30):
        issue(owner, s, f"MATNR={n:018d}")     # open criticals: shown on the certificate, they do not refuse it
    with session(owner, s["tid"]) as ses:
        rf.snapshot(ses, s["tid"], s["wave"], today())
    async with await as_user(monkeypatch, s["tid"], s["ann"]) as client:
        r = await client.post(f"/api/v1/migration/waves/{s['wave']}/certificate", headers=headers("programme_lead"))
        assert r.status_code == 201, r.text
        assert r.json()["key_fingerprint"] == "ab:cd"
        listed = (await client.get(f"/api/v1/migration/waves/{s['wave']}/certificate",
                                   headers=headers("programme_lead"))).json()["versions"][0]
    assert listed["key_fingerprint"] == "ab:cd" and listed["signature"] == r.json()["signature"]
    row = q(owner, s["tid"], "SELECT content, content_sha256, signature, key_fingerprint FROM wave_certificates "
                             "WHERE wave_id = :w", w=s["wave"])[0]
    content, sha, sig, fp = row
    obj = content["objects"][0]
    assert obj["readiness"]["open_rule"] == 30 and obj["readiness"]["score"] == 97.0
    assert obj["forecast"]["status"] and obj["shadow"] == {"predicted_fail": 0, "match_rate": None}
    assert content["readiness_taken_on"] == today().isoformat() and fp == "ab:cd"
    assert sha == rc.content_hash(content)
    key.public_key().verify(bytes(sig), rc.SIGN_TAG + bytes.fromhex(sha))
