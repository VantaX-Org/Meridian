"""Record-level anomaly detection on synthetic data with planted outliers: recall, precision, explanation."""
import numpy as np
import pandas as pd

from api.services import record_anomaly as ra


def _table(n=5000, seed=1):
    r = np.random.RandomState(seed)
    mtype = r.choice(["ROH", "FERT", "HALB"], n, p=[.5, .3, .2])
    price = r.lognormal(3, 0.3, n)
    weight = price * 0.1 + r.normal(0, 0.2, n)
    df = pd.DataFrame({"MATNR": [f"{i:08d}" for i in range(n)], "MTART": mtype,
                       "WERKS": r.choice(["1000", "2000"], n), "PRICE": price, "WEIGHT": weight,
                       "NOTE": [None if r.rand() < .2 else "x" for _ in range(n)]})
    # plant: extreme price (univariate), and rare category combination with extreme weight
    bad = r.choice(n, 40, replace=False)
    df.loc[bad[:20], "PRICE"] = price.max() * 20
    df.loc[bad[20:], ["MTART", "WEIGHT"]] = ["ZZZZ", 500.0]
    return df, set(df.loc[bad, "MATNR"])


def test_planted_outliers_found_and_explained():
    df, bad = _table()
    out = ra.detect(df, ["MATNR"], contamination=0.01)
    assert out["available"] and out["flagged_count"] == 50
    keys = {f["record_key"].split("=")[1] for f in out["flagged"]}
    recall, precision = len(keys & bad) / 40, len(keys & bad) / 50
    print(f"anomaly recall={recall:.2f} precision={precision:.2f}")
    assert recall >= 0.9 and precision >= 0.7
    top = out["flagged"][0]
    assert top["fields"][0]["field"] in {"PRICE", "WEIGHT", "MTART"}
    assert abs(sum(f["share"] for f in top["fields"]) - 1) < 0.01
    assert "MATNR" not in {f["field"] for fl in out["flagged"] for f in fl["fields"]}  # keys are not features


def test_deterministic_and_value_free():
    df, _ = _table(1000)
    a, b = ra.detect(df, ["MATNR"]), ra.detect(df, ["MATNR"])
    assert a == b
    # fields carry z/share only, never raw values
    assert all(set(f) == {"field", "kind", "direction", "share", "z"} for fl in a["flagged"] for f in fl["fields"])


def test_small_or_empty_and_per_object_isolation():
    assert ra.detect(pd.DataFrame({"a": [1, 2]}))["reason"] == "too_few_rows"
    df, _ = _table(200)
    res = ra.detect_objects({"mara": df, "tiny": df.head(3)}, {"mara": ["MATNR"]})
    assert res["mara"]["available"] and res["tiny"]["reason"] == "too_few_rows"


def test_parquet_roundtrip(tmp_path):
    df, _ = _table(500)
    p = tmp_path / "t.parquet"
    df.to_parquet(p)
    assert ra.detect_parquet(str(p), ["MATNR"])["available"]
