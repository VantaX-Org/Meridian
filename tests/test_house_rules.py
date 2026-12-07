"""Learned house rules: deterministic, chunk-invariant miners."""
from collections import Counter

import numpy as np
import pandas as pd

from checks import house_rules as hr
from sap.ddic import get_dictionary


def test_value_set_rule_dependency_with_violators():
    # ROH: 990 F + 10 E → S={F}; FERT: 600 E + 400 X → S={E, X} covers 100%.
    counts = Counter({("ROH", "F"): 990, ("ROH", "E"): 10, ("FERT", "E"): 600, ("FERT", "X"): 400})
    p = hr.value_set_rule(counts, rows=2000, det="MARA.MTART", dep="MARC.BESKZ")
    assert p is not None and p.kind == "value_set"
    assert p.body["allowed"] == {"FERT": ["E", "X"], "ROH": ["F"]}
    assert p.violations == 10 and p.support_rows == 2000
    assert abs(p.confidence - 0.995) < 1e-9


def test_single_value_groups_are_a_dependency():
    counts = Counter({("ROH", "F"): 990, ("ROH", "E"): 10, ("FERT", "E"): 1000})
    p = hr.value_set_rule(counts, rows=2000, det="MARA.MTART", dep="MARC.BESKZ")
    assert p is not None and p.kind == "dependency" and p.body["check_class"] == "dependency_check"


def test_rejections():
    perfect = Counter({("ROH", "F"): 1000, ("FERT", "E"): 1000})
    assert hr.value_set_rule(perfect, 2000, "A.X", "A.Y") is None                      # nothing to flag
    same = Counter({("ROH", "F"): 990, ("ROH", "E"): 10, ("FERT", "F"): 995, ("FERT", "E"): 5})
    assert hr.value_set_rule(same, 2000, "A.X", "A.Y") is None                         # A adds nothing
    wide = Counter({("ROH", str(i)): 100 for i in range(10)} | {("FERT", "E"): 990, ("FERT", "Q"): 10})
    assert hr.value_set_rule(wide, 2000, "A.X", "A.Y") is None                         # |S| > 5
    small = Counter({("ROH", "F"): 150, ("ROH", "E"): 5})
    assert hr.value_set_rule(small, 155, "A.X", "A.Y") is None                         # < MIN_GROUP_ROWS


def test_pair_counts_are_chunk_invariant_and_cap_cardinality():
    i = np.arange(3000)
    df = pd.DataFrame({"T.A": np.where(i % 2 == 0, "ROH", "FERT"), "T.B": np.where(i % 3 == 0, "x", "y"),
                       "T.ID": [str(v) for v in i]})
    whole, parts = hr.PairCounts([("T.A", "T.B"), ("T.ID", "T.B")]), hr.PairCounts([("T.A", "T.B"), ("T.ID", "T.B")])
    whole.add(df)
    for s in range(0, 3000, 700):
        parts.add(df.iloc[s:s + 700])
    assert whole.counts == parts.counts and whole.rows == parts.rows == 3000
    assert ("T.ID", "T.B") not in whole.counts  # 3000 distinct determinants > CARD_MAX


def test_shape_regex_is_anchored_and_run_length_encoded():
    import re
    rx = hr.shape_regex("AA-9999")
    assert rx == r"^[^\W\d_]{2}\-\d{4}$"
    assert re.match(rx, "MG-0042") and not re.match(rx, "MG-42") and not re.match(rx, "MG-00421")


def test_format_rule_from_chunks():
    vals = pd.Series([f"MG-{i % 50:04d}" for i in range(2000)])
    vals[::50] = "misc"                                  # 2% off-format
    sc = hr.ShapeCounts(["MARA.MATKL"])
    for s in range(0, 2000, 300):
        sc.add(pd.DataFrame({"MARA.MATKL": vals.iloc[s:s + 300]}))
    p = hr.format_rule(sc.counts["MARA.MATKL"], "MARA.MATKL")
    assert p is not None and p.kind == "format" and p.violations == 40
    assert p.body == {"check_class": "regex_check", "field": "MARA.MATKL", "pattern": r"^[^\W\d_]{2}\-\d{4}$",
                      "dimension": "validity", "lift": 1.0, "message": p.body["message"]}


def test_format_rule_needs_rows_and_dominance():
    assert hr.format_rule(Counter({"AA": 990, "99": 9}), "T.F") is None             # < FORMAT_MIN_ROWS
    assert hr.format_rule(Counter({"AA": 900, "99": 200}), "T.F") is None           # < 95%
    assert hr.format_rule(Counter({"A" * 20: 2000, "9": 10}), "T.F") is None        # capped shape


