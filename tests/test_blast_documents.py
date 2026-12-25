"""Lane C: the document list behind a total (bounded DuckDB read) matches the total; exposure items trace to documents."""
from __future__ import annotations

import json

import pytest

from api.services import blast, proven_cost
from tests import blast_fakes as bf


def _bsik(i: int, cur="ZAR", amt="10", shk="H", vendor="V1"):
    return {"LIFNR": vendor, "BUKRS": "1000", "BELNR": f"{i:05d}", "GJAHR": "2026", "WRBTR": amt, "SHKZG": shk, "WAERS": cur,
            "BUDAT": "20260101", "ZFBDT": "20260101", "ZBD1T": "5"}


@pytest.fixture
def evidence(monkeypatch):
    rows = [_bsik(i, "ZAR" if i % 3 else "EUR", str(i + 1), "H" if i % 4 else "S") for i in range(120)]
    con, views = bf.evidence_con("ecc", {"BSIK": rows + [_bsik(1, vendor="V2")]})
    bf.install_views(monkeypatch)
    bf.patch_evidence(monkeypatch, views)
    monkeypatch.setattr(blast, "purged", lambda s, t, r: False)
    import contextlib

    from api.services import columnar
    # the API process opens its own; the fake views live here
    monkeypatch.setattr(columnar, "connect", lambda *a, **k: contextlib.nullcontext(con))
    return con, views


def test_list_is_bounded_and_matches_total(evidence, monkeypatch):
    con, _ = evidence
    fs = bf.FakeSession()
    blast.build(con, fs, bf.run("ecc"))
    total = next(r for r in fs.inserted if r["k"] == "ap_open_item" and r["id"] == "V1")
    seen, after, pages = [], None, 0
    while True:
        page = blast.documents(fs, bf.TID, bf.SID, "vendor", "V1", "ap_open_item", org_key="BUKRS=1000", limit=50, after=after)
        assert len(page["items"]) <= 50
        seen += page["items"]
        pages += 1
        after = page["next"]
        if not after:
            break
    assert pages == 3 and len({(d["doc_key"], d["currency"]) for d in seen}) == len(seen) == 120
    by_cur: dict[str, float] = {}
    for d in seen:
        by_cur[d["currency"]] = round(by_cur.get(d["currency"], 0) + d["amount"], 2)
    assert by_cur == json.loads(total["bc"]) and total["dc"] == 120
    with pytest.raises(ValueError):
        blast.documents(fs, bf.TID, bf.SID, "vendor", "V1", "ap_open_item", limit=201)


def test_a_purged_snapshot_is_410_and_no_evidence_is_404(evidence, monkeypatch):
    monkeypatch.setattr(blast, "purged", lambda s, t, r: True)
    with pytest.raises(blast.EvidenceError) as e:
        blast.documents(bf.FakeSession(), bf.TID, bf.SID, "vendor", "V1", "ap_open_item")
    assert e.value.status == 410
    from api.services import process_evidence as pe
    monkeypatch.setattr(pe, "current", lambda *a: None)
    with pytest.raises(blast.EvidenceError) as e:
        blast.documents(bf.FakeSession(), bf.TID, bf.SID, "vendor", "V1", "ap_open_item")
    assert e.value.status == 404


def test_exposure_items_sum_to_the_stored_amount_per_currency(evidence):
    import pyarrow as pa

    con, _ = evidence
    fs = bf.FakeSession()
    blast.build(con, fs, bf.run("ecc"))
    stored = json.loads(next(r for r in fs.inserted if r["id"] == "V1" and r["k"] == "ap_open_item")["bc"])
    failing = pa.table({"check_id": ["AP_001", "AP_002"], "object_id": ["V1", "V1"]})
    items = proven_cost.exposure_items(con, fs, bf.run("ecc"), "exposure_open_payables", failing, limit=1000)
    assert len(items) == 120 and all(i["master_key"] == "LIFNR=V1" and i["check_ids"] == ["AP_001", "AP_002"] for i in items)
    by_cur: dict[str, float] = {}
    for i in items:
        by_cur[i["currency"]] = round(by_cur.get(i["currency"], 0) + i["amount"], 2)
    assert by_cur == stored
    # V2 has no failing record: none of its documents is listed
    assert all("V2" not in i["master_key"] for i in items)
