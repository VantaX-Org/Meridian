"""Fixtures of the large tenant proof (docs/phase2/W5-scale-aletheia-spec.md section 13). Run with
``PERF_PROFILE=S pytest -m perf_scale tests/perf`` (XS default: a smoke tier of one hundredth of S).

The tenant is written once per profile by ``scripts/perf/make_tenant.py`` in a child process, so this process's peak
resident memory is only the stage under test. ``PERF_TENANT_DIR`` reuses a tenant already on disk."""
from __future__ import annotations

import json
import os
import resource
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PROFILE = os.environ.get("PERF_PROFILE", "XS").upper()
WORKER_MB = int(os.environ.get("PERF_WORKER_MEM_MB", "8192"))  # MERIDIAN_WORKER_MEM_LIMIT; the cap the proof must stay under
# (S seconds, L seconds) per stage, spec 13.2 (and the owning wave's spec where noted); XS uses S, M and L scale the
# S figure by row count and are capped at L. None = the spec sets no wall budget at L: the figure is recorded and
# only the S-scaled bound is asserted.
BUDGETS = {
    "extract_to_columnar": (30, 300),        # no spec figure: scale step's own, one write of MARC
    "delta": (20, 240),                       # 7.1: one table, 1% changed
    "source_edit_guard": (10, 60),            # Wave 1
    "carry_forward_join": (15, 300),          # Wave 1: the decision/finding join, not the Postgres statements
    "check_run": (60, None),                  # existing 400k test: 60 s per 400k rows, recorded at L
    "attr_distinct": (60, 900),               # 6: stages 1 and 2, distinct texts over AUSP
    "key_forecast": (30, None),               # W2 section 15: 30 s per 400k x 400k
    "blast_totals": (30, 600),                # W4 open-document totals; no spec figure, scale step's own
    "evidence_totals": (30, 600),             # W4 section 12: 300 s per 5,000,000 rows
}


def budget(stage: str) -> float:
    from scripts.perf.make_tenant import PROFILES

    s, l = BUDGETS[stage]
    ratio = PROFILES[PROFILE]["mara"] / PROFILES["S"]["mara"]
    scaled = max(s, s * ratio)
    return min(scaled, l) if l else scaled


def rss_mb() -> float:
    r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return r / (1 << 20) if sys.platform == "darwin" else r / 1024


@pytest.fixture(scope="session")
def tenant(tmp_path_factory):
    from api.config import settings
    from scripts.perf.make_tenant import make

    out = os.environ.get("PERF_TENANT_DIR") or str(tmp_path_factory.mktemp("tenant"))
    mf = Path(out) / settings.minio_bucket_uploads / "staging" / "perf" / "manifest.json"
    if not mf.exists():
        subprocess.run([sys.executable, str(ROOT / "scripts/perf/make_tenant.py"), "--profile", PROFILE, "--out", out,
                        "--bucket", settings.minio_bucket_uploads], check=True, cwd=ROOT, stdout=subprocess.DEVNULL)
    m = json.loads(mf.read_text())
    return {"dir": out, "root": mf.parent, "manifest": m}


@pytest.fixture
def duck(tmp_path, monkeypatch):
    from api.config import settings

    monkeypatch.setattr(settings, "duckdb_temp_dir", str(tmp_path / "duck"))
    return tmp_path / "duck"


def _dir_mb(p: Path) -> float:
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) / (1 << 20) if p.exists() else 0.0


@pytest.fixture
def measure(request, duck):
    """``with measure("stage") as m:`` times the block, tracks resident growth and the DuckDB temp high-water mark,
    asserts the wall budget, and appends one JSON line to ``perf-results/<profile>.jsonl``."""
    @contextmanager
    def _m(stage: str, rows: int | None = None, extra_mb: float | None = None):
        peak = [0.0]
        stop = threading.Event()

        def poll():
            while not stop.wait(0.2):
                peak[0] = max(peak[0], _dir_mb(duck))

        th = threading.Thread(target=poll, daemon=True)
        th.start()
        before, t0 = rss_mb(), time.perf_counter()
        rec: dict = {}
        try:
            yield rec
        finally:
            took = time.perf_counter() - t0
            stop.set()
            th.join()
            lim = budget(stage)
            rec.update(profile=PROFILE, stage=stage, seconds=round(took, 2), budget_seconds=round(lim, 1), rows=rows,
                       rss_peak_mb=round(rss_mb()), rss_growth_mb=round(rss_mb() - before),
                       temp_high_water_mb=round(peak[0]), at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
            out = Path(os.environ.get("PERF_RESULTS_DIR", ROOT / "perf-results"))
            out.mkdir(parents=True, exist_ok=True)
            with open(out / f"{PROFILE}.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, sort_keys=True) + "\n")
            print(f"\n[perf_scale {PROFILE}] {stage}: {took:.1f}s of {lim:.0f}s, rss +{rec['rss_growth_mb']} MB "
                  f"(peak {rec['rss_peak_mb']} MB), temp {rec['temp_high_water_mb']} MB")
            assert took <= lim, f"{stage}: {took:.1f}s over the {lim:.0f}s budget"
            assert rss_mb() <= 0.6 * WORKER_MB, f"{stage}: resident {rss_mb():.0f} MB over 60% of the worker limit"
            if extra_mb is not None:
                assert rss_mb() - before <= extra_mb, f"{stage}: grew {rss_mb() - before:.0f} MB, limit {extra_mb:.0f} MB"
    return _m
