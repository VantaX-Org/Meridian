"""The shadow load predictor catalogue (docs/phase2/W4-programme-spec.md sections 5.2, 5.3, 13 Spine): ids unique and
append-only, every source is one that exists, every table and field cited is in the dictionary."""
import re

import yaml

from tests._w4_dictionary import MIGRATION, ROOT, fields

# The ids committed with the spine. Append to this list when a predictor is added; never remove or rename one.
COMMITTED_IDS = [
    "SL-CT", "SL-DOM", "SL-VMAP", "SL-FS-REQ", "SL-FS-SUP", "SL-FS-GRP", "SL-NR-EXT", "SL-NR-NONE", "SL-NR-FULL",
    "SL-NR-INT", "SL-KEY-MISS", "SL-KEY-DUP", "SL-KEY-EXISTS", "SL-LEN", "SL-TYPE", "SL-PREC", "SL-PERIOD", "SL-REF",
    "SL-LRN",
]


def _catalogue() -> dict:
    return yaml.safe_load((MIGRATION / "load_predictors.yaml").read_text())


def test_ids_are_unique_and_append_only():
    ids = [p["id"] for p in _catalogue()["predictors"]]
    assert len(ids) == len(set(ids)), "duplicate predictor id"
    assert all(re.fullmatch(r"SL-[A-Z0-9-]+", i) for i in ids)
    assert set(COMMITTED_IDS) <= set(ids), f"predictor ids removed or renamed: {set(COMMITTED_IDS) - set(ids)}"
    assert ids[:len(COMMITTED_IDS)] == COMMITTED_IDS, "predictor ids must keep their order; append new ones"


def test_every_entry_has_every_key():
    keys = {"id", "family", "severity", "from_gap", "from_rule", "function", "reads", "scope", "words"}
    families = {"field_status", "check_table", "value_table", "number_range", "key", "format", "period", "reference",
                "s4_rule", "learned"}
    for p in _catalogue()["predictors"]:
        assert set(p) == keys, p["id"]
        assert p["family"] in families and p["scope"] in ("record", "group"), p["id"]
        assert p["severity"] in ("critical", "high", "medium", "low"), p["id"]
        assert p["words"] and "message" not in p, p["id"]  # a message class and number is learned, never shipped


def test_every_from_gap_is_a_gap_type_the_migration_services_emit():
    src = "\n".join(p.read_text() for p in (ROOT / "api/services/migration").glob("*.py")
                    if p.name not in ("shadow_predictors.py", "shadow_store.py", "shadow_load.py"))
    for p in _catalogue()["predictors"]:
        for gap in p["from_gap"]:
            assert f'"{gap}"' in src or f"'{gap}'" in src, f"{p['id']}: no gap type {gap}"


def test_every_from_rule_is_an_s4l_id_and_the_reference_catalogue_exists():
    s4l = {r["id"] for r in yaml.safe_load((MIGRATION / "s4_load_rules.yaml").read_text())["rules"]}
    for p in _catalogue()["predictors"]:
        if p["from_rule"]:
            assert p["from_rule"] in s4l, p["id"]
    for ref in _catalogue()["reference_catalogues"]:
        assert (MIGRATION / ref["file"]).exists()
        assert ref["id_prefix"] == "SL-" and ref["family"] == "s4_rule"
    assert len(s4l) == len(yaml.safe_load((MIGRATION / "s4_load_rules.yaml").read_text())["rules"])  # ids unique


def test_every_function_exists_in_shadow_predictors():
    from api.services.migration import shadow_predictors

    for p in _catalogue()["predictors"]:
        if p["function"]:
            assert callable(getattr(shadow_predictors, p["function"], None)), (p["id"], p["function"])
        assert p["from_gap"] or p["function"] or p["from_rule"], f"{p['id']} has no source"


def test_every_table_in_reads_is_in_the_dictionary():
    for p in _catalogue()["predictors"]:
        for t in p["reads"]:
            assert fields(t) is not None, f"{p['id']} reads {t}, not in sap/dictionaries/ecc6/tables"


def test_number_range_objects_cite_only_dictionary_fields():
    objs = _catalogue()["number_range_objects"]
    assert set(objs) == {"supplier", "customer", "business_partner", "material", "accounting_document"}
    for name, o in objs.items():
        gt, gf = o["group_field"].split(".")
        assert gf in (fields(gt) or ()), (name, o["group_field"])
        assert o["group_key"] in (fields(o["group_table"]) or ()), name
        assert o["range_field"] in fields(o["group_table"]), name
        assert o.get("range_field_external", o["range_field"]) in fields(o["group_table"]), name
        assert {"OBJECT", "NRRANGENR", "FROMNUMBER", "TONUMBER", "NRLEVEL", "EXTERNIND"} <= fields("NRIV")
    assert objs["accounting_document"]["nr_object"] == "RF_BELEG"


def test_the_four_key_range_objects_agree_with_the_wave_2_constant():
    """One overridable constant per name: api/services/golden_keys.RANGE_OBJECTS already holds four of the five."""
    from api.services.golden_keys import RANGE_OBJECTS

    objs = _catalogue()["number_range_objects"]
    got = {"vendor": objs["supplier"], "customer": objs["customer"], "business_partner": objs["business_partner"],
           "material": objs["material"]}
    assert {k: v["nr_object"] for k, v in got.items()} == RANGE_OBJECTS
