"""The cleaning run with a normalisation context (synthetic data)."""
import pandas as pd

from api.services.cleaning_engine import CleaningEngine
from api.services.country_normalisers import unit_table
from api.services.normalisation import NormContext
from api.services.standardisers import BUILT_IN_TERMS, Terms
from tests.test_unit_normaliser import T006, T006A

TERMS = Terms({"s/steel": "stainless steel"}, {"stainless steel": "SS"}, frozenset({"bolt", "nut"}), frozenset())
BODY = {"parts": [{"part": "noun", "source": "token", "required": True}, {"part": "modifier", "source": "token"},
                  {"part": "attribute", "source": "token"}], "case": "upper", "abbreviate": True, "max_len": 40}
TPL = {"id": "tpl1", "name": "t", "material_type": "", "material_group": None, "language": "E", "version": 3, "body": BODY}


def ctx(units=True, templates=(TPL,), terms=TERMS):
    return NormContext(unit_table({"T006": T006, "T006A": T006A}) if units else None, list(templates),
                       {"E": terms}, "E", {})


def run(df, norm, object_type="material"):
    return CleaningEngine().detect_candidates(df, object_type, "v", "t", norm)


def df_of(**cols):
    return pd.DataFrame(cols)


def test_unit_proposal_uses_system_code():
    df = df_of(matnr=["1", "2"], meins=["PC", "ST"])
    c = [x for x in run(df, ctx()) if x["category"] == "standardisation"]
    assert len(c) == 1 and c[0]["check_id"] == "NORM_UOM"
    assert c[0]["record_data_before"] == {"meins": "PC"} and c[0]["record_data_after"] == {"meins": "ST"}
    assert c[0]["confidence"] == 90 and c[0]["record_key"] == "1"


def test_description_proposal_names_template_and_version():
    df = df_of(matnr=["1", "2", "3"], maktx=["m10 bolt", "bolt s/steel m10", "BOLT M10"])
    got = {x["record_key"]: x for x in run(df, ctx()) if x["category"] == "standardisation"}
    assert set(got) == {"1", "2"}
    assert got["1"]["check_id"] == "NORM_DESC:tpl1:3" and got["1"]["confidence"] == 75     # reordered
    assert got["1"]["record_data_after"] == {"maktx": "BOLT M10"}
    assert got["2"]["confidence"] == 90 and got["2"]["record_data_after"] == {"maktx": "BOLT STAINLESS STEEL M10"}
    short = run(df_of(matnr=["9"], maktx=["bolt stainless steel galvanised m10 m12 m14 m16"]), ctx())
    assert [x["confidence"] for x in short if x["category"] == "standardisation"] == [60]


def test_no_double_proposal_with_legacy_standardiser():
    df = df_of(matnr=["1"], maktx=["m10 stainless steel bolt"], meins=["PC"])
    cands = run(df, ctx())
    assert sorted(next(iter(x["record_data_before"])) for x in cands if x["category"] == "standardisation") == ["maktx", "meins"]
    legacy = run(df_of(matnr=["1"], maktx=["m10 stainless steel bolt"], meins=["each"]), None)
    assert sorted(next(iter(x["record_data_before"])) for x in legacy if x["category"] == "standardisation") == ["maktx", "meins"]
    assert all(x["rule_id"] is None for x in legacy)


def test_default_seeds_give_the_legacy_output():
    """A tenant with seeded words, no template and no unit table: values identical to the engine without a context."""
    df = df_of(matnr=["1", "2", "3", "4"], maktx=["stainless  steel bolt", "Galvanised pipe", "plain", "5 kilogram"],
               meins=["each", "kg", "KG", "weird"])
    key = lambda cs: sorted((x["record_key"], str(x["record_data_before"]), str(x["record_data_after"]))  # noqa: E731
                            for x in cs if x["category"] == "standardisation")
    seeded = ctx(units=False, templates=(), terms=BUILT_IN_TERMS)
    assert key(run(df, seeded)) == key(run(df, None)) and key(run(df, None))
    # a retired built-in word stops applying
    no_ss = Terms({}, {"galvanised": "GALV"}, frozenset(), frozenset())
    after = {x["record_key"]: x["record_data_after"] for x in run(df, ctx(units=False, templates=(), terms=no_ss))
             if "maktx" in x["record_data_after"]}
    assert after["1"] == {"maktx": "STAINLESS STEEL BOLT"}


def test_maktg_is_never_proposed():
    df = df_of(matnr=["1"], maktx=["m10 bolt"], maktg=["M10 BOLT"])
    assert all("maktg" not in x["record_data_before"] for x in run(df, ctx()))


def test_too_long_and_ambiguous_are_flags_without_value():
    df = df_of(matnr=["1", "2"], maktx=["bolt m10", "bolt m10"], meins=["crate", "ST"])
    flags = [x for x in run(df, ctx(templates=({**TPL, "body": {**BODY, "max_len": 3}},))) if x["category"] == "validation"]
    by = {x["check_id"]: x for x in flags}
    assert by["NORM_DESC:tpl1:3"]["record_data_after"] == {} and by["NORM_UOM:ambiguous"]["record_data_after"] == {}


def test_wrong_dimension_and_conversion_mismatch_are_flagged():
    df = df_of(matnr=["1", "2", "3"], meins=["ST", "KG", "KG"], gewei=["L", "KG", "KG"], meinh=["ST", "G", "G"],
               umrez=["1", "1", "7"], umren=["1", "1000", "1"])
    flags = {(x["record_key"], x["check_id"]) for x in run(df, ctx()) if x["category"] == "validation"}
    assert ("1", "NORM_UOM:wrong_dimension") in flags            # a volume unit as the weight unit
    assert ("3", "NORM_UOM:conversion_mismatch") in flags         # 1 g = 7 kg contradicts the SI factors
    assert not any(k == "2" for k, _ in flags)


def test_only_rows_in_a_template_language_are_handled():
    df = df_of(matnr=["1", "2"], maktx=["m10 bolt", "m10 bolt"], spras=["E", "D"], mtart=["", ""])
    got = [x["record_key"] for x in run(df, ctx(), "material") if x.get("check_id") == "NORM_DESC:tpl1:3"]
    assert got == ["1"]


def test_stats_summary():
    c = ctx()
    df = df_of(matnr=["1", "2", "3", "4"], maktx=["BOLT M10", "m10 bolt", "bolt zzq", "bolt zzq"], mtart=["HALB"] * 4,
               meins=["PC", "ST", "nope", "ST"])
    run(df, c)
    m = c.stats["material_types"]["HALB"]
    assert (m["total"], m["conforming"], m["proposals"], m["too_long"], m["no_template"]) == (4, 1, 3, 0, 0)
    assert m["unknown"] == {"zzq": 2}
    u = c.stats["units"]["meins"]
    assert (u["total"], u["normalised"], u["invalid"]) == (4, 1, 1)
