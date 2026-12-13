"""The two match-engine speed-ups must not change results; the scale harness must run end to end."""
import json
import random
import subprocess
import sys
from pathlib import Path

import pandas as pd

from sap.deterministic.normalize import LEGAL_SUFFIXES, collapse_whitespace, strip_legal_suffix
from workers.tasks.run_match import _normalised

ROOT = Path(__file__).resolve().parent.parent


def _reference(value: object) -> str:
    """strip_legal_suffix as it was before the per-call suffix tables were precomputed."""
    s = collapse_whitespace(value)
    if not s:
        return ""
    lowered = s.lower()
    for suffix in LEGAL_SUFFIXES:
        suf = suffix.lower()
        for sep in (" ", ", ", ",", " - ", "-"):
            needle = f"{sep}{suf}"
            if lowered.endswith(needle):
                return s[: len(s) - len(needle)].rstrip(" ,-")
        if lowered == suf:
            return ""
    return s


def test_strip_legal_suffix_matches_reference():
    rnd = random.Random(7)
    words = ["Acme", "Foo Bar", "x", "", "  ", "Müller"]
    sufs = [s for s in LEGAL_SUFFIXES if s] + ["zzz"]
    seps = [" ", ", ", ",", " - ", "-", ""]
    for _ in range(3000):
        v = rnd.choice(words) + rnd.choice(seps) + rnd.choice(sufs)
        if rnd.random() < 0.3:
            v = v.upper()
        assert strip_legal_suffix(v) == _reference(v), v
    assert strip_legal_suffix(None) == "" and strip_legal_suffix(float("nan")) == _reference(float("nan"))


def test_normalised_keeps_blanks_and_caches():
    df = pd.DataFrame({"n": ["Acme Ltd", "Acme Ltd", None, float("nan"), "Beta INC"]})
    out = _normalised(df, "n", "name_legal")
    assert out.tolist()[2:4] == ["", ""]
    assert out[0] == out[1] and out[0] != out[4]


def test_bench_harness_smoke(tmp_path):
    out = tmp_path / "o"
    subprocess.run([sys.executable, str(ROOT / "scripts/bench_scale.py"), "--sizes", "2200", "--stages", "checks", "dqs",
                    "--out", str(out), "--timeout", "300"], check=True, capture_output=True)
    runs = json.loads((out / "results.json").read_text())["runs"]
    assert {r["stage"] for r in runs} >= {"checks", "dqs"} and all(r["status"] == "ok" for r in runs)
    assert (out / "report.md").exists()
