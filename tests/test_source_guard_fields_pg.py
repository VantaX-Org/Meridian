"""Field detail in the source edit guard against real Postgres (docs/phase2/W6-closeout-spec.md section 3.8).

As tests/test_source_guard_pg.py: Postgres is real; the sealed snapshot read and the CDHDR/CDPOS tables are in-memory
Arrow tables under real DuckDB."""
from __future__ import annotations

import os
from datetime import datetime, timezone

import pyarrow as pa
import pytest
from sqlalchemy import text

from api.config import settings
from tests import test_replay_support as sup
from tests.test_source_guard_pg import DECIDED, MATNR, _doc, _run, _tables

pytestmark = pytest.mark.skipif(not os.getenv("MERIDIAN_TEST_DB_URL"), reason="requires MERIDIAN_TEST_DB_URL")

TABKEY = "800" + MATNR


def _cdpos(*rows):
    """rows: (TABNAME, TABKEY, FNAME, CHNGIND), all under change document 0000000001 of MATNR."""
    names = ("OBJECTCLAS", "OBJECTID", "CHANGENR", "TABNAME", "TABKEY", "FNAME", "CHNGIND")
    data = [("MATERIAL", MATNR, "0000000001", *r) for r in rows]
    return pa.table({n: [d[i] for d in data] for i, n in enumerate(names)})


def _scenario(eng, tid, monkeypatch, tables, *, meta=None):
    monkeypatch.setattr(settings, "source_guard_fields", True)
    base = sup.version(eng, tid, {"system_id": "S1"})
    vid = sup.version(eng, tid, {"system_id": "S1", "sap_utc_offset_seconds": 0, **(meta or {})})
    with eng.begin() as c:
        sup.as_tenant(c, tid)
        c.execute(text("INSERT INTO extraction_changes (tenant_id, version_id, table_name, mode, rows_total) "
                       "VALUES (:t, :v, 'MARA', 'full', 10)"), {"t": tid, "v": vid})
    sup.fake_snapshot(monkeypatch, tables, mode="delta", baseline=base)
    return vid


def _decide(eng, tid, field_set):
    sup.decision(eng, tid, key=f"MATNR={MATNR}", scope="S1", decided_at=DECIDED)
    with eng.begin() as c:  # the ledger is append-only: write the rule's fields on the standing decision's row
        sup.as_tenant(c, tid)
        c.execute(text("ALTER TABLE decision_ledger DISABLE TRIGGER USER"))
        c.execute(text("UPDATE decision_ledger SET field_set = CAST(:f AS text[]) WHERE tenant_id = :t"),
                  {"f": "{" + ",".join(field_set) + "}", "t": tid})
        c.execute(text("ALTER TABLE decision_ledger ENABLE TRIGGER USER"))


def _review(eng, tid):
    with eng.begin() as c:
        sup.as_tenant(c, tid)
        return dict(c.execute(text("SELECT changed_fields, judged_field_changed, status FROM decision_reviews "
                                   "WHERE tenant_id = :t"), {"t": tid}).mappings().one())


def _runrow(eng, tid):
    with eng.begin() as c:
        sup.as_tenant(c, tid)
        return dict(c.execute(text("SELECT field_detail, flagged_judged FROM source_guard_runs WHERE tenant_id = :t"),
                              {"t": tid}).mappings().one())


@pytest.fixture
def eng():
    return sup.owner_engine()


def test_cdpos_gives_fields_and_the_judged_flag(eng, monkeypatch):
    tid = sup.tenant(eng)
    tables = {**_tables(docs=[_doc()]),
              ("changedocs", "CDPOS"): _cdpos(("MARA", TABKEY, "MTART", "U"), ("MAKT", TABKEY + "E", "MAKTX", "U"),
                                              ("MARA", "800000000000000000999", "MATKL", "U"))}
    vid = _scenario(eng, tid, monkeypatch, tables)
    _decide(eng, tid, ["MARA.MTART", "MARA.MATNR"])
    out = _run(eng, tid, vid)
    assert out["field_detail"] == "full" and out["flagged_judged"] == 1
    r = _review(eng, tid)
    assert r["changed_fields"] == ["MAKT.MAKTX", "MARA.MTART"] and r["judged_field_changed"] is True
    assert _runrow(eng, tid) == {"field_detail": "full", "flagged_judged": 1}


def test_judged_field_not_changed_is_false(eng, monkeypatch):
    tid = sup.tenant(eng)
    tables = {**_tables(docs=[_doc()]), ("changedocs", "CDPOS"): _cdpos(("MARA", TABKEY, "MATKL", "U"))}
    vid = _scenario(eng, tid, monkeypatch, tables)
    _decide(eng, tid, ["MARA.MTART"])
    _run(eng, tid, vid)
    assert _review(eng, tid)["judged_field_changed"] is False and _runrow(eng, tid)["flagged_judged"] == 0


def test_without_cdpos_the_review_is_as_in_wave_1(eng, monkeypatch):
    tid = sup.tenant(eng)
    vid = _scenario(eng, tid, monkeypatch, _tables(docs=[_doc()]))
    _decide(eng, tid, ["MARA.MTART"])
    out = _run(eng, tid, vid)
    r = _review(eng, tid)
    assert out["status"] == "done" and r["changed_fields"] == [] and r["judged_field_changed"] is None
    assert _runrow(eng, tid)["field_detail"] == "none"


def test_flag_off_ignores_a_sealed_cdpos(eng, monkeypatch):
    tid = sup.tenant(eng)
    tables = {**_tables(docs=[_doc()]), ("changedocs", "CDPOS"): _cdpos(("MARA", TABKEY, "MTART", "U"))}
    vid = _scenario(eng, tid, monkeypatch, tables)
    monkeypatch.setattr(settings, "source_guard_fields", False)
    _decide(eng, tid, ["MARA.MTART"])
    _run(eng, tid, vid)
    r = _review(eng, tid)
    assert r["changed_fields"] == [] and r["judged_field_changed"] is None and _runrow(eng, tid)["field_detail"] == "none"


def test_a_partial_read_is_reported_as_partial(eng, monkeypatch):
    tid = sup.tenant(eng)
    tables = {**_tables(docs=[_doc()]), ("changedocs", "CDPOS"): _cdpos(("MARA", TABKEY, "MTART", "U"))}
    vid = _scenario(eng, tid, monkeypatch, tables, meta={"delta": {"cdpos_partial": True}})
    _decide(eng, tid, ["MARA.MTART"])
    out = _run(eng, tid, vid)
    assert out["field_detail"] == "partial" and _runrow(eng, tid)["field_detail"] == "partial"


def test_a_second_run_opens_nothing_new(eng, monkeypatch):
    tid = sup.tenant(eng)
    tables = {**_tables(docs=[_doc()]), ("changedocs", "CDPOS"): _cdpos(("MARA", TABKEY, "MTART", "U"))}
    vid = _scenario(eng, tid, monkeypatch, tables)
    _decide(eng, tid, ["MARA.MTART"])
    _run(eng, tid, vid)
    first = _review(eng, tid)
    _run(eng, tid, vid)
    assert _review(eng, tid) == first  # still exactly one review, unchanged (.one() would raise on two)
