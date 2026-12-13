#!/usr/bin/env python3
"""Offline link check of an audit log CSV exported from GET /api/v1/audit/export.

Usage: verify_audit_export.py audit_log.csv     (exit 0 = no broken link, 1 = broken link)

Checks that every row's prev_hash equals the row_hash of the row before it (chain_seq n-1). A filtered export has
gaps: they are reported, not failed, because the rows between are simply not in the file. This does NOT recompute
row_hash (that needs the payload hash the database computes); GET /api/v1/audit/verify does that in the database.
"""
from __future__ import annotations

import csv
import sys


def check_links(rows: list[dict]) -> dict:
    rows = sorted((r for r in rows if r.get("chain_seq")), key=lambda r: int(r["chain_seq"]))
    broken: list[int] = []
    gaps: list[tuple[int, int]] = []
    for prev, cur in zip(rows, rows[1:]):
        a, b = int(prev["chain_seq"]), int(cur["chain_seq"])
        if b == a + 1:
            if cur["prev_hash"] != prev["row_hash"]:
                broken.append(b)
        else:
            gaps.append((a + 1, b - 1))
    return {"rows": len(rows), "broken_links": broken, "gaps": gaps, "ok": not broken}


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__)
        return 2
    with open(argv[1], newline="", encoding="utf-8") as f:
        result = check_links(list(csv.DictReader(f)))
    print(result)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
