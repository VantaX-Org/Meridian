"""Wrong-purpose (MU-) and target-readiness (TR-) rules: each family fails its dirty case, passes its clean case
and names its basis."""

import pandas as pd

from api.services.migration import workbook as wb
from checks import field_fitness as ff
from checks.types.field_fitness_check import FieldFitnessCheck
from sap.ddic import get_dictionary

ECC = get_dictionary("ecc6")


def _rule(rules, rid):
    return next(r for r in rules if r["id"] == rid)


def _run(rule, data):
    ev = FieldFitnessCheck(rule).evaluate(pd.DataFrame(data))
    assert ev.details["basis"]
    return ev


def _live():
    """ECC with a customer append on KNA1: ZZLEGACY (open text) and ZZKTOKD (copy of the account group)."""
    kna1 = ECC.table("KNA1")
    fields = [{"name": f.name, "key": f.key, "type": f.type, "length": f.length, "domain": f.domain,
               "description": f.description, "check_table": f.check_table} for f in kna1.fields.values()]
    fields += [{"name": "ZZLEGACY", "key": False, "type": "CHAR", "length": 20, "description": "Legacy ref"},
               {"name": "ZZKTOKD", "key": False, "type": "CHAR", "length": 4, "description": "Old group"}]
    return ECC.overlay({"KNA1": {"fields": fields}})


def test_sap_shipped_z_fields_are_not_custom():
    assert not ff.is_custom(ECC.field("MARA", "ZEINR"))
    assert not ff.is_custom(ECC.field("KNB1", "ZTERM"))
    assert ff.is_custom(_live().field("KNA1", "ZZLEGACY"))


def test_bundle_rules_and_fields():
    ids = {r["id"] for r in ff.table_rules("m", "KNA1", ECC, get_dictionary("s4hana"))}
    assert {"MU-KNA1-SORTL", "MU-KNA1-STCD1", "TR-KNA1-KTOKD-REQ"} <= ids
    assert {"SORTL", "NAME1", "STCD1", "KTOKD"} <= ff.fields_for("KNA1", ECC)
    assert "ZZLEGACY" in ff.fields_for("KNA1", _live())
    assert ff.rule_name("MU-MARA-BISMT", get_dictionary("s4hana")).startswith("Old material number")
    assert ff.rule_name("VP-KNA1-X", ECC) is None


def test_sortl_legacy_id():
    r = _rule(ff.table_rules("m", "KNA1", ECC, ECC), "MU-KNA1-SORTL")
    ev = _run(r, {"KNA1.SORTL": ["C-100234", "ACME", "3M1234", ""], "KNA1.NAME1": ["Acme Ltd", "Acme Ltd", "3M1234 Inc", ""]})
    assert ev.failing.tolist() == [True, False, False, False]  # a code that is also the name is a search word
    assert ev.population.sum() == 3


def test_vat_in_tax1():
    r = _rule(ff.table_rules("m", "KNA1", ECC, ECC), "MU-KNA1-STCD1")
    ev = _run(r, {"KNA1.STCD1": ["DE136695976", "12345678", ""]})
    assert ev.failing.tolist() == [True, False, False]


def test_bismt_description():
    r = _rule(ff.table_rules("m", "MARA", ECC, ECC), "MU-MARA-BISMT")
    ev = _run(r, {"MARA.BISMT": ["HYD PUMP SEAL KIT", "600-311-3210", "A12"]})
    assert ev.failing.tolist() == [True, False, False]


def test_custom_echo_and_shape_drift():
    d = _live()
    rules = ff.table_rules("m", "KNA1", d, d)
    echo = _rule(rules, "MU-KNA1-ZZKTOKD-ECHO")
    assert "KNA1.KTOKD" in echo["compare"]
    ev = _run(echo, {"KNA1.ZZKTOKD": ["Z001", "OLD1", ""], "KNA1.KTOKD": ["Z001", "Z002", "Z001"]})
    assert ev.failing.tolist() == [True, False, False]
    assert ev.details["copies"] == {"KNA1.KTOKD": 1}

    shape = _rule(rules, "MU-KNA1-ZZLEGACY-SHAPE")
    vals = [f"AB-{1000 + i}" for i in range(60)]
    assert not _run(shape, {"KNA1.ZZLEGACY": vals}).failing.any()
    ev = _run(shape, {"KNA1.ZZLEGACY": vals + ["call John"]})
    assert ev.failing.tolist()[-1] and ev.failing.sum() == 1 and ev.details["dominant_shape"] == "A-9"
    assert not _run(shape, {"KNA1.ZZLEGACY": vals[:10] + ["call John"]}).failing.any()  # too few rows to judge


