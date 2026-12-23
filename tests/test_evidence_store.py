"""What is changed before an evidence table is stored (docs/phase2/W3-process-spec.md section 5.3). No database."""
import hashlib
import hmac
import time

import pandas as pd
import pytest

from api.services import suppression
from api.services.process_evidence.store import EvidenceStore
from checks.base import MASKED
from sap.ddic import get_dictionary

ECC = get_dictionary("ecc6")
TENANT = "11111111-1111-1111-1111-111111111111"


def _cdpos(rows):
    return pd.DataFrame([{"CDPOS.OBJECTCLAS": c, "CDPOS.OBJECTID": o, "CDPOS.CHANGENR": "1", "CDPOS.TABNAME": t,
                          "CDPOS.FNAME": f, "CDPOS.VALUE_OLD": old, "CDPOS.VALUE_NEW": new}
                         for c, o, t, f, old, new in rows])


def _store(**kw):
    return EvidenceStore(TENANT, ECC, values_mode=kw.pop("values_mode", "masked"), **kw)


def test_sensitive_values_are_masked_and_others_kept():
    df = _cdpos([("DEBI", "0000100001", "KNA1", "STCD1", "old-tax", "new-tax"),       # tax number: sensitive
                 ("DEBI", "0000100001", "KNA1", "KTOKD", "Old Name", "New Name"),
                 ("MATERIAL", "000000000000001", "MARA", "MTART", "FERT", "ROH")])
    out = _store().transform_frame("CDPOS", df)
    assert list(out["CDPOS.VALUE_OLD"]) == [MASKED, "Old Name", "FERT"]
    assert list(out["CDPOS.VALUE_NEW"]) == [MASKED, "New Name", "ROH"]
    assert "old-tax" not in out.to_csv() and "new-tax" not in out.to_csv()
    assert df["CDPOS.VALUE_OLD"][0] == "old-tax", "the input frame is not changed in place"


def test_values_off_masks_everything():
    out = _store(values_mode="off").transform_frame("CDPOS", _cdpos([("DEBI", "1", "KNA1", "NAME1", "a", "b")]))
    assert out["CDPOS.VALUE_OLD"].tolist() == [MASKED] and out["CDPOS.VALUE_NEW"].tolist() == [MASKED]


def test_no_field_name_means_no_value_kept():
    df = _cdpos([("DEBI", "1", "KNA1", "NAME1", "a", "b")]).drop(columns=["CDPOS.FNAME"])
    assert _store().transform_frame("CDPOS", df)["CDPOS.VALUE_NEW"].tolist() == [MASKED]


def test_derived_key_columns_follow_the_class():
    df = pd.DataFrame({"CDHDR.OBJECTCLAS": ["MATERIAL", "DEBI", "KRED", "EINKBELEG"],
                       "CDHDR.OBJECTID": ["000000000000012345 ", "0000100001", "0000200001", "4500000001"]})
    out = _store().transform_frame("CDHDR", df)
    assert out["CDHDR.MATNR"].tolist() == ["000000000000012345", "", "", ""]
    assert out["CDHDR.KUNNR"].tolist() == ["", "0000100001", "", ""]
    assert out["CDHDR.LIFNR"].tolist() == ["", "", "0000200001", ""]
    assert "KUNNR" not in df.columns.str.split(".").str[-1].tolist()
    # CDPOS gets the same three
    cp = _store().transform_frame("CDPOS", _cdpos([("DEBI", "0000100001", "KNA1", "NAME1", "a", "b")]))
    assert cp["CDPOS.KUNNR"].tolist() == ["0000100001"]


def _suppress(field, value):
    base = hmac.new(b"secret", f"suppress:{TENANT}:".encode(), hashlib.sha256)
    h = base.copy()
    h.update(f"{field}={value}".encode())
    entry = {"base": base, "groups": {(field,): {h.digest(): h.hexdigest()}}}
    suppression._cache[TENANT] = (time.monotonic() + 1000, entry)


def test_erasure_hides_change_documents(monkeypatch):
    """The existing filter, with no change to its code, now drops an erased customer's change documents."""
    _suppress("KUNNR", "0000100001")
    try:
        s = _store()
        hdr = s.transform_frame("CDHDR", pd.DataFrame({"CDHDR.OBJECTCLAS": ["DEBI", "DEBI", "MATERIAL"],
                                                       "CDHDR.OBJECTID": ["0000100001", "0000100002", "000000000000001"]}))
        kept, dropped = suppression.filter_frame(TENANT, hdr)
        assert kept["CDHDR.OBJECTID"].tolist() == ["0000100002", "000000000000001"] and sum(dropped.values()) == 1
        pos = s.transform_frame("CDPOS", _cdpos([("DEBI", "0000100001", "KNA1", "NAME1", "a", "b"),
                                                 ("DEBI", "0000100002", "KNA1", "NAME1", "c", "d")]))
        kept, _ = suppression.filter_frame(TENANT, pos)
        assert kept["CDPOS.OBJECTID"].tolist() == ["0000100002"]
        # without the derived column the filter finds nothing, which is why it is added
        raw = _cdpos([("DEBI", "0000100001", "KNA1", "NAME1", "a", "b")])
        assert len(suppression.filter_frame(TENANT, raw)[0]) == 1
    finally:
        suppression._cache.pop(TENANT, None)


