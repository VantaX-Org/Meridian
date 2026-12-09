"""Rows/s of a wide read against a fake RFC_READ_TABLE: old per-cell parse vs new, and 1 vs N read processes.

    python scripts/bench_wide_read.py [rows] [procs]      (run from the repo root; no SAP needed)
"""
import os
import sys
import time

import pandas as pd

sys.path.insert(0, os.getcwd())
from sap import rfc  # noqa: E402

N = int(sys.argv[1]) if len(sys.argv) > 1 else 60_000
PROCS = sys.argv[2] if len(sys.argv) > 2 else "3"
NF, W = 216, 14  # MARC-like: 216 fields of 14 bytes -> 6 groups of 512 bytes
NAMES = ["MATNR"] + [f"F{i:03d}" for i in range(NF)]
PER_GROUP = 512 // W - 1


class Fake:
    def call(self, fm, **p):
        names = [f["FIELDNAME"] for f in p["FIELDS"]]
        meta = [{"FIELDNAME": n, "OFFSET": str(i * W), "LENGTH": str(W)} for i, n in enumerate(names)]
        if p.get("NO_DATA") == "X":
            return {"FIELDS": meta, "DATA": []}
        import re
        lo, hi = 0, N
        for op, v in re.findall(r"MATNR\s*(>=|>|<|=)\s*'(\d+)'", " ".join(o["TEXT"] for o in p["OPTIONS"])):
            v = int(v)
            lo, hi = {">=": (max(lo, v), hi), ">": (max(lo, v + 1), hi), "<": (lo, min(hi, v)), "=": (max(lo, v), min(hi, v + 1))}[op]
        rows = range(lo, hi)[p["ROWSKIPS"]:][:p["ROWCOUNT"] or None]
        return {"FIELDS": meta, "DATA": [{"WA": "".join(f"{k:0{W}d}" if n == "MATNR" else f"{n}{k}".ljust(W) for n in names)} for k in rows]}


def _old_parse(result):  # the per-cell parser this replaced
    names = [f["FIELDNAME"].strip() for f in result["FIELDS"]]
    offs = [(int(f["OFFSET"]), int(f["OFFSET"]) + int(f["LENGTH"])) for f in result["FIELDS"]]
    return pd.DataFrame([[r["WA"][s:e].strip(" ") for s, e in offs] for r in result["DATA"]], columns=names)


def child():
    c = rfc.RFCConnector(parallel=1)
    c._conn, c._read_function = Fake(), rfc.READ_TABLE
    return c


def run(procs: str) -> float:
    os.environ["MERIDIAN_RFC_PROCS"] = procs
    c = child()
    c._child_factory = child
    t = time.perf_counter()
    n = sum(len(x) for x in c.read_table_chunks("MARC", NAMES, ["MATNR"], page_size=20_000))
    assert n == N, n
    return N / (time.perf_counter() - t)


if __name__ == "__main__":
    wa = [{"WA": "".join(f"{k:0{W}d}" for _ in range(PER_GROUP + 1))} for k in range(50_000)]
    meta = [{"FIELDNAME": f"F{i}", "OFFSET": str(i * W), "LENGTH": str(W)} for i in range(PER_GROUP + 1)]
    offs = [(i * W, i * W + W) for i in range(PER_GROUP + 1)]
    t = time.perf_counter()
    pd.DataFrame([[r["WA"][s:e].strip(" ") for s, e in offs] for r in wa])
    old = 50_000 / (time.perf_counter() - t)
    t = time.perf_counter()
    rfc._parse_rfc_result({"FIELDS": meta, "DATA": wa})
    new = 50_000 / (time.perf_counter() - t)
    print(f"parse one group: old {old:,.0f} rows/s, new {new:,.0f} rows/s ({new / old:.1f}x)")
    new_parse = rfc._parse_rfc_result
    rfc._parse_rfc_result = _old_parse
    before = run("1")
    rfc._parse_rfc_result = new_parse
    print(f"end to end before (old parse, 1 process): {before:,.0f} rows/s")
    print(f"end to end (fake SAP, includes fake-server cost): 1 process {run('1'):,.0f} rows/s, "
          f"{PROCS} processes {run(PROCS):,.0f} rows/s")
