import numpy as np
import pandas as pd

from checks.frames import TableFrames
from checks.outliers import find
from sap.ddic import get_dictionary

D = get_dictionary("ecc6")


def test_weight_outliers_within_peer_groups():
    n = 30
    rng = np.random.default_rng(7)
    weights = [f"{w:.3f}" for w in rng.uniform(1.8, 2.2, n)]
    weights[4] = "2000.000"          # grams entered as kilograms
    weights[9] = "0.002"             # decimal shifted
    mara = pd.DataFrame({"MARA.MATNR": [f"M{i:03d}" for i in range(n + 3)],
                         "MARA.NTGEW": weights + ["5000", "1", "2"],       # 3 materials in a small, other group
                         "MARA.MATKL": ["PUMPS"] * n + ["VALVES"] * 3, "MARA.GEWEI": ["KG"] * (n + 3)})
    res = find("material_master", TableFrames({"MARA": mara}, D, module="material_master"))["OUT-MARA-NTGEW"]
    assert res["outliers"] == 2 and {r["record_key"] for r in res["top"]} == {"MATNR=M004", "MATNR=M009"}
    assert res["checked"] == n  # the 3-member group is too small to judge
    assert abs(np.log10(res["top"][0]["factor"])) > 2  # furthest off first: three orders of magnitude


def test_identical_peers_with_one_deviation():
    mara = pd.DataFrame({"MARA.MATNR": [f"M{i}" for i in range(12)], "MARA.NTGEW": ["1.000"] * 11 + ["1000.000"],
                         "MARA.MATKL": ["G"] * 12, "MARA.GEWEI": ["KG"] * 12})
    res = find("material_master", TableFrames({"MARA": mara}, D, module="material_master"))["OUT-MARA-NTGEW"]
    assert [r["record_key"] for r in res["top"]] == ["MATNR=M11"]


def test_uniform_group_with_a_small_deviation_is_not_an_outlier():
    mara = pd.DataFrame({"MARA.MATNR": [f"M{i}" for i in range(12)], "MARA.NTGEW": ["1.000"] * 11 + ["1.010"],
                         "MARA.MATKL": ["G"] * 12, "MARA.GEWEI": ["KG"] * 12})
    assert find("material_master", TableFrames({"MARA": mara}, D, module="material_master"))["OUT-MARA-NTGEW"]["outliers"] == 0


def test_generated_specs_cover_marc_mbew_ekpo_numeric_fields():
    from checks.outliers import generated_specs
    cols = {t: [f"{t}.{f.name}" for f in D.table(t).fields.values()] for t in ("MARC", "MBEW", "EKPO")}
    frames = TableFrames({t: pd.DataFrame(columns=c) for t, c in cols.items()}, D, module="material_master")
    ids = {s["id"]: s for s in generated_specs("material_master", frames)}
    for t, f in (("MARC", "EISBE"), ("MARC", "MINBE"), ("MBEW", "LBKUM"), ("MBEW", "SALK3"),
                 ("EKPO", "MENGE"), ("EKPO", "BRTWR")):
        assert D.field(t, f) is not None and f"OUT-{t}-{f}" in ids
    assert ids["OUT-EKPO-MENGE"]["per"] == ["EKPO.MATKL", "EKPO.MEINS"]
    assert ids["OUT-EKPO-BRTWR"]["per"] == ["EKPO.MATKL", "EKKO.WAERS"]  # currency from the PO header
    assert ids["OUT-MBEW-SALK3"]["per"] == ["MARA.MATKL", "MBEW.BWKEY"]  # valuation area fixes the currency
    assert "OUT-MBEW-STPRS" not in ids  # the hand-written spec wins


def test_decimal_shift_in_generated_field_is_flagged():
    n = 30
    rng = np.random.default_rng(3)
    length = [f"{v:.3f}" for v in rng.uniform(10, 12, n)]
    length[5] = "11000.000"  # 1000x decimal shift
    mara = pd.DataFrame({"MARA.MATNR": [f"M{i:03d}" for i in range(n)], "MARA.LAENG": length,
                         "MARA.MATKL": ["PUMPS"] * n, "MARA.MEABM": ["CM"] * n})
    res = find("material_master", TableFrames({"MARA": mara}, D, module="material_master"))["OUT-MARA-LAENG"]
    assert [r["record_key"] for r in res["top"]] == ["MATNR=M005"]
    assert res["top"][0]["group"] == {"MARA.MATKL": "PUMPS", "MARA.MEABM": "CM"}


def test_multivariate_outlier_caught_with_drivers():
    n = 2000
    rng = np.random.default_rng(11)
    gross = 10 ** rng.normal(1, 0.5, n)  # weights are log-normal
    net = gross * rng.uniform(0.85, 0.95, n)
    gross[42], net[42] = 5.0, 80.0  # each value ordinary on its own, net far above gross together
    mara = pd.DataFrame({"MARA.MATNR": [f"M{i:04d}" for i in range(n)], "MARA.BRGEW": [f"{v:.3f}" for v in gross],
                         "MARA.NTGEW": [f"{v:.3f}" for v in net], "MARA.MATKL": ["G"] * n, "MARA.GEWEI": ["KG"] * n})
    res = find("material_master", TableFrames({"MARA": mara}, D, module="material_master"))
    assert not any(r["record_key"] == "MATNR=M0042" for k in ("OUT-MARA-NTGEW", "OUT-MARA-BRGEW") for r in res[k]["top"])
    mv = res["OUT-MV-MARA"]
    assert mv["outliers"] == 1 and mv["top"][0]["record_key"] == "MATNR=M0042"
    assert set(mv["top"][0]["drivers"]) == {"MARA.BRGEW", "MARA.NTGEW"}


def test_multivariate_runs_when_the_unit_column_was_not_extracted():
    # CI full-stack E2E 2026-12-03: KeyError 'MARA.GEWEI' when the extract has weights but no weight unit
    n = 2000
    rng = np.random.default_rng(11)
    gross = 10 ** rng.normal(1, 0.5, n)
    mara = pd.DataFrame({"MARA.MATNR": [f"M{i:04d}" for i in range(n)], "MARA.BRGEW": [f"{v:.3f}" for v in gross],
                         "MARA.NTGEW": [f"{v * 0.9:.3f}" for v in gross], "MARA.MATKL": ["G"] * n})
    find("material_master", TableFrames({"MARA": mara}, D, module="material_master"))
