"""Shadow load predictors on hand-built target configuration (docs/phase2/W4-programme-spec.md section 13, lane A).
No Postgres, no SAP message numbers: a message is learned from a real log, never typed here."""
from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pandas as pd

from api.services.migration import shadow_predictors as sp
from api.services.migration.load_plan import Edge, Evidence
from tests._w4_dictionary import fields

KEY = b"k" * 32


def _load(table: str, **cols) -> dict[str, pd.DataFrame]:
    df = pd.DataFrame(cols)
    df["SOURCE_RECORD"] = [f"{table}={i}" for i in range(len(df))]
    df["SOURCE_TABLE"] = table
    return {table: df}


def _by(preds, predictor):
    return sorted(p.record_key for p in preds if p.predictor == predictor)


# ── catalogue ────────────────────────────────────────────────────────────────

def test_catalogue_maps_gaps_and_s4_rules_and_carries_no_message_number():
    cat = sp.catalogue()
    assert sp.predictor_for_gap("check_table_value", "") == "SL-CT"
    assert sp.predictor_for_gap("target_mandatory", "") == "SL-FS-REQ"
    assert sp.predictor_for_gap("s4_load", "S4L-MM-MATNR-LEN reason") == "SL-S4L-MM-MATNR-LEN"
    assert sp.predictor_for_gap("case_change", "") is None and sp.predictor_for_gap("s4_load", "nonsense") is None
    assert cat["SL-S4L-MM-MATNR-LEN"].family == "s4_rule" and len(sp.catalogue_sha256()) == 64
    assert not any(hasattr(p, "msg_class") for p in cat.values())  # a message class is learned, never shipped


def test_every_number_field_exists_in_the_dictionary():
    spec = sp._raw()["number_range_objects"]
    for obj, s in spec.items():
        table, gfield = s["group_field"].split(".")
        assert {gfield, sp.NUMBER_FIELD[obj]} <= fields(table), obj


# ── number ranges ────────────────────────────────────────────────────────────

NRIV = [
    {"OBJECT": "KREDITOR", "NRRANGENR": "01", "EXTERNIND": "X", "FROMNUMBER": "0000100000", "TONUMBER": "0000199999",
     "NRLEVEL": "0000000000", "SUBOBJECT": "", "TOYEAR": "0000"},
    {"OBJECT": "KREDITOR", "NRRANGENR": "03", "EXTERNIND": "", "FROMNUMBER": "0000200000", "TONUMBER": "0000200002",
     "NRLEVEL": "0000200000", "SUBOBJECT": "", "TOYEAR": "0000"},
]
T077K = [{"KTOKK": "KRED", "NUMKR": "01"}, {"KTOKK": "LIEF", "NUMKR": "02"}, {"KTOKK": "INT", "NUMKR": "03"}]


def test_number_range_each_predictor():
    load = _load("LFA1",
                 LIFNR=["0000100001", "0000300001", "0000100002", "0000500001", "0000200000", "0000200001",
                        "0000200002"],
                 KTOKK=["KRED", "KRED", "KRED", "LIEF", "INT", "INT", "INT"])
    preds, nev = sp.number_ranges(load, {"NRIV": NRIV, "T077K": T077K}, None)
    assert not [n for n in nev if "supplier" in n.reason]
    assert _by(preds, "SL-NR-EXT") == ["LFA1=1"]            # 0000300001 is outside the external interval
    assert _by(preds, "SL-NR-NONE") == ["LFA1=3"]           # group LIEF -> range 02, which has no NRIV row
    assert _by(preds, "SL-NR-INT") == ["LFA1=4", "LFA1=5", "LFA1=6"]   # internal range, number supplied (warning)
    assert _by(preds, "SL-NR-FULL") == ["LFA1=4", "LFA1=5", "LFA1=6"]  # 2 free numbers (0..2 after level), 3 records
    assert {p.severity for p in preds if p.predictor == "SL-NR-INT"} == {"low"}
    assert all(p.value_digest is None and p.source_table == "LFA1" for p in preds)


def test_number_range_object_absent_from_nriv_is_not_evaluated_never_predicted():
    load = _load("LFA1", LIFNR=["0000900000"], KTOKK=["KRED"])
    preds, nev = sp.number_ranges(load, {"NRIV": [dict(NRIV[0], OBJECT="DEBITOR")], "T077K": T077K}, None)
    assert preds == []
    assert {n.predictor for n in nev} == set(sp.NR_IDS) and "KREDITOR" in nev[0].reason and nev[0].table == "NRIV"
    _, nev2 = sp.number_ranges(load, {}, None)  # NRIV not read at all
    assert {n.table for n in nev2} == {"NRIV"}


def test_number_range_applies_the_tenant_override_of_the_object_name():
    load = _load("LFA1", LIFNR=["0000300001"], KTOKK=["KRED"])
    cfg = {"NRIV": [dict(NRIV[0], OBJECT="ZKRED")], "T077K": T077K}
    assert sp.number_ranges(load, cfg, None)[0] == []
    assert _by(sp.number_ranges(load, cfg, None, {"vendor": "ZKRED"})[0], "SL-NR-EXT") == ["LFA1=0"]


