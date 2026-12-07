"""sap_number / is_blank computed per distinct value must equal the row-by-row result."""
import numpy as np
import pandas as pd
import pytest

from checks.base import _is_blank, _sap_number, is_blank, sap_number

POOL = ["1.000", "12,500", "1234.50-", " 7 ", "", "00000000", None, "abc", "+3", "0", "1,234.50", "000000", "5.5"]


@pytest.mark.parametrize("dtype", ["object", "string", "string[pyarrow]"])
def test_by_value_matches_row_wise(dtype):
    rng = np.random.default_rng(0)
    s = pd.Series(rng.choice(np.array(POOL, dtype=object), 50_000), dtype=dtype, index=np.arange(50_000) * 3)
    for fast, slow in ((sap_number, _sap_number), (is_blank, _is_blank)):
        out = fast(s)
        pd.testing.assert_series_equal(out, slow(s), check_names=False)
        assert out.index.equals(s.index)


def test_european_column_decided_from_distinct_values():
    s = pd.Series(["1.234,50", "12,5", None] * 10_000, dtype="string")
    pd.testing.assert_series_equal(sap_number(s), _sap_number(s))
    assert sap_number(s).iloc[0] == 1234.5
