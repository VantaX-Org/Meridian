#!/usr/bin/env python3
"""The SAP certification evidence pack (api/services/certification_pack.py), from the command line.

    python3 scripts/certification_pack.py build --tenant <uuid> [--out pack.zip]
        collect, sign and write the pack of the installed version (needs DATABASE_URL and the signing key's LLM_KEK)
    python3 scripts/certification_pack.py verify pack.zip [--key published.pem]
        check a pack off the box; exit 1 when any check fails
    python3 scripts/certification_pack.py proof [--check]
        write (or check) docs/sap/certification/live-write-gate-coverage.json, the live-write gate's static proof,
        from the scan of tests/test_live_write_gate_coverage.py

Author: NXT Jidoku.
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

PROOF = ROOT / "docs/sap/certification/live-write-gate-coverage.json"


def proof() -> str:
    """The gate's write surface, senders and policies, and every SAP write call site with what guards it."""
    from api.services import live_write_gate as gate
    from tests import test_live_write_gate_coverage as cov

    sites = []
    for s in cov._write_sites():
        sender = next((q for q in s.chain if q in gate.SENDERS), None)
        sites.append({"file": s.file, "function": s.chain[-1] if s.chain else "<module>", "target": s.target,
                      "reached_through": "live_write_gate.opened" if s.gated else (f"sender {sender}" if sender
                                                                                    else "NOTHING")})
    sites.sort(key=lambda x: (x["file"], x["function"], x["target"], x["reached_through"]))
    doc = {
        "generated_by": "python3 scripts/certification_pack.py proof",
        "proved_by": ["tests/test_live_write_gate_coverage.py", "tests/test_live_write_gate.py"],
        "write_surface": sorted(cov.WRITE_SURFACE),
        "senders": sorted(gate.SENDERS),
        "policies": sorted(gate.POLICIES),
        "policy_checks": {k: {f: v for f, v in asdict(p).items() if f not in ("off_detail",)}
                          for k, p in sorted(gate.POLICIES.items())},
        "sites": sites,
        "counts": {"write_sites": len(sites), "outside_gate": sum(1 for x in sites if x["reached_through"] == "NOTHING")},
    }
    return json.dumps(doc, indent=2, sort_keys=True) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--tenant", required=True)
    b.add_argument("--out", default="meridian-certification-pack.zip")
    v = sub.add_parser("verify")
    v.add_argument("zip")
    v.add_argument("--key", help="the installation's published public key (PEM); default: the key in the zip")
    p = sub.add_parser("proof")
    p.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)

    if a.cmd == "proof":
        body = proof()
        if a.check:
            if not PROOF.is_file() or PROOF.read_text() != body:
                print(f"{PROOF.relative_to(ROOT)} is not current; run python3 scripts/certification_pack.py proof")
                return 1
            print(f"{PROOF.relative_to(ROOT)} current")
            return 0
        PROOF.parent.mkdir(parents=True, exist_ok=True)
        PROOF.write_text(body)
        print(f"wrote {PROOF.relative_to(ROOT)}")
        return 0

    from api.services import certification_pack as cp

    if a.cmd == "verify":
        out = cp.verify_bundle(Path(a.zip).read_bytes(), Path(a.key).read_bytes() if a.key else None)
        for c in out["checks"]:
            print(f"{'ok  ' if c['ok'] else 'FAIL'} {c['name']}" + (f": {c['detail']}" if c["detail"] else ""))
        print(f"pack {out.get('pack_id')} version {out.get('version')}: {'verified' if out['ok'] else 'NOT verified'}")
        return 0 if out["ok"] else 1

    from workers.db import get_sync_engine, tenant_session

    with tenant_session(get_sync_engine(), a.tenant) as s:
        block, data = cp.build(s, a.tenant)
        s.commit()
    Path(a.out).write_bytes(data)
    print(f"wrote {a.out} ({len(data)} bytes), pack {block['pack_id']}, manifest sha256 {block['manifest_sha256']}, "
          f"key {block['key_fingerprint'][:16]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
