"""scripts/verify_evidence.py: an auditor's offline check of a downloaded pack (docs/phase2/W4-programme-spec.md 8.7)."""
import ast
import hashlib
import io
import json
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from api.services import evidence, signing
from api.utils import crypto

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "verify_evidence.py"


@pytest.fixture
def pack(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_KEK", Fernet.generate_key().decode())
    monkeypatch.setattr(crypto, "_encryptor", None)
    pub, enc = signing.new_material()
    rules = b'{"check_id":"MM001"}\n'
    manifest = evidence.canonical({"format": evidence.FORMAT, "objects": [], "attachments": [
        {"name": "rules.jsonl", "sha256": hashlib.sha256(rules).hexdigest(), "bytes": len(rules)}]})
    digest = hashlib.sha256(manifest).hexdigest()
    sig = {"manifest_sha256": digest, "key_fingerprint": signing.fingerprint(pub),
           "signature": signing.sign_with(enc, evidence.TAG, bytes.fromhex(digest)).hex()}
    files = {"manifest.json": manifest, "signature.json": json.dumps(sig).encode(),
             "public_key.pem": signing.pem(pub).encode(), "rules.jsonl": rules}
    return tmp_path, files, pub


def write(tmp_path, files, name="pack.zip"):
    p = tmp_path / name
    with zipfile.ZipFile(p, "w") as z:
        for n, b in files.items():
            z.writestr(n, b)
    return str(p)


def run(*args):
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True)


def test_accepts_a_downloaded_pack(pack):
    tmp, files, _ = pack
    r = run(write(tmp, files))
    assert r.returncode == 0 and r.stdout.strip() == "OK"


def test_accepts_the_key_given_on_the_command_line(pack):
    tmp, files, pub = pack
    (tmp / "k.pem").write_text(signing.pem(pub))
    assert run(write(tmp, {k: v for k, v in files.items() if k != "public_key.pem"}), "--public-key",
               str(tmp / "k.pem")).returncode == 0


def test_rejects_an_edited_manifest(pack):
    tmp, files, _ = pack
    r = run(write(tmp, {**files, "manifest.json": files["manifest.json"].replace(b"objects", b"0bjects")}))
    assert r.returncode == 1 and "manifest.json has been changed" in r.stdout


def test_rejects_an_edited_attachment_a_foreign_key_and_a_bad_signature(pack):
    tmp, files, _ = pack
    assert "attachment rules.jsonl has been changed" in run(write(tmp, {**files, "rules.jsonl": b"{}\n"})).stdout
    other, _ = signing.new_material()
    foreign = run(write(tmp, {**files, "public_key.pem": signing.pem(other).encode()})).stdout
    assert "fingerprint differs" in foreign
    sig = json.loads(files["signature.json"])
    sig["signature"] = "00" * 64
    assert "does not verify" in run(write(tmp, {**files, "signature.json": json.dumps(sig).encode()})).stdout


def test_a_missing_attachment_and_a_non_zip_fail(pack):
    tmp, files, _ = pack
    assert run(write(tmp, {k: v for k, v in files.items() if k != "rules.jsonl"})).returncode == 1
    (tmp / "x.zip").write_text("nope")
    assert run(str(tmp / "x.zip")).returncode == 1


def test_imports_no_application_module():
    top = set()
    for n in ast.walk(ast.parse(SCRIPT.read_text())):
        if isinstance(n, ast.Import):
            top |= {a.name.split(".")[0] for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            top.add((n.module or "").split(".")[0])
    assert top <= set(sys.stdlib_module_names) | {"cryptography"}
