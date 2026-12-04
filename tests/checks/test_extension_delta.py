"""extension_delta: a field compared across a record's plant / company code / sales area
extensions, the outlier extension blamed once."""

import pandas as pd

from checks.types.extension_delta import NO_MAJORITY, ExtensionDeltaCheck

RULE = {"id": "T", "check_class": "extension_delta", "field": "MARC.PRCTR", "record_key": ["MARC.MATNR"],
        "org_keys": ["MARC.WERKS"], "mode": "must_match", "deleted_field": "MARC.LVORM",
        "severity": "medium", "message": "m"}


def _run(rule, rows):
    df = pd.DataFrame(rows, columns=["MARC.MATNR", "MARC.WERKS", "MARC.PRCTR", "MARC.LVORM", "T001W.LAND1"])
    return ExtensionDeltaCheck(rule).run(df, ["MARC.MATNR", "MARC.WERKS"])


def _failing(r):
    return sorted(r.failing_record_keys)


def test_must_match_blames_outlier_once():
    r = _run(RULE, [("M1", "1000", "PC1", "", "ZA"), ("M1", "2000", "PC1", "", "ZA"),
                    ("M1", "3000", "PC9", "", "ZA"), ("M2", "1000", "PC1", "", "ZA"),
                    ("M2", "2000", "PC1", "", "ZA")])
    assert (r.total_count, r.affected_count) == (5, 1)
    assert _failing(r) == ["MATNR=M1|WERKS=3000"]
    s = r.details["sample_failing_records"][0]
    assert s["majority_value"] == "PC1" and s["majority_org_units"] == "1000, 2000"
    assert s["value_spread"] == "PC1 at 1000, 2000; PC9 at 3000"
    assert r.details["records_with_delta"] == 1 and r.details["records_compared"] == 2


def test_must_match_tie_flags_every_extension():
    r = _run(RULE, [("M1", "1000", "PC1", "", "ZA"), ("M1", "2000", "PC2", "", "ZA")])
    assert (r.total_count, r.affected_count) == (2, 2)
    assert r.details["sample_failing_records"][0]["majority_value"] == NO_MAJORITY


def test_majority_needs_more_than_half():
    rule = {**RULE, "mode": "majority"}
    tie = _run(rule, [("M1", "1000", "A", "", "ZA"), ("M1", "2000", "B", "", "ZA")])
    assert (tie.total_count, tie.affected_count) == (2, 0)
    spread = _run(rule, [("M1", "1", "A", "", "ZA"), ("M1", "2", "A", "", "ZA"), ("M1", "3", "B", "", "ZA"),
                         ("M1", "4", "C", "", "ZA")])
    assert spread.affected_count == 0  # A holds 2 of 4: no clear majority
    clear = _run(rule, [("M1", "1", "A", "", "ZA"), ("M1", "2", "A", "", "ZA"), ("M1", "3", "B", "", "ZA")])
    assert _failing(clear) == ["MATNR=M1|WERKS=3"]


def test_allowed_by_partitions_the_comparison():
    rule = {**RULE, "field": "MARC.PRCTR", "allowed_by": ["T001W.LAND1"]}
    rows = [("M1", "1000", "A", "", "ZA"), ("M1", "2000", "A", "", "ZA"), ("M1", "3000", "B", "", "NA")]
    r = _run(rule, rows)
    assert r.affected_count == 0  # the Namibian plant differs by country, which is allowed
    assert r.total_count == 2  # the NA plant has no peer in its country: not compared
    r = _run(rule, rows + [("M1", "4000", "C", "", "NA"), ("M1", "5000", "C", "", "NA")])
    assert _failing(r) == ["MATNR=M1|WERKS=3000"]


def test_single_extension_is_out_of_scope():
    r = _run(RULE, [("M1", "1000", "PC1", "", "ZA"), ("M2", "1000", "PC2", "", "ZA"),
                    ("M2", "2000", "", "", "ZA")])  # a blank value is no extension to compare
    assert (r.total_count, r.affected_count) == (0, 0)


def test_deleted_extension_is_neither_compared_nor_blamed():
    r = _run(RULE, [("M1", "1000", "PC1", "", "ZA"), ("M1", "2000", "PC1", "", "ZA"),
                    ("M1", "3000", "PC9", "X", "ZA")])
    assert (r.total_count, r.affected_count) == (2, 0)
    r = _run(RULE, [("M1", "1000", "PC1", "", "ZA"), ("M1", "3000", "PC9", "X", "ZA")])
    assert r.total_count == 0  # one live extension left


def test_blank_is_value_flags_the_unset_indicator():
    rule = {**RULE, "blank_is_value": True}
    r = _run(rule, [("M1", "1000", "X", "", "ZA"), ("M1", "2000", "X", "", "ZA"), ("M1", "3000", "", "", "ZA"),
                    ("M2", "1000", "", "", "ZA"), ("M2", "2000", "", "", "ZA")])
    assert (r.total_count, r.affected_count) == (5, 1)
    assert _failing(r) == ["MATNR=M1|WERKS=3000"]
    # without the option a blank is unmaintained and out of scope
    r = _run(RULE, [("M1", "1000", "X", "", "ZA"), ("M1", "2000", "X", "", "ZA"), ("M1", "3000", "", "", "ZA")])
    assert r.affected_count == 0


def test_missing_column_skips():
    df = pd.DataFrame({"MARC.MATNR": ["M1"], "MARC.WERKS": ["1"]})
    assert ExtensionDeltaCheck(RULE).run(df) is None


def test_bad_mode_is_an_error():
    r = _run({**RULE, "mode": "any"}, [("M1", "1", "A", "", "ZA"), ("M1", "2", "B", "", "ZA")])
    assert r.error
