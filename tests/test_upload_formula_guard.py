"""The upload formula-injection guard (api/routes/upload.py, security review M9): no deprecated pandas behaviour,
every OWASP CSV-injection prefix neutralised, SAP-mapped columns and plain signed numbers left alone."""
from __future__ import annotations

import warnings

import pandas as pd
import pytest

from api.routes.upload import _sanitise_formula_injection


def _frame() -> pd.DataFrame:
    return pd.DataFrame({
        "note": ["=CMD('calc')", "+HYPERLINK(\"http://x\")", "-1+2", "@SUM(A1)", "\tfoo", "\rbar", "  =1+1", "plain",
                 None, "-12.50"],
        "BUT000.TEL_NUMBER": ["+27 82 123 4567", "=x", "-5-5", "@a", "\tx", "\ry", "ok", "ok", None, "+5"],
        "amount": [1, -2, 3, -4, 5, 6, 7, 8, 9, 10],
    })


def test_no_pandas_deprecation_warning() -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("error")  # Pandas4Warning (or any other) fails the test
        _sanitise_formula_injection(_frame(), {"BUT000.TEL_NUMBER"})


def test_every_prefix_is_neutralised_and_mapped_columns_are_skipped() -> None:
    before = _frame()
    out = _sanitise_formula_injection(_frame(), {"BUT000.TEL_NUMBER"})
    assert out["note"].tolist()[:7] == ["'=CMD('calc')", "'+HYPERLINK(\"http://x\")", "'-1+2", "'@SUM(A1)",
                                        "'\tfoo", "'\rbar", "'  =1+1"]
    assert out["note"].iloc[7] == "plain" and pd.isna(out["note"].iloc[8])
    assert out["note"].iloc[9] == "-12.50"  # a plain signed number is data
    assert out["BUT000.TEL_NUMBER"].tolist() == before["BUT000.TEL_NUMBER"].tolist()  # SAP-mapped: untouched
    assert out["amount"].tolist() == before["amount"].tolist()  # not a string column


@pytest.mark.parametrize("dtype", [object, "str", "string"])
def test_every_string_dtype_is_guarded(dtype) -> None:
    df = pd.DataFrame({"c": pd.Series(["=1", "ok", None], dtype=dtype)})
    assert _sanitise_formula_injection(df, set())["c"].iloc[0] == "'=1"


def test_object_column_with_mixed_values() -> None:
    df = pd.DataFrame({"c": pd.Series(["=1", 5, None, "@x"], dtype=object)})
    out = _sanitise_formula_injection(df, set())["c"].tolist()
    assert out[0] == "'=1" and out[1] == 5 and out[2] is None and out[3] == "'@x"
