"""Fixture contract for SuccessFactors rule depth batch 3 (Komatsu countries ZAF, BWA, MOZ, NAM):
EC1295-EC1307, PAY223-PAY227, BEN112-BEN114.
Each fixture has one clean row and one bad row; the rule must flag only the bad one."""
import re

import pandas as pd
import pytest
import yaml

from checks.frames import TableFrames
from checks.runner import run_rule
from sap.ddic import get_dictionary

S4 = get_dictionary("s4hana")
SF = "checks/rules/successfactors/"
FILES = {"employee_central": ("EC", 1295, 1307), "payroll_integration": ("PAY", 223, 227),
         "benefits": ("BEN", 112, 114)}
BY_ID, MODULE, NEW = {}, {}, []
for mod, (pfx, lo, hi) in FILES.items():
    for r in yaml.safe_load(open(f"{SF}{mod}.yaml"))["rules"]:
        BY_ID[r["id"]] = r
        MODULE[r["id"]] = mod
        m = re.fullmatch(rf"{pfx}(\d+)", r["id"])
        if m and lo <= int(m.group(1)) <= hi:
            NEW.append(r)
MANDATORY = ["id", "field", "check_class", "severity", "dimension", "message",
             "why_it_matters", "rule_authority", "sap_impact", "fix_map", "record_fix_template"]
PI, WP, EE, FC = "PERINFO", "EMPWORKPERMIT", "EMPEMPLOYMENT", "FOCOMPANY"
PA, PM, DP = "PERADDRESS", "PAYMENTINFO", "DEPENDENT"


def frame(table, **cols):
    return pd.DataFrame({f"{table}.{k}": v for k, v in cols.items()})


def pi(country, ids, **cols):
    return {PI: frame(PI, PERSON_ID=["p1", "p2"], NATIONAL_ID_COUNTRY=[country, country], NATIONAL_ID=ids, **cols)}


def pay(**cols):
    cols.setdefault("USERID", ["u1", "u2"])
    return {PM: frame(PM, **cols)}


def dep(country, ids):
    return {DP: frame(DP, PERSON_ID=["p1", "p2"], RELATED_PERSON_ID=["d1", "d2"],
                      NATIONAL_ID_COUNTRY=[country, country], NATIONAL_ID=ids)}


def wp(**cols):
    return {WP: frame(WP, USERID=["u1", "u2"], **cols),
            EE: frame(EE, USERID=["u1", "u2"], PERSON_ID=["p1", "p2"]),
            PI: frame(PI, PERSON_ID=["p1", "p2"], NATIONAL_ID=["8001015009087", "8001015009088"],
                      NATIONALITY=["ZAF", "ZAF"])}


CASES = {
    "EC1295": pi("BWA", ["123415678", "12341567"]),
    "EC1296": pi("BWA", ["123425678", "123435678"]),
    "EC1297": pi("BWA", ["123415678", "123425678"], GENDER=["M", "M"]),
    "EC1298": pi("BWA", ["123425678", "123415678"], GENDER=["F", "F"]),
    "EC1299": pi("NAM", ["80010110012", "8001011001"]),
    "EC1300": pi("NAM", ["80010110012", "80020210012"], DATE_OF_BIRTH=["19800101", "19800101"]),
    "EC1301": pi("NAM", ["80010110012", "80130110012"]),
    "EC1302": pi("MOZ", ["110100123456B", "110100123456"]),
    "EC1303": wp(DOCUMENT_NUMBER=["WP123456", "8001015009088"]),
    "EC1304": wp(COUNTRY=["BWA", "ZAF"]),
    "EC1305": {FC: frame(FC, EXTERNAL_CODE=["C1", "C2"], COUNTRY=["NAM", "BWA"], CURRENCY=["NAD", "ZAR"])},
    "EC1306": {PA: frame(PA, PERSON_ID=["p1", "p2"], COUNTRY=["MOZ", "MOZ"], ZIPCODE=["1100", "M1100"])},
    "EC1307": {PA: frame(PA, PERSON_ID=["p1", "p2"], COUNTRY=["BWA", "BWA"], ZIPCODE=[None, "P.O. Box 45"])},
    "PAY223": pay(BANK_COUNTRY=["NAM", "MOZ"], CURRENCY=["ZAR", "USD"]),
    "PAY224": pay(BANK_COUNTRY=["ZAF", "ZAF"], IBAN=[None, "62001234567"]),
    "PAY225": pay(BANK_COUNTRY=["MOZ", "MOZ"], IBAN=["MZ59000301080016367102371", "MZ5900030108001636710237"]),
    "PAY226": pay(BANK_COUNTRY=["NAM", "NAM"], IBAN=[None, None], ROUTING_NUMBER=["280172", "2801"]),
    "PAY227": pay(BANK_COUNTRY=["BWA", "BWA"], IBAN=[None, None], ROUTING_NUMBER=["290267", "29026A"]),
    "BEN112": dep("BWA", ["123415678", "1234156789"]),
    "BEN113": dep("NAM", ["80010110012", "800101100"]),
    "BEN114": dep("MOZ", ["110100123456B", "11010012345BB"]),
}


