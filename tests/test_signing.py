"""Ed25519 signing of evidence (docs/phase2/W4-programme-spec.md section 8.5). Pure: no database."""
import datetime
import logging

import pytest
from cryptography.fernet import Fernet

from api.services import signing
from api.utils import crypto

TAG = b"meridian-evidence/1\n"
DIGEST = bytes(range(32))


@pytest.fixture(autouse=True)
def kek(monkeypatch):
    monkeypatch.setenv("LLM_KEK", Fernet.generate_key().decode())
    monkeypatch.setattr(crypto, "_encryptor", None)


def test_sign_and_verify():
    pub, enc = signing.new_material()
    sig = signing.sign_with(enc, TAG, DIGEST)
    assert len(sig) == 64 and len(pub) == 32
    assert signing.verify(pub, TAG, DIGEST, sig)


def test_changed_digest_tag_signature_or_key_fail():
    pub, enc = signing.new_material()
    sig = signing.sign_with(enc, TAG, DIGEST)
    assert not signing.verify(pub, TAG, DIGEST[:-1] + b"\xff", sig)
    assert not signing.verify(pub, b"meridian-certificate/1\n", DIGEST, sig)
    assert not signing.verify(pub, TAG, DIGEST, sig[:-1] + bytes([sig[-1] ^ 1]))
    assert not signing.verify(pub, TAG, DIGEST, b"short")
    assert not signing.verify(signing.new_material()[0], TAG, DIGEST, sig)


def test_seed_is_encrypted_and_never_returned_or_logged(caplog):
    caplog.set_level(logging.DEBUG)
    pub, enc = signing.new_material()
    seed = crypto.get_llm_encryptor().decrypt(enc.decode())
    assert seed not in enc.decode() and len(bytes.fromhex(seed)) == 32
    signing.sign_with(enc, TAG, DIGEST)
    row = {"id": "k", "fingerprint": signing.fingerprint(pub), "algorithm": "ed25519", "private_key_enc": enc,
           "created_at": datetime.datetime(2026, 1, 1), "retired_at": None, "public_key": pub}
    shown = signing._public(row)
    assert "private_key_enc" not in shown and seed not in str(shown) and seed not in caplog.text
    assert "-----BEGIN PUBLIC KEY-----" in signing.pem(pub)


def test_a_wrong_key_encryption_key_cannot_sign(monkeypatch):
    _, enc = signing.new_material()
    monkeypatch.setenv("LLM_KEK", Fernet.generate_key().decode())
    monkeypatch.setattr(crypto, "_encryptor", None)
    with pytest.raises(Exception):
        signing.sign_with(enc, TAG, DIGEST)


def test_rotation_keeps_the_old_key_verifying():
    old_pub, old_enc = signing.new_material()
    sig = signing.sign_with(old_enc, TAG, DIGEST)
    new_pub, new_enc = signing.new_material()  # the new active key
    assert signing.fingerprint(old_pub) != signing.fingerprint(new_pub)
    assert signing.verify(old_pub, TAG, DIGEST, sig)  # retired keys are only ever used to verify
    assert not signing.verify(new_pub, TAG, DIGEST, sig)
