"""Scale benchmark: synthetic parquet at N rows, then the check engine, DQS scoring and the match
engine over it. Each measurement runs in its own subprocess, so peak RSS is that stage alone.

    python scripts/bench_scale.py --sizes 1000000 10000000 --out bench_out
    python scripts/bench_scale.py --sizes 100000 --stages checks dqs match --out bench_out   # smoke

N is the total row count across the five material_master tables (MARA, MARC, MARD, MBEW, MLGN;
22 rows per material at 5 plants) for ``checks``, and the row count of the customer frame for
``match``. ``dqs`` scoring cost depends on the rule count, not on N: it is run at a fixed rule count
and the row-scaled part (CleanRecords over failing keys) at N. Output: results.json + report.md.
Data is synthetic and uniform, so absolute numbers say nothing about real value distributions.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import resource
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

PLANTS = 5
ROWS_PER_MATERIAL = 1 + PLANTS + PLANTS + 2 * PLANTS + 1  # MARA + MARC + MBEW + MARD + MLGN
CHUNK_MATERIALS = 100_000
RSS_CAP_BYTES = 16 * 2**30  # a stage that peaks above this is killed, never left to swap the machine
DQS_RULES = 5_000


def peak_rss() -> int:
    """Peak resident bytes of this process (macOS reports bytes, Linux KiB)."""
    r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return r if sys.platform == "darwin" else r * 1024


def _guard() -> None:
    def watch() -> None:
        while True:
            if peak_rss() > RSS_CAP_BYTES:
                print(json.dumps({"status": "rss_cap", "peak_rss_bytes": peak_rss()}), flush=True)
                os._exit(3)
            time.sleep(0.25)
    threading.Thread(target=watch, daemon=True).start()


# --- generation -------------------------------------------------------------------------------

def gen_materials(total_rows: int, out: Path) -> dict[str, Any]:
    """Chunked: one parquet per table, one row group per chunk of materials; memory stays flat."""
    import bench_mm_checks as b
    materials = max(1, total_rows // ROWS_PER_MATERIAL)
    out.mkdir(parents=True, exist_ok=True)
    writers: dict[str, pq.ParquetWriter] = {}
    rows = dict.fromkeys(b.TABLES, 0)
    t0 = time.perf_counter()
    for start in range(0, materials, CHUNK_MATERIALS):
        n = min(CHUNK_MATERIALS, materials - start)
        for t, df in b.bundle(n, PLANTS, seed=start, start=start).items():
            tbl = pa.Table.from_pandas(df.astype("string[pyarrow]"), preserve_index=False)
            if t not in writers:
                writers[t] = pq.ParquetWriter(out / f"{t}.parquet", tbl.schema)
            writers[t].write_table(tbl)
            rows[t] += len(df)
    for w in writers.values():
        w.close()
    return {"materials": materials, "rows": rows, "total_rows": sum(rows.values()),
            "gen_seconds": round(time.perf_counter() - t0, 2),
            "bytes": sum(p.stat().st_size for p in out.glob("*.parquet"))}


def gen_customers(n: int, out: Path) -> dict[str, Any]:
    """KNA1-shaped frame: ~2% near-duplicate names, 200 countries, so blocks stay under MAX_BLOCK."""
    rng = np.random.default_rng(11)
    out.mkdir(parents=True, exist_ok=True)
    syl = np.array(["KA", "TO", "MI", "RE", "SU", "LO", "NA", "VE", "DI", "PO", "GA", "ZU", "BE", "TH", "ST", "AN"])
    vocab = np.array(["".join(w) for w in syl[rng.integers(0, 16, (6000, 3))]])  # 6000 six-letter words
    suffix = np.array(["LTD", "PTY LTD", "INC", "CC", "SA", "GMBH"])
    name = (rng.choice(vocab, n).astype(object) + " " + rng.choice(vocab, n).astype(object) + " "
            + rng.choice(suffix, n).astype(object))
    dup = rng.random(n) < 0.02
    idx = np.flatnonzero(dup)
    name[idx] = name[np.maximum(idx - 1, 0)]  # exact-name twin of the previous row
    df = pd.DataFrame({
        "KNA1.KUNNR": np.array([f"{i:010d}" for i in range(n)], dtype=object),
        "KNA1.NAME1": name,
        "KNA1.LAND1": rng.choice([f"C{i:03d}" for i in range(200)], n),
        "KNA1.STCEG": np.where(rng.random(n) < 0.3, rng.integers(10**8, 10**9, n).astype(str), ""),
        "KNA1.STCD1": np.where(rng.random(n) < 0.3, rng.integers(10**8, 10**9, n).astype(str), ""),
        "KNA1.STCD2": "", "KNA1.TELF1": np.where(rng.random(n) < 0.5, rng.integers(10**9, 10**10, n).astype(str), ""),
        "KNA1.STRAS": "1 MAIN ROAD", "KNA1.PSTLZ": rng.integers(1000, 9999, n).astype(str), "KNA1.ORT01": "TOWN",
    }).astype("string[pyarrow]")
    pq.write_table(pa.Table.from_pandas(df, preserve_index=False), out / "KNA1.parquet")
    return {"rows": n, "bytes": (out / "KNA1.parquet").stat().st_size}


# --- stages (each runs inside its own subprocess) ----------------------------------------------

def stage_checks(data: Path) -> dict[str, Any]:
    import bench_mm_checks as b
    from checks.frames import ParquetTable, TableFrames
    held = {t: ParquetTable((data / f"{t}.parquet").read_bytes()) for t in b.TABLES}
    rows = sum(p._rows for p in held.values())
    frames = TableFrames(held, module="material_master")
    results, timing, total = b.run({}, frames=frames)
    return {"rows": rows, "rules": len(timing), "seconds": round(total, 2), "rows_per_sec": int(rows / total),
            "errors": [r.check_id for r in results if r.error], "slowest_rules": sorted(
                ((k, round(v, 2)) for k, v in timing.items()), key=lambda kv: -kv[1])[:5]}


def synthetic_results(n: int) -> list[Any]:
    from checks.base import CheckResult
    sev, dim = ("critical", "high", "medium", "low"), ("completeness", "accuracy", "consistency", "validity", "uniqueness")
    return [CheckResult(check_id=f"R{i}", module="m", field="F", severity=sev[i % 4], dimension=dim[i % 5],
                        passed=i % 3 == 0, affected_count=i, total_count=10_000, pass_rate=100.0 - (i % 40),
                        message="", details={}) for i in range(n)]


def stage_dqs(n_rows: int) -> dict[str, Any]:
    from api.services.scoring import CleanRecords, score_module
    res = synthetic_results(DQS_RULES)
    t0 = time.perf_counter()
    reps = 20
    for _ in range(reps):
        score_module(res, {}, module="m")
    score_s = (time.perf_counter() - t0) / reps
    failing = max(1, n_rows // 20)  # 5% of records fail somewhere
    keys = pd.Series([f"MATNR={i:018d}|WERKS=1000" for i in range(failing)], dtype="string")
    cr = CleanRecords("MARA", ["MATNR"], n_rows)
    t0 = time.perf_counter()
    cr.add("R1", keys)
    clean_s = time.perf_counter() - t0
    out = cr.result()
    return {"score_module_rules": DQS_RULES, "score_module_seconds": round(score_s, 4),
            "rules_per_sec": int(DQS_RULES / score_s), "clean_keys": failing, "clean_seconds": round(clean_s, 2),
            "clean_keys_per_sec": int(failing / clean_s) if clean_s else None,
            "clean_reason": out["clean_records"]["reason"]}


def stage_match(data: Path) -> dict[str, Any]:
    from api.services.merge_explain import explain_pair
    from workers.tasks.run_match import MAX_CANDIDATES, PROFILES, profile_candidates
    module = "sd_customer_master"
    df = pd.read_parquet(data / "KNA1.parquet")
    t0 = time.perf_counter()
    found, report = profile_candidates(df, module)
    cand_s = time.perf_counter() - t0
    rules = [{"field": f, "match_type": m, "weight": w, "threshold": t} for f, m, w, t in PROFILES[module]["rules"]]
    cols = [r["field"] for r in rules if r["field"] in df.columns]
    pairs = list(found)[:MAX_CANDIDATES]
    rows = df[cols].to_dict("index") if pairs else {}
    t0 = time.perf_counter()
    for a, c in pairs:
        explain_pair(rules, rows[a], rows[c])
    score_s = time.perf_counter() - t0
    return {"rows": len(df), "candidate_pairs": len(found), "candidate_seconds": round(cand_s, 2),
            "candidate_rows_per_sec": int(len(df) / cand_s), "scored_pairs": len(pairs),
            "score_seconds": round(score_s, 2), "pairs_per_sec": int(len(pairs) / score_s) if score_s else None,
            "passes": {k: v.get("pairs", v.get("status")) for k, v in report.items()}}


# --- orchestration -----------------------------------------------------------------------------

def child(stage: str, arg: str, n: int) -> None:
    _guard()
    t0 = time.perf_counter()
    if stage == "genmm":
        res = gen_materials(n, Path(arg))
    elif stage == "gencust":
        res = gen_customers(n, Path(arg))
    elif stage == "checks":
        res = stage_checks(Path(arg))
    elif stage == "dqs":
        res = stage_dqs(n)
    else:
        res = stage_match(Path(arg))
    print(json.dumps({"status": "ok", "wall_seconds": round(time.perf_counter() - t0, 2),
                      "peak_rss_bytes": peak_rss(), **res}), flush=True)


def spawn(stage: str, arg: str, n: int, timeout: int) -> dict[str, Any]:
    cmd = [sys.executable, __file__, "--child", stage, "--arg", arg, "--n", str(n)]
    t0 = time.perf_counter()
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"status": "timeout", "timeout_seconds": timeout}
    lines = [ln for ln in p.stdout.splitlines() if ln.startswith("{")]
    if lines:
        return json.loads(lines[-1])
    return {"status": "failed", "returncode": p.returncode, "wall_seconds": round(time.perf_counter() - t0, 1),
            "stderr_tail": p.stderr[-400:]}


def hardware() -> dict[str, Any]:
    try:
        cpu = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True).stdout.strip()
        mem = int(subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True).stdout)
    except (OSError, ValueError):
        cpu, mem = platform.processor(), 0
    return {"cpu": cpu, "cores": os.cpu_count(), "ram_gb": round(mem / 2**30), "python": platform.python_version(),
            "os": platform.platform(), "pandas": pd.__version__, "pyarrow": pa.__version__}


def markdown(report: dict[str, Any]) -> str:
    hw = report["hardware"]
    out = [f"# Scale benchmark\n\n{hw['cpu']}, {hw['cores']} cores, {hw['ram_gb']} GB, Python {hw['python']}, "
           f"pandas {hw['pandas']}, pyarrow {hw['pyarrow']}. Stage RSS cap {RSS_CAP_BYTES // 2**30} GB.\n",
           "| stage | N | status | wall s | rows/s | peak RSS GB | detail |", "|---|---|---|---|---|---|---|"]
    for r in report["runs"]:
        rss = f"{r['peak_rss_bytes'] / 2**30:.2f}" if r.get("peak_rss_bytes") else "-"
        rate = r.get("rows_per_sec") or r.get("candidate_rows_per_sec") or r.get("clean_keys_per_sec") or "-"
        detail = {k: v for k, v in r.items() if k in ("rules", "errors", "candidate_pairs", "pairs_per_sec",
                                                      "rules_per_sec", "clean_reason", "returncode", "timeout_seconds")}
        out.append(f"| {r['stage']} | {r['n']:,} | {r['status']} | {r.get('wall_seconds', '-')} | {rate} | {rss} | {detail} |")
    return "\n".join(out) + "\n"


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--sizes", type=int, nargs="+", default=[1_000_000])
    p.add_argument("--stages", nargs="+", default=["checks", "dqs", "match"])
    p.add_argument("--out", default="bench_out")
    p.add_argument("--timeout", type=int, default=3600)
    p.add_argument("--child")
    p.add_argument("--arg", default="")
    p.add_argument("--n", type=int, default=0)
    a = p.parse_args()
    if a.child:
        return child(a.child, a.arg, a.n)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    runs: list[dict[str, Any]] = []
    for n in a.sizes:
        for stage in a.stages:
            gen, arg = ("genmm", str(out / f"mm_{n}")) if stage == "checks" else ("gencust", str(out / f"cust_{n}"))
            if stage != "dqs":
                g = spawn(gen, arg, n, a.timeout)
                runs.append({"stage": gen, "n": n, **g})
                if g["status"] != "ok":
                    continue
            runs.append({"stage": stage, "n": n, **spawn(stage, arg, n, a.timeout)})
            print(json.dumps(runs[-1]), flush=True)
    report = {"hardware": hardware(), "runs": runs}
    (out / "results.json").write_text(json.dumps(report, indent=2))
    (out / "report.md").write_text(markdown(report))


if __name__ == "__main__":
    main()