def fire(rid, tables, scoped_out=False):
    frames = TableFrames(tables, S4, module=MODULE[rid])
    _, res = run_rule(dict(BY_ID[rid]), frames, {})
    if scoped_out and res is None:  # no row in scope: the rule does not apply
        return 0
    assert res is not None and not res.error, (rid, res and res.error)
    return res.affected_count


def test_ids_contiguous_and_fully_enriched():
    assert len(NEW) == 21
    for r in NEW:
        for k in MANDATORY:
            assert r.get(k), (r["id"], k)
        assert "__other__" in r["fix_map"], r["id"]
        cols = re.findall(r"`([A-Z0-9]+\.[A-Z0-9_]+)`", r.get("fail_when", "")) + [r["field"]]
        cols += re.findall(r"\{([A-Z0-9]+\.[A-Z0-9_]+)\}", r["record_fix_template"])
        cols += list(r.get("applies_when") or {}) + list(r.get("group_by") or [])
        for c in cols:
            assert S4.field(*c.split(".")) is not None, (r["id"], c)


def test_every_new_rule_has_a_fixture():
    assert {r["id"] for r in NEW} == set(CASES)


@pytest.mark.parametrize("rid", sorted(CASES))
def test_flags_only_the_bad_row(rid):
    assert fire(rid, CASES[rid]) == 1


@pytest.mark.parametrize("rid,tables", [
    # Another country is out of scope for a country rule.
    ("EC1295", pi("ZAF", ["8001015009087", "8001015009088"])),
    ("EC1302", pi("BWA", ["123415678", "123425678"])),
    ("EC1307", {PA: frame(PA, PERSON_ID=["p1", "p2"], COUNTRY=["ZAF", "ZAF"], ZIPCODE=["0001", "2196"])}),
    ("PAY224", pay(BANK_COUNTRY=["MOZ", "MOZ"], IBAN=["MZ59000301080016367102371", None])),
    # IBAN present: the branch code is not required.
    ("PAY226", pay(BANK_COUNTRY=["NAM", "NAM"], IBAN=["X", "Y"], ROUTING_NUMBER=[None, "1"])),
    # Rand is legal tender in Namibia.
    ("PAY223", pay(BANK_COUNTRY=["NAM", "ZAF"], CURRENCY=["ZAR", "ZAR"])),
    # Blank currency is a completeness finding elsewhere, not a mismatch.
    ("EC1305", {FC: frame(FC, EXTERNAL_CODE=["C1", "C2"], COUNTRY=["MOZ", "ZAF"], CURRENCY=["MZN", None])}),
])
def test_out_of_scope_rows_not_flagged(rid, tables):
    assert fire(rid, tables, scoped_out=True) == 0
