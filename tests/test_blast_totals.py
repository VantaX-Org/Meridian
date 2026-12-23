"""Lane C: open_document_totals built with DuckDB over evidence tables (faked: lane A's views are DuckDB tables here)."""
from __future__ import annotations

import json

import pytest

from api.services import blast
from tests import blast_fakes as bf

OPEN, CLOSED = "OPEN", "CLOSED"


@pytest.fixture(autouse=True)
def _views(monkeypatch):
    bf.install_views(monkeypatch)


def _rows(family: str, oid: str, ok: bool) -> dict[str, list[dict]]:
    """Per kind, the rows of one document that is open (ok) or closed, for object id ``oid``."""
    st = "" if ok else "C"
    s4 = family == "s4hana"
    return {
        "EKKO": [{"EBELN": oid, "LIFNR": oid, "BUKRS": "1000", "EKORG": "1000", "LOEKZ": "", "BSTYP": "F", "WAERS": "ZAR",
                  "BEDAT": "20260101"}],
        "EKPO": [{"EBELN": oid, "EBELP": "10", "MATNR": oid, "WERKS": "1000", "LOEKZ": "", "ELIKZ": "" if ok else "X",
                  "NETWR": "50"}],
        "EBAN": [{"BANFN": oid, "MATNR": oid, "WERKS": "1000", "LOEKZ": "", "EBAKZ": "" if ok else "X", "ERDAT": "20260101"}],
        "RBKP": [{"BELNR": oid, "GJAHR": "2026", "LIFNR": oid, "BUKRS": "1000", "RBSTAT": "3" if ok else "5",
                  "RMWWR": "70", "WAERS": "ZAR", "BUDAT": "20260101"}],
        "VBAK": [{"VBELN": oid, "KUNNR": oid, "VKORG": "1000", "ERDAT": "20260101"}],
        "VBAP": [{"VBELN": oid, "POSNR": "10", "MATNR": oid, "WERKS": "1000", "ABGRU": "", "NETWR": "30", "WAERK": "EUR",
                  **({"GBSTA": st} if s4 else {})}],
        **({} if s4 else {"VBUP": [{"VBELN": oid, "POSNR": "10", "GBSTA": st}]}),
        "LIKP": [{"VBELN": oid, "KUNNR": oid, "WADAT_IST": "" if ok else "20260102", "ERDAT": "20260101"}],
        "LIPS": [{"VBELN": oid, "POSNR": "10", "MATNR": oid, "WERKS": "1000"}],
        "VBRK": [{"VBELN": oid, "KUNAG": oid, "VKORG": "1000", "RFBSK": "A" if ok else "C", "FKSTO": "", "NETWR": "20",
                  "WAERK": "ZAR", "FKDAT": "20260101"}],
        "AUFK": [{"AUFNR": oid, "WERKS": "1000", "LOEKZ": "", "IDAT2": "" if ok else "20260103", "ERDAT": "20260101"}],
        "AFKO": [{"AUFNR": oid, "PLNBEZ": oid}],
        "MARD": [{"MATNR": oid, "WERKS": "1000", "LGORT": "0001", "LABST": "5" if ok else "0", "INSME": "0", "SPEME": "0"}],
        "MBEW": [{"MATNR": oid, "BWKEY": "1000", "BWTAR": "", "LBKUM": "4" if ok else "0", "SALK3": "99"}],
        "T001K": [{"BWKEY": "1000", "BUKRS": "1000"}], "T001": [{"BUKRS": "1000", "WAERS": "ZAR"}],
    }


def _merge(*dicts):
    out: dict[str, list[dict]] = {}
    for d in dicts:
        for t, rows in d.items():
            out.setdefault(t, []).extend(rows)
    return out


