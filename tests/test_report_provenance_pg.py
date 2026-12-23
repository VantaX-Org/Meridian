"""A stored run report carries what it was built from (docs/phase2 section 9.1): the sealed snapshot's digest, the
ledger position and the rule set. A report with no run, or a run with nothing sealed, is stamped with nothing and
is still stored."""
from __future__ import annotations

import os

import pytest
from sqlalchemy import text

from tests import test_replay_support as sup

pytestmark = pytest.mark.skipif(not os.getenv("MERIDIAN_TEST_DB_URL"), reason="requires MERIDIAN_TEST_DB_URL")


def _stamp(eng, tid, file_id):
    with eng.begin() as c:
        sup.as_tenant(c, tid)
        return tuple(c.execute(text("SELECT manifest_sha256, ledger_seq, rule_set FROM report_files WHERE id = :i"),
                               {"i": file_id}).one())


def test_stored_report_file_is_stamped(monkeypatch):
    from api.services import ledger, report_history as rh
    sup.fake_object_store(monkeypatch)
    eng = sup.owner_engine()
    tid = sup.tenant(eng)
    vid = sup.version(eng, tid, {"rule_set": "rs-42"})
    sup.fake_snapshot(monkeypatch, {}, manifest_sha256="ab" * 32)
    sup.decision(eng, tid, key="MATNR=1", scope="upload")
    with sup.session(eng, tid) as s:
        head = int(ledger.head(s, tid)["last_seq"])
        f = rh.store_report_file(s, tid, kind="board", data=b"%PDF run", file_name="board.pdf", version_id=vid)
        no_run = rh.store_report_file(s, tid, kind="board", data=b"%PDF none", file_name="b2.pdf")
        s.commit()
    assert head >= 1
    assert _stamp(eng, tid, f) == ("ab" * 32, head, "rs-42")
    assert _stamp(eng, tid, no_run) == (None, None, None)


def test_a_run_with_nothing_sealed_is_stamped_with_what_exists(monkeypatch):
    from api.services import report_history as rh, snapshot_store
    sup.fake_object_store(monkeypatch)
    eng = sup.owner_engine()
    tid = sup.tenant(eng)
    vid = sup.version(eng, tid, {"rule_set": "rs-1"})
    monkeypatch.setattr(snapshot_store, "manifest", lambda s, t, v: None)
    with sup.session(eng, tid) as s:
        f = rh.store_report_file(s, tid, kind="board", data=b"%PDF x", file_name="x.pdf", version_id=vid)
        s.commit()
    stamp = _stamp(eng, tid, f)
    assert stamp[0] is None and stamp[2] == "rs-1"          # no manifest; the rule set is still known