def test_number_range_of_an_accounting_document_is_per_company_code_and_year():
    nriv = [{"OBJECT": "RF_BELEG", "NRRANGENR": "19", "SUBOBJECT": "1000", "TOYEAR": "2026", "EXTERNIND": "X",
             "FROMNUMBER": "1900000000", "TONUMBER": "1999999999", "NRLEVEL": "0"}]
    load = _load("BKPF", BUKRS=["1000", "1000", "2000"], GJAHR=["2026", "2025", "2026"], BLART=["KR"] * 3,
                 BELNR=["1900000001", "1900000001", "1900000001"])
    preds, _ = sp.number_ranges(load, {"NRIV": nriv, "T003": [{"BLART": "KR", "NUMKR": "19"}]}, None)
    assert _by(preds, "SL-NR-NONE") == ["BKPF=1", "BKPF=2"]  # no interval for 2025 or for company code 2000
    assert _by(preds, "SL-NR-EXT") == []


# ── field status group, period, reference, learned ───────────────────────────

def test_field_status_group_of_a_gl_account():
    load = _load("SKB1", BUKRS=["1000", "1000", "2000"], SAKNR=["1", "2", "3"], FSTAG=["G001", "G002", "G001"])
    cfg = {"T001": [{"BUKRS": "1000", "FSTVA": "K001"}], "T004F": [{"BUKRS": "K001", "FSTAG": "G001"}]}
    preds, nev = sp.field_status_group(load, cfg, None)
    assert _by(preds, "SL-FS-GRP") == ["SKB1=1"] and nev == []  # company 2000 is not in T001: not judged
    assert sp.field_status_group(load, {"T001": cfg["T001"]}, None)[1][0].table == "T004F"


def test_posting_period_open_closed_and_no_date():
    load = _load("BSID", BUKRS=["1000", "2000"], KUNNR=["C1", "C2"])
    cfg = {"T001": [{"BUKRS": "1000", "OPVAR": "0001"}, {"BUKRS": "2000", "OPVAR": "0002"}],
           "T001B": [{"BUKRS": "0001", "MKOAR": "+", "FRYE1": "2026", "FRPE1": "001", "TOYE1": "2026", "TOPE1": "006"},
                     {"BUKRS": "0002", "MKOAR": "D", "FRYE1": "2026", "FRPE1": "001", "TOYE1": "2026", "TOPE1": "012"}]}
    assert sp.posting_period(load, cfg, date(2026, 5, 10))[0] == []                          # open for both
    assert _by(sp.posting_period(load, cfg, date(2026, 9, 10))[0], "SL-PERIOD") == ["BSID=0"]  # closed for company 1000
    preds, nev = sp.posting_period(load, cfg, None)
    assert preds == [] and nev[0].predictor == "SL-PERIOD" and "posting date" in nev[0].reason


def _plan():
    ev = Evidence("BSID.KUNNR", "Customer", "KNA1", True, "required")
    return SimpleNamespace(edges=[Edge("sd_customer_master", "fi_ar", "required", [ev])])


def test_reference_to_a_held_back_parent_that_is_not_in_the_target():
    load = _load("BSID", KUNNR=["C1", "C2", "C1"])
    held = {"KNA1": {"KUNNR=C1"}}
    unknown = sp.reference_sets(_plan(), held, {}, load)
    assert _by(unknown, "SL-REF") == ["BSID=0", "BSID=2"] and all(p.provisional for p in unknown)  # no target extract
    firm = sp.reference_sets(_plan(), held, {"KNA1": {"KUNNR=C9"}}, load)
    assert len(firm) == 2 and not any(p.provisional for p in firm)
    assert sp.reference_sets(_plan(), held, {"KNA1": {"KUNNR=C1"}}, load) == []  # the parent is already there


def test_learned_rule_predicts_and_is_provisional_until_confirmed():
    load = _load("LFB1", ZTERM=["Z099", "0001", "Z099"])
    rule = {"target_table": "LFB1", "target_field": "ZTERM", "value_digest": sp.digest_bytes(KEY, "Z099"),
            "status": "active", "confirmed": False}
    preds = sp.learned(load, [rule], KEY)
    assert _by(preds, "SL-LRN") == ["LFB1=0", "LFB1=2"] and all(p.provisional and p.basis == "learned" for p in preds)
    assert not any(p.provisional for p in sp.learned(load, [{**rule, "confirmed": True}], KEY))
    assert sp.learned(load, [{**rule, "status": "withdrawn"}], KEY) == []
    assert "Z099" not in str(preds[0])


def test_baseline_makes_a_configuration_predictor_provisional_in_the_sink(tmp_path):
    sink = sp.ShadowSink(KEY, "baseline", directory=str(tmp_path))
    load = _load("SKB1", BUKRS=["1000"], SAKNR=["1"], FSTAG=["G002"])
    cfg = {"T001": [{"BUKRS": "1000", "FSTVA": "K001"}], "T004F": [{"BUKRS": "K001", "FSTAG": "G001"}]}
    sink.add_predictions("fi_gl", sp.field_status_group(load, cfg, None)[0])
    sink.add_predictions("fi_gl", sp.learned(_load("LFB1", ZTERM=["Z099"]), [
        {"target_table": "LFB1", "target_field": "ZTERM", "value_digest": sp.digest_bytes(KEY, "Z099"), "confirmed": True}], KEY))
    df = sink.finish().read_all().to_pandas()
    sink.cleanup()
    fs = df[df.predictor == "SL-FS-GRP"].iloc[0]
    assert fs.basis == "baseline" and fs.provisional and fs.module == "fi_gl"
    lrn = df[df.predictor == "SL-LRN"].iloc[0]
    assert lrn.basis == "learned" and not lrn.provisional  # a learned rule is judged on what the target said
