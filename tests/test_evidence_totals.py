"""Exact totals of an evidence pack (docs/phase2/W4-programme-spec.md section 8.3). Pure over DuckDB views."""
import duckdb
import pandas as pd
import pyarrow as pa
import pytest

from api.services import evidence_totals as T
from sap.ddic import get_dictionary

D = get_dictionary("s4hana")


@pytest.fixture
def con():
    c = duckdb.connect()
    yield c
    c.close()


def frame(rows, cols):
    return pd.DataFrame(rows, columns=cols).astype("string")


def test_hash_totals_ignore_row_order_and_notice_one_changed_value(con):
    cols = ["VBELN", "POSNR", "NETWR", "WAERK"]
    a = frame([["1", "10", "5.00", "ZAR"], ["2", "10", "7.00", "ZAR"], ["3", "10", "1.00", "ZAR"]], cols)
    con.register("a", a)
    con.register("b", a.iloc[::-1].reset_index(drop=True))
    con.register("c", a.assign(NETWR=["5.00", "7.00", "1.01"]))
    assert T.row_hash_total(con, "a", cols, None) == T.row_hash_total(con, "b", cols, None)
    assert T.row_hash_total(con, "a", cols, None) != T.row_hash_total(con, "c", cols, None)
    assert T.key_hash_total(con, "a", "VBAP", D, None) == T.key_hash_total(con, "b", "VBAP", D, None)
    assert T.key_hash_total(con, "a", "VBAP", D, None) == T.key_hash_total(con, "c", "VBAP", D, None)  # keys only
    assert T.row_hash_total(con, "a", cols, None)["(client)"][0] == 3


def test_key_hash_total_survives_alpha_padding_and_restricts_to_the_loaded_keys(con):
    load = frame([["1", "10"], ["2", "10"]], ["VBELN", "POSNR"])
    target = frame([["0000000001", "000010"], ["0000000002", "000010"], ["0000000009", "000010"]],
                   ["VBELN", "POSNR"])
    con.register("t", target)
    con.register("l", load)
    keys = pa.Table.from_pandas(load)
    n, h = T.key_totals(con, "t", "VBAP", D, None, keys)["(client)"]
    assert n == 2  # the record the load did not carry is left out
    assert h == T.key_hash_total(con, "l", "VBAP", D, None)["(client)"]


def test_value_totals_per_currency_when_one_cuky_field(con):
    con.register("v", frame([["1", "10", "10.00", "ZAR"], ["2", "10", "5.50", "ZAR"], ["3", "10", "2.00", "USD"]],
                            ["VBELN", "POSNR", "NETWR", "WAERK"]))
    got = {(t["unit"]): t for t in T.value_totals(con, "v", "VBAP", D, None)["(client)"] if t["field"] == "NETWR"}
    assert got["ZAR"]["sum"] == "15.50" and got["ZAR"]["unit_field"] == "WAERK"
    assert got["USD"]["sum"] == "2.00"


def test_value_totals_ungrouped_when_the_table_has_two_currency_fields(con):
    # BSEG-like: more than one CUKY field means the total must not claim a currency
    t = next(t for t in D.tables.values() if sum(f.type == "CUKY" for f in t.fields.values()) >= 2
             and any(f.type == "CURR" for f in t.fields.values()))
    amount = next(f for f in t.fields.values() if f.type == "CURR")
    con.register("m", frame([["10.00"], ["2.50"]], [amount.name]))
    got = T.value_totals(con, "m", t.name, D, None)["(client)"]
    assert got[0]["unit_field"] is None and got[0]["unit"] is None and got[0]["sum"].startswith("12.50")


def test_unparsable_amount_is_counted_and_left_out(con):
    con.register("v", frame([["1", "10", "10.00", "ZAR"], ["2", "10", "abc", "ZAR"], ["3", "10", "", "ZAR"]],
                            ["VBELN", "POSNR", "NETWR", "WAERK"]))
    g = T.value_totals(con, "v", "VBAP", D, None)["(client)"][0]
    assert (g["sum"], g["non_blank"], g["unparsed"]) == ("10.00", 2, 1)


def test_sap_trailing_minus_is_a_negative(con):
    con.register("v", frame([["1", "10", "10.00-", "ZAR"], ["2", "10", "4.00", "ZAR"]],
                            ["VBELN", "POSNR", "NETWR", "WAERK"]))
    assert T.value_totals(con, "v", "VBAP", D, None)["(client)"][0]["sum"] == "-6.00"


def test_personal_amount_in_a_small_group_is_withheld(con, monkeypatch):
    monkeypatch.setattr(T, "is_pii_field", lambda f: True)
    con.register("v", frame([["1", "10", "9000.00", "ZAR"]] * 3, ["VBELN", "POSNR", "NETWR", "WAERK"]))
    g = T.value_totals(con, "v", "VBAP", D, None)["(client)"][0]
    assert g["sum"] is None and g["withheld"] is True
    con.register("w", frame([["1", "10", "1.00", "ZAR"]] * 5, ["VBELN", "POSNR", "NETWR", "WAERK"]))
    assert T.value_totals(con, "w", "VBAP", D, None)["(client)"][0]["sum"] == "5.00"


def test_a_million_cents_sum_exactly(con):
    n = 1_000_000
    con.register("big", pd.DataFrame({"NETWR": ["0.01"] * n, "WAERK": ["ZAR"] * n}).astype("string"))
    assert T.value_totals(con, "big", "VBAP", D, None)["(client)"][0]["sum"] == "10000.00"


def test_org_unit_grouping_and_client_fallback(con):
    assert T.org_unit_column("KNB1") == ("BUKRS", "company_code")
    assert T.org_unit_column("KNA1") == (None, None)
    con.register("k", frame([["1", "1000"], ["2", "1000"], ["3", "2000"], ["4", ""]], ["KUNNR", "BUKRS"]))
    got = T.row_hash_total(con, "k", ["KUNNR", "BUKRS"], "BUKRS")
    assert {u: n for u, (n, _) in got.items()} == {"1000": 2, "2000": 1, "(client)": 1}
