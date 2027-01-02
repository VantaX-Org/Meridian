#!/usr/bin/env python3
"""Write the technical-user authorisation templates from the SAP interface register.

    python3 scripts/gen_auth_templates.py          # rewrite docs/sap/authorisations.md and docs/sap/auth/*.csv
    python3 scripts/gen_auth_templates.py --check  # exit 1 when a generated file is stale, missing or extra

The content comes from sap/authorisations.py (sap/interfaces.yaml + sap/authorisations.yaml + the extraction
registry). Offline: reads the repository only. Author: NXT Jidoku.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sap import authorisations as auth  # noqa: E402

AUTH_DIR = ROOT / "docs/sap/auth"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="fail when a generated file is not current")
    args = ap.parse_args(argv)
    docs = auth.documents()
    present = {f"docs/sap/auth/{p.name}" for p in AUTH_DIR.glob("*.csv")}
    if args.check:
        stale = [p for p, body in docs.items() if not (ROOT / p).is_file() or (ROOT / p).read_text() != body]
        extra = sorted(present - set(docs))
        if stale or extra:
            print("Authorisation templates are not current; run python3 scripts/gen_auth_templates.py")
            for p in stale:
                print(f"  stale or missing: {p}")
            for p in extra:
                print(f"  no longer generated: {p}")
            return 1
        n = auth.counts(auth.templates())
        print(f"authorisation templates current: {len(docs)} files, {n['rows']} grants "
              f"({n['cited']} cited, {n['meridian']} meridian, {n['unverified']} unverified)")
        return 0
    AUTH_DIR.mkdir(parents=True, exist_ok=True)
    for p in present - set(docs):
        (ROOT / p).unlink()
    for p, body in docs.items():
        (ROOT / p).write_text(body)
    n = auth.counts(auth.templates())
    print(f"wrote {len(docs)} files: {n['rows']} grants ({n['cited']} cited, {n['meridian']} meridian, {n['unverified']} unverified)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