def _pages(n_pages, rows):
    for p in range(n_pages):
        yield _cdpos([("DEBI", f"{p:04d}{i:06d}", "KNA1", "NAME1", "a", "b") for i in range(rows)])


def test_cdpos_cap_stops_and_reports_partial():
    s, entry = _store(cdpos_cap=250), {"table": "CDPOS", "status": "running", "rows": 0}
    pages = list(s.prepare("CDPOS", _pages(10, 100), entry))
    assert sum(len(p) for p in pages) == 250 and len(pages) == 3
    v = s.verdicts["CDPOS"]
    assert v["status"] == "partial" and v["rows"] == 250 and "MERIDIAN_EVIDENCE_MAX_CDPOS_ROWS" in v["reason"]
    assert entry["evidence"] == v and entry["complete"] is False and entry["status"] == "live"
    # a cap exactly at a page boundary stops without reading the next page
    s2 = _store(cdpos_cap=200)
    assert sum(len(p) for p in s2.prepare("CDPOS", _pages(5, 100), {"rows": 0})) == 200
    # a whole frame over the cap is cut the same way
    s3, e3 = _store(cdpos_cap=10), {}
    out = s3.prepare("CDPOS", _cdpos([("DEBI", str(i), "KNA1", "NAME1", "a", "b") for i in range(30)]), e3)
    assert len(out) == 10 and s3.verdicts["CDPOS"]["status"] == "partial"
    # under the cap nothing is reported
    s4 = _store(cdpos_cap=1000)
    assert sum(len(p) for p in s4.prepare("CDPOS", _pages(2, 10), {"rows": 0})) == 20 and not s4.verdicts


def test_a_table_over_the_cell_limit_is_refused_not_stored():
    s, entry = _store(cells_limit=500), {"table": "BSIK", "status": "running"}
    df = pd.DataFrame({"BSIK.A": ["x"] * 300, "BSIK.B": ["y"] * 300})
    assert s.prepare("BSIK", df, entry) is None and s.refused("BSIK")
    assert entry["status"] == "not_read" and entry["evidence"]["status"] == "not_read"
    s2, e2 = _store(cells_limit=500), {"table": "MARD"}
    assert len(list(s2.prepare("MARD", (df.iloc[:100] for _ in range(5)), e2))) == 2   # 400 cells fit, 600 do not
    assert s2.refused("MARD") and e2["status"] == "not_read"


def test_memory_stays_bounded_while_storing_pages():
    """Masking and capping are per page: 10 million CDPOS rows stream through without growing the process (spec 16,
    scaled to 1/100 so CI stays quick: 100,000 rows in 50 pages)."""
    import resource

    s = _store(cdpos_cap=0)
    before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    n = 0
    for page in s.prepare("CDPOS", _pages(50, 2000), {"rows": 0}):
        n += len(page)
    grew = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - before
    assert n == 100_000 and grew < 300 * 1024 * 1024


def test_sensitive_values_are_never_stored(monkeypatch):
    """Through the page writer run_extraction uses: the bytes that would be uploaded hold the mask, not the value."""
    import io

    from workers.tasks.run_extraction import write_chunks

    suppression._cache[TENANT] = (time.monotonic() + 1000, None)   # no suppression list
    try:
        rows = [("DEBI", "0000100001", "KNA1", "STCD1", "SECRET-TAX-OLD", "SECRET-TAX-NEW"),
                ("DEBI", "0000100001", "KNA1", "KTOKD", "KUNA", "KUNB")]
        for mode, kept in (("masked", True), ("off", False)):
            s = _store(values_mode=mode)
            data = write_chunks(TENANT, s.prepare("CDPOS", iter([_cdpos(rows)]), {"rows": 0}))
            out = pd.read_parquet(io.BytesIO(data))
            assert b"SECRET-TAX" not in data
            assert out["CDPOS.VALUE_OLD"].tolist() == ([MASKED, "KUNA"] if kept else [MASKED, MASKED])
    finally:
        suppression._cache.pop(TENANT, None)