def _weights(n: int = 4000) -> pd.DataFrame:
    i = np.arange(n)
    mtart = np.where(i % 2 == 0, "ROH", "FERT")
    w = np.where(mtart == "ROH", 1 + (i % 10), 100 + (i % 100)).astype(float)
    w[::211] = 99999.0
    return pd.DataFrame({"MARA.MTART": mtart, "MARA.BRGEW": w.astype(str)})


def test_fit_ranges_nearest_quantiles_padded():
    r = hr.fit_ranges(_weights(), "MARA.MTART", "MARA.BRGEW")
    lo, hi = r["ROH"]
    # ROH weights cycle 1..9 (odd only, since i is even); p97.5 nearest-rank lands on 9 before
    # the 10% span pad, so lo/hi sit just outside [1, 9], nowhere near the 99999 outlier.
    assert lo < 1.0 and 9.0 < hi < 99999.0
    assert r == hr.fit_ranges(_weights(), "MARA.MTART", "MARA.BRGEW")   # deterministic


def test_range_rule_counts_violations_over_chunks():
    df = _weights()
    fitted = {("MARA.MTART", "MARA.BRGEW"): hr.fit_ranges(df, "MARA.MTART", "MARA.BRGEW")}
    rc = hr.RangeCounts(fitted)
    for s in range(0, len(df), 900):
        rc.add(df.iloc[s:s + 900])
    key = ("MARA.MTART", "MARA.BRGEW")
    assert rc.violations[key] == 19                                       # every 211th row
    p = hr.range_rule(*key, fitted[key], rc.scope[key], rc.violations[key])
    assert p is not None and p.kind == "range" and p.body["check_class"] == "group_range_check"


def _materials(n: int = 5000) -> pd.DataFrame:
    i = np.arange(n)
    mtart = np.where(i % 2 == 0, "ROH", "FERT")
    beskz = np.where(mtart == "ROH", "F", "E").astype(object)
    beskz[::97] = "X"                                  # ~1% break MTART → BESKZ
    matkl = np.array([f"MG-{v % 50:04d}" for v in i], dtype=object)
    matkl[::50] = "misc"
    w = np.where(mtart == "ROH", 1 + (i % 10), 100 + (i % 100)).astype(float)
    w[::211] = 99999.0
    return pd.DataFrame({"MARA.MATNR": [f"{v:018d}" for v in i], "MARA.MTART": mtart, "MARC.BESKZ": beskz,
                         "MARA.MATKL": matkl, "MARA.BRGEW": w.astype(str)})


def test_mine_frame_finds_every_kind_with_sample_keys():
    df = _materials()
    props = hr.mine_frame([df], get_dictionary("s4hana"), ["MARA.MATNR"])
    kinds = {(p.kind, p.determinant, p.field) for p in props}
    assert ("dependency", "MARA.MTART", "MARC.BESKZ") in kinds
    assert ("range", "MARA.MTART", "MARA.BRGEW") in kinds
    dep = next(p for p in props if p.field == "MARC.BESKZ" and p.determinant == "MARA.MTART")
    assert dep.body["allowed"] == {"FERT": ["E"], "ROH": ["F"]}
    assert dep.sample_keys and all(k.startswith("MATNR=") for k in dep.sample_keys)


def test_mine_frame_is_chunk_invariant(monkeypatch):
    monkeypatch.setattr(hr, "FIT_ROWS", 2000)
    df = _materials()
    a = hr.mine_frame([df], get_dictionary("s4hana"), ["MARA.MATNR"])
    b = hr.mine_frame((df.iloc[s:s + 700] for s in range(0, len(df), 700)), get_dictionary("s4hana"), ["MARA.MATNR"])
    assert a == b


def test_mine_frame_skips_sensitive_and_identifier_columns():
    df = _materials()
    df["LFA1.STCD1"] = np.where(np.arange(len(df)) % 2 == 0, "A", "B")   # tax number: sensitive
    props = hr.mine_frame([df], get_dictionary("s4hana"), ["MARA.MATNR"])
    assert all("STCD1" not in (p.determinant or "") + p.field for p in props)
    assert all(p.determinant != "MARA.MATNR" for p in props)


