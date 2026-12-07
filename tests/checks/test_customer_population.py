"""Customer master population (COMP140 lesson): a customer blocked for all trade, a sales area flagged for deletion
or closed by order, delivery and billing blocks is already handled, so its child rows (credit, partners, output,
tax, dunning, withholding) are not judged again; a partial block is a live decision and stays in. Duplicate and
dead rules are disabled so one problem is flagged once, on the record that owns it."""
from pathlib import Path

import pandas as pd
import yaml

from checks.frames import TableFrames
from checks.runner import run_rule
from sap.ddic import get_dictionary

ECC = get_dictionary("ecc")
ROOT = Path(__file__).resolve().parents[2]


def frame(table, **cols):
    return pd.DataFrame({f"{table}.{k}": v for k, v in cols.items()})


def run(rule, tables):
    _, res = run_rule(rule, TableFrames(tables, ECC, module="sd_customer_master"), {})
    assert res is not None and not res.error, res and res.error
    return res


def null_rule(field):
    return {"id": "TST1", "field": field, "check_class": "null_check", "severity": "medium",
            "dimension": "completeness", "message": "m"}


def kna1(**over):
    cols = dict(KUNNR=["c1", "c2", "c3"], LOEVM=[None] * 3, SPERR=[None] * 3, AUFSD=[None] * 3,
                LIFSD=[None] * 3, FAKSD=[None] * 3)
    cols.update(over)
    return frame("KNA1", **cols)


def sales_area(n=3):
    return dict(KUNNR=["c1", "c1", "c2"][:n], VKORG=["1000", "2000", "1000"][:n], VTWEG=["10"] * n, SPART=["00"] * n)


def test_customer_blocked_for_all_trade_skips_credit_segment_partial_block_stays():
    t = {"KNA1": kna1(SPERR=[None, "X", "X"], AUFSD=[None, "01", None], LIFSD=[None, "01", None],
                      FAKSD=[None, "01", None]),
         "KNKK": frame("KNKK", KUNNR=["c1", "c2", "c3"], KKBER=["1000"] * 3, CTLPC=[None] * 3)}
    res = run(null_rule("KNKK.CTLPC"), t)
    assert res.affected_count == 2  # c3 has a posting block only: still a live customer
    assert res.details["population_excluded"]["blocked"] == 1


def test_customer_blocked_reaches_every_customer_child_table():
    pop = yaml.safe_load((ROOT / "sap/dictionaries/populations.yaml").read_text())["tables"]
    for table in ("KNA1", "KNB1", "KNVV", "KNBK", "KNKK", "KNKA", "KNVD", "KNVP", "KNVI", "KNVA", "KNVK", "KNAS",
                  "KNB5", "KNB4", "KNBW", "KNMT"):
        assert any(g["id"] == "blocked" and g["field"] == "KNA1.SPERR" for g in pop[table]), table
    for table in ("KNVV", "KNVP", "KNVD"):
        assert any(g["id"] == "sales_area_blocked" for g in pop[table]), table


def test_deleted_sales_area_skips_its_partners_not_the_customers_other_sales_area():
    t = {"KNA1": kna1(),
         "KNVV": frame("KNVV", **sales_area(), LOEVM=["X", None, None]),
         "KNVP": frame("KNVP", **sales_area(), PARVW=["WE"] * 3, KUNN2=[None] * 3)}
    res = run(null_rule("KNVP.KUNN2"), t)
    assert res.affected_count == 2  # c1/2000 and c2/1000 are live sales areas
    assert res.details["population_excluded"]["deleted"] == 1


def test_sales_area_closed_by_all_three_blocks_skips_its_own_and_output_data():
    blocks = dict(AUFSD=["01", "01", None], LIFSD=["01", None, None], FAKSD=["01", None, None])
    t = {"KNA1": kna1(),
         "KNVV": frame("KNVV", **sales_area(), LOEVM=[None] * 3, **blocks, VSBED=[None] * 3),
         "KNVD": frame("KNVD", **sales_area(), DOCTP=["01"] * 3, SPRAS=[None] * 3)}
    own = run(null_rule("KNVV.VSBED"), t)
    assert own.affected_count == 2  # the order block alone on c1/2000 stays in
    assert own.details["population_excluded"]["sales_area_blocked"] == 1
    out = run(null_rule("KNVD.SPRAS"), t)
    assert out.affected_count == 2
    assert out.details["population_excluded"]["sales_area_blocked"] == 1


def test_sales_area_block_rule_itself_is_still_judged():
    # a rule on the block fields reads the gate's own field, so it is never gated away
    t = {"KNA1": kna1(),
         "KNVV": frame("KNVV", **sales_area(), LOEVM=[None] * 3, AUFSD=["01"] * 3, LIFSD=["01"] * 3,
                       FAKSD=["01"] * 3)}
    rule = {"id": "TST2", "field": "KNVV.AUFSD", "check_class": "null_check", "severity": "low",
            "dimension": "completeness", "message": "m"}
    res = run(rule, t)
    assert "sales_area_blocked" not in (res.details.get("population_excluded") or {})


def test_duplicate_and_dead_customer_rules_are_disabled_once():
    rules = {r["id"]: r for r in yaml.safe_load(
        (ROOT / "checks/rules/ecc/sd_customer_master.yaml").read_text())["rules"]}
    for dead in ("SDCM411", "SDCM854", "SDCM246"):
        assert rules[dead].get("enabled") is False, dead
    for kept in ("SDCM007", "SDCM730"):
        assert rules[kept].get("enabled", True) is not False, kept
