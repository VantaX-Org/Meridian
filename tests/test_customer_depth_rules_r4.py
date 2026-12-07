"""Customer master depth rules round 4 (SDCM1264-SDCM1294): value deltas across a customer's
company code (KNB1) and sales area (KNVV) extensions, dunning procedure and interest indicator
against config, and near-duplicate customers and contact persons.

Each fixture holds clean rows and one bad row; the rule must flag only the bad one.
"""

import re

import pandas as pd
import pytest
import yaml

from checks.frames import TableFrames
from checks.runner import run_rule
from sap.ddic import get_dictionary

PACK = yaml.safe_load(open("checks/rules/ecc/sd_customer_master.yaml"))["rules"]
RULES = {r["id"]: r for r in PACK}
FIRST, LAST = 1264, 1294
NEW = [
    r
    for r in PACK
    if re.fullmatch(r"SDCM\d+", r["id"]) and FIRST <= int(r["id"][4:]) <= LAST
]
S4 = get_dictionary("s4hana")
MANDATORY = [
    "id",
    "field",
    "check_class",
    "severity",
    "dimension",
    "message",
    "why_it_matters",
    "rule_authority",
    "sap_impact",
    "fix_map",
    "record_fix_template",
]


def fire(rid, tables, refs=None):
    frames = TableFrames(tables, S4, module="sd_customer_master")
    _, res = run_rule(dict(RULES[rid]), frames, refs or {})
    if res is None:  # no record in scope after applies_when
        return 0
    assert not res.error, (rid, res.error)
    return res.affected_count


def knb1(field, values, **extra):
    n = len(values)
    cols = {
        "KUNNR": ["C1"] * n,
        "BUKRS": [str(1000 + i) for i in range(n)],
        "LOEVM": [""] * n,
        field: values,
        **extra,
    }
    return {"KNB1": pd.DataFrame({f"KNB1.{k}": v for k, v in cols.items()})}


def knvv(field, values, **extra):
    n = len(values)
    cols = {
        "KUNNR": ["C1"] * n,
        "VKORG": ["1000"] * n,
        "VTWEG": [f"{10 * (i + 1)}" for i in range(n)],
        "SPART": ["00"] * n,
        "LOEVM": [""] * n,
        field: values,
        **extra,
    }
    return {"KNVV": pd.DataFrame({f"KNVV.{k}": v for k, v in cols.items()})}


def kna1(names, **extra):
    n = len(names)
    cols = {
        "KUNNR": [f"C{i}" for i in range(n)],
        "NAME1": names,
        "LOEVM": [""] * n,
        **extra,
    }
    return {"KNA1": pd.DataFrame({f"KNA1.{k}": v for k, v in cols.items()})}


def by_id(field_name):
    return next(
        r["id"]
        for r in NEW
        if r["field"] == field_name and r["check_class"] == "dependency_check"
    )


# value per field: (majority value, outlier value)
KNB1_VALS = {
    "AKONT": ("140000", "140100"),
    "ZTERM": ("0001", "Z030"),
    "ZWELS": ("CT", "D"),
    "FDGRV": ("E1", "E2"),
    "ZUAWA": ("001", "009"),
    "VZSKZ": ("01", "02"),
    "TOGRU": ("T001", "T002"),
    "KNRZE": ("C9", "C8"),
    "XZVER": ("X", ""),
    "XAUSZ": ("1", "2"),
}
KNVV_VALS = {
    "WAERS": ("EUR", "USD"),
    "ZTERM": ("0001", "Z030"),
    "INCO1": ("FCA", "EXW"),
    "KALKS": ("1", "2"),
    "KTGRD": ("01", "02"),
    "VSBED": ("01", "02"),
    "BZIRK": ("D1", "D2"),
    "KKBER": ("1000", "2000"),
    "PERFK": ("01", "02"),
    "KDGRP": ("01", "02"),
    "VERSG": ("1", "2"),
    "LPRIO": ("02", "03"),
    "KZAZU": ("X", ""),
    "AUTLF": ("", "X"),
}

CASES = {}
for f, (good, bad) in KNB1_VALS.items():
    CASES[by_id(f"KNB1.{f}")] = (knb1(f, [good, good, bad]), None)
for f, (good, bad) in KNVV_VALS.items():
    CASES[by_id(f"KNVV.{f}")] = (knvv(f, [good, good, bad]), None)
CASES[by_id("KNVV.INCO2")] = (
    knvv("INCO2", ["HAMBURG", "HAMBURG", "BREMEN"], INCO1=["FCA"] * 3),
    None,
)
CASES["SDCM1289"] = (
    {
        "KNB5": pd.DataFrame(
            {
                "KNB5.KUNNR": ["C1", "C2"],
                "KNB5.BUKRS": ["1000", "1000"],
                "KNB5.MABER": ["", ""],
                "KNB5.MAHNA": ["0001", "ZZ99"],
            }
        )
    },
    {"T047A.MAHNA": {"0001"}},
)
CASES["SDCM1290"] = (
    knb1("VZSKZ", ["01", "Z9"], KUNNR=["C1", "C2"]),
    {"T056.VZSKZ": {"01"}},
)
CASES["SDCM1291"] = (
    kna1(
        ["ACME ENGINEERING WORKS", "ACME ENGINERING WORKS", "ZULU TRADING"],
        LAND1=["DE"] * 3,
        PSTLZ=["10115"] * 3,
    ),
    None,
)
CASES["SDCM1292"] = (
    kna1(
        ["ACME ENGINEERING WORKS", "ACME ENGINERING WORKS", "ZULU TRADING"],
        STCD1=["DE123", "DE123", "DE999"],
    ),
    None,
)
CASES["SDCM1293"] = (
    kna1(
        ["ACME ENGINEERING WORKS", "ACME ENGINERING WORKS", "ZULU TRADING"],
        TELF1=["0301234", "0301234", "0309999"],
    ),
    None,
)
CASES["SDCM1294"] = (
    {
        "KNVK": pd.DataFrame(
            {
                "KNVK.KUNNR": ["C1"] * 3,
                "KNVK.PARNR": ["1", "2", "3"],
                "KNVK.NAMEV": ["JOHANNES", "JOHANNES", "MARIA"],
                "KNVK.NAME1": ["SCHNEIDERMANN", "SCHNEIDERMAN", "SCHNEIDERMANN"],
                "KNVK.LOEVM": ["", "", ""],
            }
        )
    },
    None,
)
# similarity rules flag both members of a pair
EXPECTED = {"SDCM1291": 2, "SDCM1292": 2, "SDCM1293": 2, "SDCM1294": 2}


