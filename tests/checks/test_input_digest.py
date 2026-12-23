"""Input digest of the values a rule judged (docs/phase2/W1-foundation-spec.md section 7.1)."""
import hashlib
import unicodedata

import numpy as np
import pandas as pd

from checks.base import input_digests
from checks.ddic_conformance import run_conformance
from checks.types.null_check import NullCheck
from checks.types.regex_check import RegexCheck
from sap.ddic import get_dictionary


def _digest(values: dict, columns=None) -> bytes:
    df = pd.DataFrame({k: [v] for k, v in values.items()})
    return input_digests(df, columns or list(values))[1][0]


def test_field_order_does_not_matter():
    df = pd.DataFrame({"T.A": ["x"], "T.B": ["y"], "T.C": ["z"]})
    assert input_digests(df, ["T.A", "T.B", "T.C"]) == input_digests(df, ["T.C", "T.A", "T.B", "T.A"])


def test_null_blank_and_trailing_space_are_equal():
    base = _digest({"T.A": ""})
    for v in (None, np.nan, pd.NA, "  ", "\t"[:0]):
        assert _digest({"T.A": v}) == base
    assert _digest({"T.A": "abc   "}) == _digest({"T.A": "abc"})


def test_leading_space_case_and_value_change_differ():
    base = _digest({"T.A": "Abc"})
    assert _digest({"T.A": " Abc"}) != base
    assert _digest({"T.A": "abc"}) != base
    assert _digest({"T.A": "Abd"}) != base


def test_nfc_normalisation():
    composed, decomposed = "\u00e9", unicodedata.normalize("NFD", "\u00e9")
    assert composed != decomposed
    assert _digest({"T.A": composed}) == _digest({"T.A": decomposed})


def test_field_name_is_part_of_the_message():
    assert _digest({"T.A": "1", "T.B": "2"}) != _digest({"T.A": "2", "T.B": "1"})


def test_masked_columns_are_hashed_unmasked():
    df = pd.DataFrame({"PA0002.NACHN": ["Smith", "Jones"], "PA0002.PERNR": ["1", "2"]})
    res = RegexCheck({"id": "R", "field": "PA0002.NACHN", "pattern": r"^$"}).run(df, key_cols=["PA0002.PERNR"])
    values = [v["PA0002.NACHN"] for v in res.failing_record_values]
    assert values == ["\u2022\u2022\u2022"] * 2  # masked for display
    assert res._input_digests[0] != res._input_digests[1]  # but the hash saw the real values


def test_golden_vector():
    df = pd.DataFrame({"T.B": ["two", None], "T.A": ["one ", "\u00e9"]})
    fields, digests = input_digests(df, ["T.B", "T.A", "T.MISSING"])
    assert fields == ["T.A", "T.B"]
    # written out by hand from the spec: "mih1", then 0x1E name 0x1F value per field in order
    assert digests[0] == hashlib.sha256(b"mih1\x1eT.A\x1fone\x1eT.B\x1ftwo").digest()
    assert digests[1] == hashlib.sha256("mih1\x1eT.A\x1f\u00e9\x1eT.B\x1f".encode()).digest()
    # and frozen, so the algorithm cannot drift unnoticed
    assert digests[0].hex() == "90a1fd6ed96598647fb15860f6593827a5e9b70955a4c7c569197cd6b262796e"
    assert digests[1].hex() == "d8754dcf6624436d21d2705ac1d038e46f8163c4671d5471d90f661f779e6c0d"


def test_empty_field_set_returns_no_digests():
    assert input_digests(pd.DataFrame({"T.A": ["x"]}), ["T.NOPE"]) == ([], [])


def test_digests_are_parallel_to_keys():
    df = pd.DataFrame({"T.ID": [str(i) for i in range(5)], "T.A": ["", "x", "", "y", ""]})
    res = NullCheck({"id": "N", "field": "T.A"}).run(df, key_cols=["T.ID"])
    assert len(res._input_digests) == len(res.failing_record_keys) == 3
    assert res._input_fields == ["T.A"]


def test_flag_off_computes_nothing(monkeypatch):
    monkeypatch.setenv("MERIDIAN_LEDGER_INPUT_HASH", "false")
    df = pd.DataFrame({"T.ID": ["1"], "T.A": [""]})
    assert NullCheck({"id": "N", "field": "T.A"}).run(df, key_cols=["T.ID"])._input_digests is None


def test_ddic_conformance_digests_are_parallel_to_keys():
    df = pd.DataFrame({"MARA.MATNR": ["1", "2", "3"], "MARA.MEINS": ["ST", "TOOLONGUNIT", "XXXXXXXXXXXXX"]})
    res = [r for r in run_conformance("MARA", df, get_dictionary("s4hana"), "material_master", ["MARA.MATNR"])
           if r.failing_record_keys]
    assert res and all(len(r._input_digests) == len(r.failing_record_keys) for r in res)
    assert res[0]._input_fields == ["MARA.MEINS"] and res[0]._input_digests[0] != res[0]._input_digests[1]
