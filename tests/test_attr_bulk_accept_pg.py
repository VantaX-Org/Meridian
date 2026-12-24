"""Bulk accept writes decision rows, linked to the batch's items (W6 spec 7.2). Needs MERIDIAN_TEST_DB_URL; the Parquet
artefact is an in-memory table."""
import uuid
from types import SimpleNamespace

import pyarrow as pa
import pyarrow.dataset as ds
from sqlalchemy import text

from api.services import attr_extraction as svc
from api.services import rule_gate
from tests import workflow_seed as seed
from tests.cutover_pg_support import PG, session

pytestmark = PG
MOD, TG = "material_master", "0000000100"


def _art(rows):
    full = [{"object_key": o, "target_kind": "characteristic", "target": TG, "target_name": "COLOUR", "value": v, "value_num": None,
             "unit": None, "source": "MAKT.MAKTX", "language": "E", "span_start": 0, "span_end": 3, "span_text": v.lower(),
             "method": "allowed_value", "confidence": 0.95, "outcome": "proposed", "existing_value": None} for o, v in rows]
    return pa.Table.from_pylist(full, schema=svc._artefact_schema())


def _open_row(s, tid, rid, obj, value):
    s.execute(text("""INSERT INTO attr_extractions (tenant_id, run_id, module, object_key, key_hash, target_kind, target, target_name,
                      value, method, confidence, outcome) VALUES (CAST(:t AS uuid), CAST(:r AS uuid), :m, :o,
                      ledger_key_hash(CAST(:t AS uuid), :m, :o), 'characteristic', :tg, 'COLOUR', :v, 'allowed_value', 0.95, 'review')"""),
              {"t": tid, "r": rid, "m": MOD, "o": obj, "tg": TG, "v": value})


def test_bulk_accept_writes_decision_rows_ledger_and_calibration(monkeypatch):
    eng = seed.engine()
    w = seed.seed_tenant(eng)
    rid = str(uuid.uuid4())
    with seed.tenant_conn(eng, w["tid"]) as c:
        c.execute(text("INSERT INTO attr_extraction_runs (id, tenant_id, version_id, module, status, object_key, sha256) "
                       "VALUES (:r, :t, :v, :m, 'done', 'attrs/x/proposals.parquet', 'abc')"),
                  {"r": rid, "t": w["tid"], "v": str(uuid.uuid4()), "m": MOD})
    table = _art([("M1", "RED"), ("M2", "BLUE"), ("M3", "RED")])
    real = ds.dataset
    monkeypatch.setattr(ds, "dataset", lambda *a, **k: real(table))
    monkeypatch.setattr(rule_gate, "require", lambda *a, **k: None)
    actor = SimpleNamespace(id=w["alice"], label="Alice")
    with session(eng, w["tid"]) as s:
        _open_row(s, w["tid"], rid, "M1", "RED")     # open row of the same value: updated
        _open_row(s, w["tid"], rid, "M2", "GREEN")   # an open sibling with another value: superseded
        out = svc.accept_bulk(s, w["tid"], rid, TG, "allowed_value", actor)
        assert out["accepted"] == 3 and out["decided"] == 3 and out["batch_id"]
        rows = s.execute(text("""SELECT object_key, value, status, decided_by_label, decided_by::text, decided_at IS NOT NULL, item_id::text
                                 FROM attr_extractions WHERE run_id = CAST(:r AS uuid) ORDER BY object_key, value"""), {"r": rid}).fetchall()
        assert [(r[0], r[1], r[2]) for r in rows] == [("M1", "RED", "accepted"), ("M2", "BLUE", "accepted"),
                                                       ("M2", "GREEN", "superseded"), ("M3", "RED", "accepted")]
        done = [r for r in rows if r[2] == "accepted"]
        assert all(r[3] == "Alice" and r[4] == w["alice"] and r[5] and r[6] for r in done)
        items = {str(i): k for i, k in s.execute(text("SELECT id, record_key FROM remediation_items WHERE batch_id = CAST(:b AS uuid)"),
                                                  {"b": out["batch_id"]}).fetchall()}
        assert {items[r[6]] for r in done} == {f"OBJEK={o}|ATINN={TG}|KLART=001" for o in ("M1", "M2", "M3")}
        s.commit()
        # a second bulk accept of the same pair accepts nothing
        again = svc.accept_bulk(s, w["tid"], rid, TG, "allowed_value", actor)
        assert again["accepted"] == 0 and again["batch_id"] is None
        s.commit()
        # approving the batch writes one ledger row per value
        with seed.tenant_conn(eng, w["tid"]) as c:
            c.execute(text("UPDATE remediation_batches SET status = 'approved', approved_by = CAST(:u AS uuid), approved_by_label = 'Bob', "
                           "approved_at = now() WHERE id = CAST(:b AS uuid)"), {"u": w["bob"], "b": out["batch_id"]})
        n = s.execute(text("SELECT count(*) FROM decision_ledger WHERE tenant_id = CAST(:t AS uuid) AND batch_id = CAST(:b AS uuid) "
                           "AND decision = 'accept'"), {"t": w["tid"], "b": out["batch_id"]}).scalar()
        assert n == 3
        [c] = svc.calibration(s, w["tid"], MOD)
        assert (c["target"], c["method"], c["decisions"], c["accepted"]) == (TG, "allowed_value", 3, 3)
        s.rollback()