def test_ids_contiguous_and_fully_enriched():
    assert [int(r["id"][4:]) for r in NEW] == list(range(FIRST, LAST + 1))
    for r in NEW:
        for k in MANDATORY:
            assert r.get(k), (r["id"], k)
        assert "__other__" in r["fix_map"], r["id"]
        dets = r.get("determinant") or []
        cols = [
            r["field"],
            *([dets] if isinstance(dets, str) else dets),
            *r.get("block_by", []),
            *r.get("applies_when", {}),
        ]
        cols += re.findall(r"\{([A-Z0-9]+\.[A-Z0-9_]+)\}", r["record_fix_template"])
        for c in cols:
            assert S4.field(*c.split(".")) is not None, (r["id"], c)


def test_every_new_rule_has_a_fixture():
    assert {r["id"] for r in NEW} == set(CASES)


@pytest.mark.parametrize("rid", sorted(CASES))
def test_flags_only_the_bad_row(rid):
    tables, refs = CASES[rid]
    assert fire(rid, tables, refs) == EXPECTED.get(rid, 1)


@pytest.mark.parametrize(
    "rid", sorted(r["id"] for r in NEW if r["check_class"] == "dependency_check")
)
def test_delta_rules_pass_aligned_extensions(rid):
    tables, _ = CASES[rid]
    t, df = next(iter(tables.items()))
    col = RULES[rid]["field"]
    aligned = df.assign(**{col: df[col].iloc[0]})
    assert fire(rid, {t: aligned}) == 0


@pytest.mark.parametrize(
    "rid", sorted(r["id"] for r in NEW if r["check_class"] == "dependency_check")
)
def test_delta_rules_skip_records_flagged_for_deletion(rid):
    tables, _ = CASES[rid]
    t, df = next(iter(tables.items()))
    deleted = df.assign(**{f"{t}.LOEVM": "X"})
    assert fire(rid, {t: deleted}) == 0


def test_knb1_delta_compares_one_customer_only():
    # two customers, each internally consistent, with different reconciliation accounts: no delta
    tables = knb1(
        "AKONT",
        ["140000", "140000", "140100", "140100"],
        KUNNR=["C1", "C1", "C2", "C2"],
    )
    assert fire(by_id("KNB1.AKONT"), tables) == 0


def test_knvv_delta_stays_inside_one_sales_org():
    # the same customer may hold another currency in another sales organisation
    tables = knvv("WAERS", ["EUR", "EUR", "USD"], VKORG=["1000", "1000", "3000"])
    assert fire(by_id("KNVV.WAERS"), tables) == 0


def test_code_delta_ignores_blank_extension():
    # a blank code is a completeness gap covered elsewhere, not a value delta
    assert fire(by_id("KNVV.KTGRD"), knvv("KTGRD", ["01", "01", ""])) == 0


def test_inco2_compared_only_within_same_incoterm():
    tables = knvv(
        "INCO2", ["HAMBURG", "HAMBURG", "BREMEN"], INCO1=["FCA", "FCA", "CIF"]
    )
    assert fire(by_id("KNVV.INCO2"), tables) == 0


@pytest.mark.parametrize(
    "rid,ref",
    [
        ("SDCM1289", {"T047A.MAHNA": {"0001", "ZZ99"}}),
        ("SDCM1290", {"T056.VZSKZ": {"01", "Z9"}}),
    ],
)
def test_referentials_pass_defined_values(rid, ref):
    tables, _ = CASES[rid]
    assert fire(rid, tables, ref) == 0


@pytest.mark.parametrize(
    "rid,block",
    [
        ("SDCM1291", {"PSTLZ": ["10115", "80331", "50667"], "LAND1": ["DE"] * 3}),
        ("SDCM1292", {"STCD1": ["DE1", "DE2", "DE3"]}),
        ("SDCM1293", {"TELF1": ["1", "2", "3"]}),
    ],
)
def test_similar_names_in_different_blocks_not_flagged(rid, block):
    assert (
        fire(
            rid,
            kna1(
                ["ACME ENGINEERING WORKS", "ACME ENGINERING WORKS", "ZULU TRADING"],
                **block,
            ),
        )
        == 0
    )


def test_contact_duplicate_needs_same_customer():
    knvk = CASES["SDCM1294"][0]["KNVK"].assign(**{"KNVK.KUNNR": ["C1", "C2", "C1"]})
    assert fire("SDCM1294", {"KNVK": knvk}) == 0
