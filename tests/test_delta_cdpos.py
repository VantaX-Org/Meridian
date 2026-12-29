"""The CDPOS read of the delta extraction (docs/phase2/W6-closeout-spec.md section 3.2)."""
from __future__ import annotations

import pandas as pd
import pytest

from api.config import settings
from api.services.connectivity_manager import ConnectivityManager, DeltaRequest
from sap.ddic import Dictionary, Field, Table


def _table(name, fields, keys):
    return Table(name=name, description="", fields={f: Field(name, f, False, "CHAR", 10) for f in fields}, keys=keys)


CDHDR = _table("CDHDR", ["OBJECTCLAS", "OBJECTID", "CHANGENR", "USERNAME", "UDATE", "UTIME", "TCODE", "CHANGE_IND"],
               ("OBJECTCLAS", "OBJECTID", "CHANGENR"))
CDPOS_ALL = ["OBJECTCLAS", "OBJECTID", "CHANGENR", "TABNAME", "TABKEY", "FNAME", "CHNGIND", "VALUE_OLD", "VALUE_NEW"]
CDPOS = _table("CDPOS", CDPOS_ALL, ("OBJECTCLAS", "OBJECTID", "CHANGENR", "TABNAME", "TABKEY", "FNAME", "CHNGIND"))
MARA = _table("MARA", ["MATNR"], ("MATNR",))


class Plan:
    fields: set = set()


class Conn:
    def __init__(self, cdpos_rows=1, fail=False):
        self.reads: list[tuple] = []
        self.rows, self.fail = cdpos_rows, fail

    def read_table_full(self, name, cols, keys, where=None, max_rows=0, **_):
        self.reads.append((name, list(cols), where, max_rows))
        if name == "CDHDR":
            return pd.DataFrame({"OBJECTCLAS": ["MATERIAL", "MATERIAL", "DEBI"], "OBJECTID": ["1", "2", "9"],
                                 **{c: ["x"] * 3 for c in cols if c not in ("OBJECTCLAS", "OBJECTID")}})
        if self.fail:
            raise RuntimeError("not authorised")
        n = min(self.rows, max_rows or self.rows)
        return pd.DataFrame({c: ["MATERIAL"] * n if c == "OBJECTCLAS" else ["1"] * n for c in cols})


def _run(conn, monkeypatch, flag=True, cap=200_000, dd=None):
    monkeypatch.setattr(settings, "source_guard_fields", flag)
    monkeypatch.setattr(settings, "source_guard_cdpos_max_rows", cap)
    d = dd or Dictionary(release="t", tables={"CDHDR": CDHDR, "CDPOS": CDPOS, "MARA": MARA})
    req = DeltaRequest("20261201", lambda t, cols: None)
    ConnectivityManager._delta_keys(conn, d, {"MARA": Plan()}, req, [])
    return req


def test_asks_only_for_named_fields_and_returned_objects(monkeypatch):
    conn = Conn()
    req = _run(conn, monkeypatch)
    reads = [r for r in conn.reads if r[0] == "CDPOS"]
    assert len(reads) == 2  # one read per class CDHDR returned
    for _, cols, _, _ in reads:
        assert cols == ["OBJECTCLAS", "OBJECTID", "CHANGENR", "TABNAME", "TABKEY", "FNAME", "CHNGIND"]
    wheres = sorted(r[2] for r in reads)
    # only the objects CDHDR returned, class first so the read hits the key prefix
    assert wheres[0].startswith("OBJECTCLAS = 'DEBI' AND OBJECTID IN ('9')")
    assert wheres[1].startswith("OBJECTCLAS = 'MATERIAL' AND OBJECTID IN ('1','2')")
    assert len(req.cdpos) == 1 and req.cdpos_state == {"partial": False}


def test_stops_at_the_cap_and_says_partial(monkeypatch):
    conn = Conn(cdpos_rows=50)
    req = _run(conn, monkeypatch, cap=10)
    assert len(req.cdpos[0]) == 10 and req.cdpos_state["partial"] is True
    assert len([r for r in conn.reads if r[0] == "CDPOS"]) == 1  # the second class is not asked once the cap is met
    assert all(r[3] <= 10 for r in conn.reads if r[0] == "CDPOS")


def test_not_made_when_the_flag_is_off(monkeypatch):
    conn = Conn()
    req = _run(conn, monkeypatch, flag=False)
    assert not [r for r in conn.reads if r[0] == "CDPOS"] and req.cdpos == [] and req.cdpos_state == {}


def test_a_failed_read_does_not_fail_the_extraction(monkeypatch):
    req = _run(Conn(fail=True), monkeypatch)
    assert req.cdpos == [] and len(req.changedocs) == 1  # CDHDR is still kept


def test_dictionary_without_cdpos_reads_nothing(monkeypatch):
    conn = Conn()
    req = _run(conn, monkeypatch, dd=Dictionary(release="t", tables={"CDHDR": CDHDR, "MARA": MARA}))
    assert not [r for r in conn.reads if r[0] == "CDPOS"] and req.cdpos == []


@pytest.mark.parametrize("name", ["CDPOS"])
def test_cdpos_is_a_changedocs_object(name):
    """The snapshot backfill files CDPOS beside CDHDR as kind changedocs."""
    import inspect
    from api.services import snapshot_store
    assert '("CDHDR", "CDPOS")' in inspect.getsource(snapshot_store)