@pytest.mark.parametrize("family", ["ecc", "s4hana"])
def test_open_conditions_per_kind(family):
    con, views = bf.evidence_con(family, _merge(_rows(family, OPEN, True), _rows(family, CLOSED, False)))
    fs = bf.FakeSession()
    res = blast.build(con, fs, bf.run(family))
    got = {(r["o"], r["k"]): set() for r in fs.inserted}
    for r in fs.inserted:
        got[(r["o"], r["k"])].add(r["id"])
    # one open and one closed document per kind: only the open one is counted
    for (obj, kind), ids in got.items():
        assert ids == {OPEN}, (family, obj, kind, ids)
    kinds = {k for _, k in got}
    assert kinds >= {"po_open_item", "pr_open_item", "invoice_in_process", "so_open_item", "delivery_open",
                     "billing_not_posted", "prod_order_open", "stock", "stock_value"}
    assert all(v["status"] == "ok" for v in res.values())


def test_a_kind_whose_table_was_not_read_is_not_written(monkeypatch):
    con, views = bf.evidence_con("ecc", _rows("ecc", OPEN, True))
    fs = bf.FakeSession()
    bf.install_views(monkeypatch, skip=("BSIK",))
    res = blast.build(con, fs, bf.run("ecc"))
    assert res["vendor/ap_open_item"]["status"] == "not_read" and res["vendor/ap_open_item"]["rows"] == 0
    assert not [r for r in fs.inserted if r["k"] == "ap_open_item"]


def _bsik(**kw):
    base = {"LIFNR": "V1", "BUKRS": "1000", "BELNR": "1", "GJAHR": "2026", "WRBTR": "100", "SHKZG": "H", "WAERS": "ZAR",
            "BUDAT": "20260101", "ZFBDT": "20260101", "ZBD1T": "", "ZBD2T": "", "ZBD3T": "", "ZLSPR": ""}
    return {**base, **kw}


def _ap(rows):
    con, _ = bf.evidence_con("ecc", {"BSIK": rows})
    fs = bf.FakeSession()
    blast.build(con, fs, bf.run("ecc"))
    return {(r["o"], r["k"], r["id"], r["g"]): r for r in fs.inserted if r["k"] == "ap_open_item"}


def test_amounts_per_currency_signed_never_summed():
    rows = _ap([_bsik(BELNR="1", WRBTR="100", SHKZG="H"), _bsik(BELNR="2", WRBTR="30", SHKZG="S"),
                _bsik(BELNR="3", WRBTR="40", WAERS="EUR"), _bsik(BELNR="4", WRBTR="999", WAERS="")])
    r = rows[("vendor", "ap_open_item", "V1", "BUKRS=1000")]
    assert json.loads(r["bc"]) == {"EUR": 40.0, "ZAR": 70.0}  # credit +100, debit -30; EUR apart; blank currency left out
    assert r["dc"] == 4 and r["rc"] == 4  # the blank-currency document is counted, its amount is not


def test_due_date_uses_the_last_filled_days_field():
    for days, expect in (({"ZBD1T": "10"}, "2026-01-11"), ({"ZBD1T": "10", "ZBD2T": "20"}, "2026-01-21"),
                         ({"ZBD1T": "10", "ZBD2T": "20", "ZBD3T": "30"}, "2026-01-31"), ({}, "2026-01-01")):
        r = _ap([_bsik(**days)])[("vendor", "ap_open_item", "V1", "BUKRS=1000")]
        assert r["xd"].isoformat() == expect, days


def test_payment_blocked_items_do_not_set_the_next_due_date():
    r = _ap([_bsik(BELNR="1", ZLSPR="A", ZBD1T="1"), _bsik(BELNR="2", ZBD1T="40")])[("vendor", "ap_open_item", "V1", "BUKRS=1000")]
    assert r["xd"].isoformat() == "2026-02-10" and json.loads(r["f"])["payment_blocked"] == 1
    r = _ap([_bsik(ZLSPR="A")])[("vendor", "ap_open_item", "V1", "BUKRS=1000")]
    assert r["xd"] is None