def _xor_frame(n: int = 4000) -> pd.DataFrame:
    """MTART and MBRSH together decide BESKZ (an XOR), neither alone does; every 50th row breaks it.
    SPART follows MTART alone at 99%."""
    i = np.arange(n)
    mtart = np.where(i % 2 == 0, "ROH", "FERT")
    mbrsh = np.where((i // 2) % 2 == 0, "M", "C")
    beskz = np.where((mtart == "ROH") == (mbrsh == "M"), "F", "E").astype(object)
    beskz[::50] = "X"
    spart = np.where(mtart == "ROH", "01", "02").astype(object)
    spart[1::100] = "99"
    return pd.DataFrame({"MARA.MATNR": [f"{v:018d}" for v in i], "MARA.MTART": mtart, "MARA.MBRSH": mbrsh,
                         "MARC.BESKZ": beskz, "MARA.SPART": spart})


def test_two_column_dependency_mined_with_support_confidence_lift():
    props = hr.mine_frame([_xor_frame()], get_dictionary("s4hana"), ["MARA.MATNR"])
    assert not any(p.field == "MARC.BESKZ" and "+" not in (p.determinant or "") for p in props
                   if p.kind in ("dependency", "value_set"))                     # no single column predicts it
    p = next(p for p in props if p.field == "MARC.BESKZ" and p.determinant == "MARA.MBRSH+MARA.MTART")
    assert p.kind == "dependency" and p.body["determinant"] == ["MARA.MBRSH", "MARA.MTART"]
    assert p.body["allowed"] == {"C|FERT": ["F"], "C|ROH": ["E"], "M|FERT": ["E"], "M|ROH": ["F"]}
    # 4000 rows, 80 broken: confidence 0.98. F and E each hold 1960 of 4000 rows, so by chance a
    # group's one allowed value covers 49%; 0.98 / 0.49 = lift 2.0.
    assert p.support_rows == 4000 and p.violations == 80 and abs(p.confidence - 0.98) < 1e-9
    assert p.body["lift"] == 2.0
    assert len(p.sample_keys) == 5                                              # evaluates through DependencyCheck


def test_no_two_column_rule_when_a_single_column_decides_the_target():
    props = hr.mine_frame([_xor_frame()], get_dictionary("s4hana"), ["MARA.MATNR"])
    spart = [p for p in props if p.field == "MARA.SPART" and p.kind in ("dependency", "value_set")]
    assert [p.determinant for p in spart] == ["MARA.MTART"]
    assert all(p.body["lift"] > 1 for p in props if p.kind != "format")


def test_required_and_unique_rules_thresholds():
    assert hr.required_rule("MARA.GROES", 970, 1000).violations == 30
    assert hr.required_rule("MARA.GROES", 1000, 1000) is None            # always filled: nothing to flag
    assert hr.required_rule("MARA.GROES", 900, 1000) is None             # 90% filled: not a house rule
    assert hr.required_rule("MARA.GROES", 99, 100) is None               # too few rows
    vals = Counter({f"OLD-{i}": 1 for i in range(1960)} | {"DUP-1": 20, "DUP-2": 20})
    p = hr.unique_rule("MARA.BISMT", vals)
    assert p is not None and p.kind == "unique" and p.violations == 40
    assert p.body == {"check_class": "uniqueness_check", "field": "MARA.BISMT", "grain": "MARA",
                      "dimension": "uniqueness", "message": p.body["message"]}
    assert abs(p.confidence - 1960 / 2000) < 1e-9
    assert hr.unique_rule("MARA.BISMT", Counter({f"OLD-{i}": 1 for i in range(2000)})) is None


def test_mine_frame_learns_required_and_unique_over_chunks():
    df = _materials()
    i = np.arange(len(df))
    groes = np.array([f"{v} MM" for v in i], dtype=object)
    groes[::40] = ""                                     # 97.5% filled
    bismt = np.array([f"OLD-{v}" for v in i], dtype=object)
    bismt[4000:4040] = "OLD-DUP"                         # 40 rows share one value: 99.2% unique
    df["MARA.GROES"], df["MARA.BISMT"] = groes, bismt
    d = get_dictionary("s4hana")
    whole = hr.mine_frame([df], d, ["MARA.MATNR"])
    parts = hr.mine_frame((df.iloc[s:s + 700] for s in range(0, len(df), 700)), d, ["MARA.MATNR"])
    assert whole == parts
    req = next(p for p in whole if p.kind == "required" and p.field == "MARA.GROES")
    assert req.violations == 125 and req.body["check_class"] == "null_check" and req.sample_keys
    uniq = next(p for p in whole if p.kind == "unique" and p.field == "MARA.BISMT")
    assert uniq.violations == 40 and uniq.sample_keys
    assert not any(p.kind in ("required", "unique") and p.field in ("MARA.MATNR", "MARC.BESKZ") for p in whole)