def test_sf_custom_field_echoes_picklist_value():
    sf = ECC.table("EMPEMPLOYMENT")
    assert sf is not None
    fields = [{"name": f.name, "key": f.key, "type": f.type, "length": f.length, "description": f.description,
               "source": f.source} for f in sf.fields.values()]
    fields.append({"name": "CUST_START", "key": False, "type": "STRING", "length": 255, "description": "Start copy",
                   "source": "EmpEmployment.cust_start"})
    d = ECC.overlay({"EMPEMPLOYMENT": {"fields": fields}})
    r = _rule(ff.table_rules("m", "EMPEMPLOYMENT", d, d), "MU-EMPEMPLOYMENT-CUST_START-ECHO")
    std = next(c for c in r["compare"])
    ev = _run(r, {"EMPEMPLOYMENT.CUST_START": ["X123", "free"], std: ["X123", "other"]})
    assert ev.failing.tolist() == [True, False]


def test_tr_mandatory():
    r = _rule(ff.table_rules("m", "MARA", ECC, get_dictionary("s4hana")), "TR-MARA-MTART-REQ")
    assert r["target_field"] and "s4hana_mandatory" in r["basis"]
    ev = _run(r, {"MARA.MTART": ["FERT", "", None]})
    assert ev.failing.tolist() == [False, True, True]
    # a static null_check already guards it: not flagged twice
    ids = {x["id"] for x in ff.table_rules("m", "MARA", ECC, ECC, {"MARA.MTART"})}
    assert "TR-MARA-MTART-REQ" not in ids


def test_tr_fit_against_shorter_target():
    mara = ECC.table("MARA")
    fields = [{"name": f.name, "key": f.key, "type": f.type, "length": f.length} for f in mara.fields.values()]
    for f in fields:
        if f["name"] == "BISMT":
            f["length"] = 10
    target = ECC.overlay({"MARA": {"fields": fields}}, provenance="live")
    r = _rule(ff.table_rules("m", "MARA", ECC, target), "TR-MARA-BISMT-FIT-MARA-BISMT")
    assert r["target_length"] == 10 and r["target_field"] == "MARA.BISMT"
    ev = _run(r, {"MARA.BISMT": ["12345678901", "123", ""]})
    assert ev.failing.tolist() == [True, False, False] and ev.details["too_long"] == 1


def test_workbook_rules():
    s = wb.Sheet("Customers", "grid", [
        wb.Column(header="KNA1-NAME1", id="KNA1-NAME1", mandatory=True, max_length=20),
        wb.Column(header="KNA1-LAND1", id="KNA1-LAND1", picklist="ISOCountry")])
    rules = ff.workbook_rules(wb.Workbook(sheets=[s], picklists={"isocountry": {"za", "na"}}), ECC, "m")
    req = _rule(rules, "TR-KNA1-NAME1-REQ-WB")
    assert _run(req, {"KNA1.NAME1": ["Acme", ""]}).failing.tolist() == [False, True]
    long = _rule(rules, "TR-KNA1-NAME1-FIT-WB-KNA1NAME1")
    assert _run(long, {"KNA1.NAME1": ["A" * 21, "Acme"]}).failing.tolist() == [True, False]
    pick = _rule(rules, "TR-KNA1-LAND1-FIT-WB-KNA1LAND1")
    assert "picklist ISOCountry" in pick["basis"]
    assert _run(pick, {"KNA1.LAND1": ["ZA", "DE"]}).failing.tolist() == [False, True]


def test_generate_reads_module_tables():
    rules = ff.generate("material_master", [{"id": "X", "check_class": "regex_check", "field": "MARA.MATNR"}], ECC)
    assert {"MU-MARA-BISMT", "TR-MARA-MTART-REQ"} <= {r["id"] for r in rules}
