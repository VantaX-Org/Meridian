"""A chunk with a repeated key logs the count and the column names, never key values, not row content."""
import logging
import time

import pandas as pd

from api.services import connectivity_manager as cm


class Conn:
    def read_table_chunks(self, *a, **k):
        yield pd.DataFrame({"MATNR": ["A", "A", "B"], "BWKEY": ["1", "1", "1"], "VERPR": ["1", "2", "3"]})


def test_duplicate_key_logged(caplog) -> None:
    entry = {"rows": 0, "source_rows": 3}
    with caplog.at_level(logging.WARNING, logger="meridian.connectivity_manager"):
        list(cm.ConnectivityManager._stream_table(object.__new__(cm.ConnectivityManager), Conn(), "MBEW",
                                                  ["MATNR", "BWKEY", "VERPR"], ["MATNR", "BWKEY"], None, 0,
                                                  lambda *a: None, entry, time.monotonic()))
    assert entry["duplicate_keys"] == 1 and entry["complete"] is False
    msg = caplog.text
    assert "1 duplicate key(s) on ['MATNR', 'BWKEY']" in msg and "differ in ['VERPR']" in msg
    assert "'A'" not in msg


def test_duplicate_key_logged_in_helper(caplog) -> None:
    df = pd.DataFrame({"LGNUM": ["1", "1"], "LGPLA": ["A", "A"], "X": ["p", "q"]})
    with caplog.at_level(logging.WARNING, logger="meridian.connectivity_manager"):
        cm._log_duplicate_keys("LAGP", df, ["LGNUM", "LGPLA"])
    assert "1 duplicate key(s)" in caplog.text and "differ in ['X']" in caplog.text
    assert "'A'" not in caplog.text
