#!/usr/bin/env python3
"""Verify a Meridian evidence pack off the box.

    python verify_evidence.py pack.zip [--public-key key.pem]

Needs Python 3 and the ``cryptography`` package, nothing from Meridian. Checks, in order:

  1. manifest.json hashes (SHA-256 of its exact bytes) to the hash signature.json states.
  2. The signature is a valid Ed25519 signature, by the public key, over  b"meridian-evidence/1\\n" + the 32 raw
     bytes of that hash. The key is the one given with --public-key, else public_key.pem in the zip. Pass the key you
     recorded yourself: a key taken from the zip proves the zip is self-consistent, not who made it.
  3. The key's SHA-256 fingerprint equals the one the pack names.
  4. Every attachment the manifest lists is in the zip with the SHA-256 and size stated.

Prints OK, or the first failure, and exits 0 or 1.
"""
import argparse
import hashlib
import json
import sys
import zipfile

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

TAG = b"meridian-evidence/1\n"


def verify(zip_path: str, key_pem: bytes | None = None) -> str | None:
    """None when the pack is intact, else the first failure."""
    try:
        z = zipfile.ZipFile(zip_path)
        names = set(z.namelist())
        for need in ("manifest.json", "signature.json"):
            if need not in names:
                return f"{need} is missing from the zip"
        manifest_bytes = z.read("manifest.json")
        sig = json.loads(z.read("signature.json"))
        digest = hashlib.sha256(manifest_bytes).hexdigest()
        if digest != sig.get("manifest_sha256"):
            return "manifest.json has been changed: its hash is not the signed one"
        if key_pem is None:
            if "public_key.pem" not in names:
                return "no public key: give one with --public-key"
            key_pem = z.read("public_key.pem")
        key = serialization.load_pem_public_key(key_pem)
        if not isinstance(key, Ed25519PublicKey):
            return "the public key is not an Ed25519 key"
        raw = key.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        if hashlib.sha256(raw).hexdigest() != sig.get("key_fingerprint"):
            return "the public key is not the one this pack was signed with (fingerprint differs)"
        try:
            key.verify(bytes.fromhex(sig["signature"]), TAG + bytes.fromhex(digest))
        except (InvalidSignature, ValueError, KeyError):
            return "the signature does not verify"
        manifest = json.loads(manifest_bytes)
        for a in manifest.get("attachments", []):
            if a["name"] not in names:
                return f"attachment {a['name']} is missing from the zip"
            data = z.read(a["name"])
            if hashlib.sha256(data).hexdigest() != a["sha256"] or len(data) != a["bytes"]:
                return f"attachment {a['name']} has been changed"
    except (zipfile.BadZipFile, json.JSONDecodeError, ValueError, KeyError, OSError) as e:
        return f"the pack could not be read: {type(e).__name__}: {e}"
    return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Verify a Meridian evidence pack.")
    ap.add_argument("pack", help="the downloaded pack zip")
    ap.add_argument("--public-key", help="PEM public key you recorded; default is the one inside the zip")
    a = ap.parse_args(argv)
    pem = None
    if a.public_key:
        with open(a.public_key, "rb") as f:
            pem = f.read()
    failure = verify(a.pack, pem)
    print("OK" if failure is None else f"FAILED: {failure}")
    return 0 if failure is None else 1


if __name__ == "__main__":
    sys.exit(main())
