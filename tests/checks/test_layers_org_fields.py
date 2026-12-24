"""Layers by valuation area, sales organisation and purchasing organisation (W6 spec section 6)."""
from __future__ import annotations

import pandas as pd

from checks import layers
from checks.frames import TableFrames
from checks.runner import run_rule
from sap.ddic import get_dictionary

D = get_dictionary("s4hana")
CFG = {
    "T001": [{"BUKRS": "1000", "LAND1": "ZA"}, {"BUKRS": "2000", "LAND1": "DE"}],
    "TVKO": [{"VKORG": "S1", "BUKRS": "1000"}, {"VKORG": "S2", "BUKRS": "2000"}],
    "T001K": [{"BWKEY": "P1", "BUKRS": "1000"}, {"BWKEY": "P2", "BUKRS": "2000"}],
    "T024E": [{"EKORG": "E1", "BUKRS": "1000"}, {"EKORG": "E2", "BUKRS": "2000"}, {"EKORG": "EX", "BUKRS": ""}],
}


def cols(table: str, key: str, orgs: list[str], blanks: list[bool], fld: str) -> TableFrames:
    df = pd.DataFrame({f"{table}.{key}": orgs, f"{table}.{fld}": ["" if b else "x" for b in blanks]})
    return TableFrames({table: df}, D, module="material_master")


def entry(field: str, layer: str, kind: str, values: list[str], assigned: list[str] | None, action="severity"):
    return {"layer": layer, "kind": kind, "field": field, "values": values, "action": action, "severity": "high" if action == "severity" else None,
            "body": None, **({"assigned": assigned} if assigned is not None else {})}


def rule(field: str) -> dict:
    return {"id": "R1", "field": field, "check_class": "null_check", "severity": "medium", "dimension": "completeness", "message": "m"}


def test_org_field_precedence_and_new_fields():
    assert layers.org_field(["MATNR", "VKORG", "VTWEG"], "MVKE") == "MVKE.VKORG"
    assert layers.org_field(["EKORG", "LIFNR"], "LFM1") == "LFM1.EKORG"
    assert layers.org_field(list(D.table("EINE").fields), "EINE") == "EINE.WERKS"  # EINE carries WERKS, which comes first
    assert layers.org_field(["BWKEY", "MATNR"], "MBEW") == "MBEW.BWKEY"
    assert layers.org_field(["BUKRS", "VKORG"], "X") == "X.BUKRS"
    assert layers.org_field(["WERKS", "EKORG"], "X") == "X.WERKS"
    assert layers.org_field(["MATNR"], "X") is None


def test_rules_resolve_to_the_new_fields():
    for tbl, f in (("MVKE", "MVKE.VKORG"), ("LFM1", "LFM1.EKORG"), ("MBEW", "MBEW.BWKEY")):
        t = D.table(tbl)
        assert layers.org_field(list(t.fields), tbl) == f


def test_resolution_through_the_company_code_and_unassigned():
    assert layers.resolve_values("LFM1.EKORG", "country", "ZA", [], CFG) == ["E1"]  # EX has no company code: nowhere
    assert layers.resolve_values("MVKE.VKORG", "region", "EMEA", ["ZA", "DE"], CFG) == ["S1", "S2"]
    assert layers.resolve_values("MBEW.BWKEY", "country", "DE", [], CFG) == ["P2"]
    assert layers._land_of("EKORG", CFG) == {"E1": "ZA", "E2": "DE"}


def test_missing_table_leaves_the_layer_unresolved_and_named():
    cfg = {k: v for k, v in CFG.items() if k != "TVKO"}
    assert layers.resolve_values("MVKE.VKORG", "country", "ZA", [], cfg) is None
    assert layers.missing_tables("MVKE.VKORG", cfg) == ["TVKO"]
    assert layers.missing_tables("T001.BUKRS", cfg) == []


def test_unassigned_purchasing_org_stays_in_global_and_is_counted():
    fr = cols("LFM1", "EKORG", ["E1", "E1", "E2", "EX", "", "E9"], [True, False, True, True, True, False], "WAERS")
    e = entry("LFM1.EKORG", "ZA", "country", ["E1"], ["E1", "E2"])
    _, res = run_rule({**rule("LFM1.WAERS"), "_layers": [e]}, fr, {})
    _, plain = run_rule(rule("LFM1.WAERS"), fr, {})
    by = {x["layer"]: x for x in res.details["layers"]}
    assert (by["global"]["total"], by["ZA"]["total"]) == (4, 2)  # E2, EX, blank, E9 stay global
    assert res.details["layer_unassigned"] == 3  # EX (empty company code), blank, E9 (not in the table)
    assert (res.total_count, res.affected_count) == (plain.total_count, plain.affected_count)  # the sum of its variants
    assert all(x["layer"] != "unassigned" for x in res.details["layers"])


def test_old_fields_unchanged_no_probe():
    fr = cols("LFM1", "EKORG", ["E1", "E2"], [True, False], "WAERS")
    _, res = run_rule({**rule("LFM1.WAERS"), "_layers": [entry("LFM1.EKORG", "ZA", "country", ["E1"], None)]}, fr, {})
    assert "layer_unassigned" not in res.details


def test_sales_org_layer_on_mvke():
    fr = cols("MVKE", "VKORG", ["S1", "S2", "S2"], [True, True, False], "VTWEG")
    e = entry("MVKE.VKORG", "DE", "country", ["S2"], ["S1", "S2"])
    _, res = run_rule({**rule("MVKE.VTWEG"), "_layers": [e]}, fr, {})
    by = {x["layer"]: (x["total"], x["affected"]) for x in res.details["layers"]}
    assert by == {"global": (1, 1), "DE": (2, 1)} and res.details.get("layer_unassigned", 0) == 0
