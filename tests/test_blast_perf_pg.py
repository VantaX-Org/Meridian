"""Lane C: an assessment of 5000 records on a real database stays one pass over open_document_totals (no per-record
queries) and finishes well inside a request's time. Lane A's evidence functions are faked (tests/blast_seed.py)."""
from __future__ import annotations

import json
import os
import time

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from api.services import blast
from tests import blast_seed as bs
from tests import workflow_seed as seed

pytestmark = pytest.mark.skipif(not os.getenv("MERIDIAN_TEST_DB_URL"), reason="requires MERIDIAN_TEST_DB_URL")

N, WITH_DOCS = 5000, 500


@pytest.fixture
def world(monkeypatch):
    eng = seed.engine()
    w = seed.seed_tenant(eng)
    ev = bs.evidence(eng, w)
    bs.fake_evidence(monkeypatch, ev, w["tid"])
    rows = [{"t": w["tid"], "s": ev["system_id"], "r": ev["run_id"], "i": f"V{i}", "d": 2, "b": json.dumps({"ZAR": 10.0})}
            for i in range(WITH_DOCS)]
    with seed.tenant_conn(eng, w["tid"]) as c:
        c.execute(text(
            "INSERT INTO open_document_totals (tenant_id, system_id, evidence_run_id, object, kind, object_id, org_key, "
            "doc_count, row_count, by_currency, flags) VALUES (:t, :s, :r, 'vendor', 'ap_open_item', :i, 'BUKRS=1000', "
            ":d, :d, CAST(:b AS jsonb), '{}'::jsonb)"), rows)
    yield eng, w, ev
    bs.cleanup(eng, w)
    eng.dispose()


def test_five_thousand_records_one_assessment(world):
    eng, w, ev = world
    changes = [{"module": "accounts_payable", "record_key": f"LIFNR=V{i}", "role": "survivor" if i % 2 == 0 else "merged",
                "system_id": ev["system_id"]} for i in range(N)]
    with Session(eng) as s:
        s.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": w["tid"]})
        queries = []
        from sqlalchemy import event
        event.listen(eng, "before_cursor_execute", lambda *a: queries.append(a[2]))
        t0 = time.monotonic()
        a = blast.assess(s, w["tid"], "merge", "perf-1", changes, content_sha256=blast.sha256_of(changes))
        took = time.monotonic() - t0
        s.commit()
    assert a["records"] == N and a["level"] == "second_approver"
    assert sum(int(r["documents"] or 0) for r in a["risks"]) == 2 * (WITH_DOCS // 2)  # the rule fires on the merged records only: half of them, two documents each
    assert took < 30, took
    # totals are read per object in one statement, not per record: a few dozen statements, never thousands
    assert len(queries) < 60, len(queries)
