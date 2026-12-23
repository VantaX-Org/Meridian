"""Document flow from predecessor fields (docs/phase2/W3-process-spec.md section 5.4). DuckDB in memory, no SAP."""
import duckdb
import pandas as pd
import pytest

from api.services.process_evidence import docflow


def _t(table, rows):
    return pd.DataFrame([{f"{table}.{k}": v for k, v in r.items()} for r in rows])


TABLES = {
    "EBAN": _t("EBAN", [{"BANFN": "0010000001", "BNFPO": "00010"}]),
    "EKPO": _t("EKPO", [{"EBELN": "4500000001", "EBELP": "00010", "BANFN": "0010000001", "BNFPO": "00010"},
                        {"EBELN": "4500000002", "EBELP": "00010", "BANFN": "", "BNFPO": "00000"}]),
    "EKBE": _t("EKBE", [{"EBELN": "4500000001", "EBELP": "00010", "VGABE": "1", "BELNR": "5000000001", "GJAHR": "2026",
                         "BUZEI": "0001", "BUDAT": "20261101"},
                        {"EBELN": "4500000001", "EBELP": "00010", "VGABE": "2", "BELNR": "5100000001", "GJAHR": "2026",
                         "BUZEI": "0001", "BUDAT": "20261105"}]),
    "BSIK": _t("BSIK", [{"BUKRS": "1000", "BELNR": "1900000001", "GJAHR": "2026", "BUZEI": "001", "EBELN": "4500000001",
                         "EBELP": "00010", "BUDAT": "20261106"}]),
    "VBAP": _t("VBAP", [{"VBELN": "0000100001", "POSNR": "000010"}]),
    "LIPS": _t("LIPS", [{"VBELN": "0080000001", "POSNR": "000010", "VGBEL": "0000100001", "VGPOS": "000010"}]),
    "VBRP": _t("VBRP", [{"VBELN": "0090000001", "POSNR": "000010", "VGBEL": "0080000001", "VGPOS": "000010",
                         "AUBEL": "0000100001", "AUPOS": "000010"}]),
    "VBRK": _t("VBRK", [{"VBELN": "0090000001", "BUKRS": "1000", "BELNR": "0900000001", "GJAHR": "2026"}]),
    "BSID": _t("BSID", [{"BUKRS": "1000", "BELNR": "0900000001", "GJAHR": "2026", "BUZEI": "001", "BUDAT": "20261110"}]),
}


def _views(con, names):
    out = {}
    for n in names:
        con.register(f"ev_{n.lower()}", TABLES[n])
        out[n] = f"ev_{n.lower()}"
    return out


def _edges(con, views):
    cols = "type, from_table, from_key, to_table, to_key, date"
    return {tuple(r) for r in con.execute(f"SELECT {cols} FROM ({docflow.edges_sql(views)})").fetchall()}


def test_edges_from_predecessor_fields():
    con = duckdb.connect()
    purchasing = _edges(con, _views(con, ["EBAN", "EKPO", "EKBE", "BSIK"]))
    assert purchasing == {
        ("requisition_to_order", "EBAN", "0010000001-00010", "EKPO", "4500000001-00010", None),
        ("order_to_goods_receipt", "EKPO", "4500000001-00010", "EKBE", "5000000001-2026-0001", "2026-11-01"),
        ("order_to_invoice_receipt", "EKPO", "4500000001-00010", "EKBE", "5100000001-2026-0001", "2026-11-05"),
        ("order_to_open_payable", "EKPO", "4500000001-00010", "BSIK", "1000-1900000001-2026-001", "2026-11-06"),
    }
    sales = _edges(con, _views(con, ["VBAP", "LIPS", "VBRP", "VBRK", "BSID"]))
    assert sales == {
        ("sales_item_to_delivery_item", "VBAP", "0000100001-000010", "LIPS", "0080000001-000010", None),
        ("delivery_item_to_billing_item", "LIPS", "0080000001-000010", "VBRP", "0090000001-000010", None),
        ("sales_item_to_billing_item", "VBAP", "0000100001-000010", "VBRP", "0090000001-000010", None),
        ("billing_to_open_receivable", "VBRK", "0090000001", "BSID", "1000-0900000001-2026-001", "2026-11-10"),
    }


def test_a_missing_table_drops_only_its_edges():
    con = duckdb.connect()
    got = _edges(con, _views(con, ["EBAN", "EKPO", "EKBE"]))     # BSIK was not read
    assert {e[0] for e in got} == {"requisition_to_order", "order_to_goods_receipt", "order_to_invoice_receipt"}
    assert docflow.edges_sql({"EKPO": "x"}) is None and docflow.edges_sql({}) is None


def test_chain_walks_both_ways_and_by_document_number():
    con = duckdb.connect()
    views = _views(con, list(TABLES))
    down = docflow.chain(con, views, "requisition", "0010000001-00010")
    assert [i["to"]["table"] for i in down][:1] == ["EKPO"]
    assert {i["to"]["table"] for i in down} == {"EKPO", "EKBE", "BSIK"}           # reaches payable through the order
    up = docflow.chain(con, views, "billing", "0090000001-000010")
    assert {i["from"]["table"] for i in up} >= {"LIPS", "VBAP"}                    # delivery and sales order behind it
    by_number = docflow.chain(con, views, "purchase_order", "4500000001")          # every item of the order
    assert {i["type"] for i in by_number} >= {"order_to_goods_receipt", "requisition_to_order"}
    assert docflow.chain(con, views, "purchase_order", "4500000002") == []         # no neighbour
    assert docflow.chain(con, views, "nonsense", "1") == []
    assert len(docflow.chain(con, views, "purchase_order", "4500000001", limit=2)) == 2
    assert docflow.chain(con, {}, "purchase_order", "4500000001") == []
    item = by_number[0]
    assert set(item) == {"from", "to", "type", "date"} and set(item["from"]) == {"table", "key"}
