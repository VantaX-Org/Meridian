"""Perf budget of docs/phase2/W2-semantic-spec.md section 15: normalisation in the cleaning run. 400,000 material rows
with 40,000 distinct descriptions and five unit columns in at most 20 s and at most 300 MB above the frame (peak resident growth)."""
import time

import numpy as np
import pandas as pd
import pytest

from api.services.cleaning_engine import CleaningEngine
from api.services.country_normalisers import unit_table
from api.services.normalisation import NormContext
from api.services.standardisers import Terms
from tests.test_unit_normaliser import T006, T006A

pytestmark = pytest.mark.perf

ROWS, DISTINCT = 400_000, 40_000
BUDGET_SECONDS, BUDGET_MB = 20, 300


def _rss_mb() -> float:
    import resource
    import sys
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss      # bytes on macOS, kilobytes on Linux
    return peak / (1 << 20) if sys.platform == "darwin" else peak / 1024


def test_400k_descriptions_within_budget():
    rng = np.random.default_rng(11)
    nouns, mods = ["bolt", "nut", "washer", "screw", "pin"], ["s/steel", "galvanised", "zinc plated", "brass", "grade 8"]
    # a realistic master: nine in ten descriptions and units are already in the governed form
    pool = [(f"{rng.choice(mods)} {rng.choice(nouns)} m{rng.integers(4, 40)}x{i}" if i % 10 == 0
             else f"{rng.choice(nouns)} {rng.choice(['BRASS', 'STEEL', 'NYLON'])} M{rng.integers(4, 40)}X{i}").upper()
            if i % 10 else f"{rng.choice(mods)} {rng.choice(nouns)} m{rng.integers(4, 40)}x{i}" for i in range(DISTINCT)]
    desc = np.array(pool, dtype=object)[rng.integers(0, DISTINCT, ROWS)]
    good = {"meins": ["ST", "KG"], "bstme": ["ST"], "gewei": ["KG", "G"], "voleh": ["L"], "meabm": ["M"]}
    bad = {"meins": ["PC", "each", "xx"], "bstme": ["PC"], "gewei": ["kg"], "voleh": ["l"], "meabm": ["m"]}
    df = pd.DataFrame({"matnr": [f"{i:010d}" for i in range(ROWS)], "mtart": rng.choice(["HALB", "FERT"], ROWS),
                       "maktx": desc, **{c: np.where(rng.random(ROWS) < 0.05, rng.choice(bad[c], ROWS), rng.choice(good[c], ROWS)) for c in good}})
    terms = Terms({"s/steel": "stainless steel"}, {"stainless steel": "SS", "galvanised": "GALV", "zinc plated": "ZP"},
                  frozenset(nouns), frozenset())
    tpl = {"id": "t", "name": "t", "material_type": "", "material_group": None, "language": "E", "version": 1,
           "body": {"parts": [{"part": "noun", "required": True}, {"part": "modifier"}, {"part": "attribute"}],
                    "case": "upper", "abbreviate": True, "max_len": 40}}
    norm = NormContext(unit_table({"T006": T006, "T006A": T006A}), [tpl], {"E": terms}, "E", {})
    base = _rss_mb()
    t0 = time.perf_counter()
    cands = CleaningEngine().detect_normalisation(df, "material", "v", "t", norm)
    took = time.perf_counter() - t0
    grew = _rss_mb() - base
    print(f"\nnormalisation of {ROWS} rows: {took:.1f}s, {len(cands)} candidates, +{grew:.0f} MB")
    assert cands and norm.stats["material_types"]
    assert took <= BUDGET_SECONDS
    assert grew <= BUDGET_MB
