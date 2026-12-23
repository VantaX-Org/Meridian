"""Seed for the lane C database tests: a system with an evidence run and open_document_totals rows. Lane A's
process_evidence (current, coverage, is_stale) is faked; everything else is the real code on a real database."""
from __future__ import annotations

import json
import uuid
from datetime import date

from sqlalchemy import text

from tests import workflow_seed as seed


def evidence(eng, w: dict, system_type: str = "ecc", covered: tuple[str, ...] | None = None) -> dict:
    """A system and a finished evidence run. ``covered``: tables with coverage ok (default: all the catalogue needs)."""
    from api.services import blast

    sid, rid = str(uuid.uuid4()), str(uuid.uuid4())
    with seed.tenant_conn(eng, w["tid"]) as c:
        c.execute(text("INSERT INTO sap_systems (id, tenant_id, name, system_type) VALUES (:s, :t, 'ERP', :y)"),
                  {"s": sid, "t": w["tid"], "y": system_type})
        c.execute(text("INSERT INTO process_evidence_runs (id, tenant_id, system_id, status, evidence_date, finished_at) "
                       "VALUES (:r, :t, :s, 'done', :d, now())"), {"r": rid, "t": w["tid"], "s": sid, "d": date.today()})
    tables = covered if covered is not None else tuple(sorted({t for e in blast.catalogue(system_type)
                                                              for t in [*e["tables"], *e["amount_tables"]]}))
    return {"system_id": sid, "run_id": rid, "system_type": system_type, "tables": tables}


def fake_evidence(monkeypatch, ev: dict, tid: str, *, stale: bool = False, present: bool = True) -> None:
    from api.services import process_evidence as pe

    run = {"id": ev["run_id"], "tenant_id": tid, "system_id": ev["system_id"], "version_id": None,
           "evidence_date": date.today(), "doc_from": date(2024, 1, 1), "system_type": ev["system_type"]}
    monkeypatch.setattr(pe, "current", lambda s, t, sys: run if present else None)
    monkeypatch.setattr(pe, "coverage", lambda s, t, r: {x: {"status": "ok"} for x in ev["tables"]})
    monkeypatch.setattr(pe, "is_stale", lambda r, d: stale)


def totals(eng, w: dict, ev: dict, obj: str, kind: str, object_id: str, *, org: str = "BUKRS=1000", docs: int = 1,
           by_currency: dict | None = None, next_due: date | None = None, flags: dict | None = None) -> None:
    with seed.tenant_conn(eng, w["tid"]) as c:
        c.execute(text(
            "INSERT INTO open_document_totals (tenant_id, system_id, evidence_run_id, object, kind, object_id, org_key, "
            "doc_count, row_count, by_currency, next_due_date, flags) VALUES (:t, :s, :r, :o, :k, :i, :g, :d, :d, "
            "CAST(:b AS jsonb), :nd, CAST(:f AS jsonb))"),
            {"t": w["tid"], "s": ev["system_id"], "r": ev["run_id"], "o": obj, "k": kind, "i": object_id, "g": org,
             "d": docs, "b": json.dumps(by_currency) if by_currency is not None else None, "nd": next_due,
             "f": json.dumps(flags or {})})


def cleanup(eng, w: dict) -> None:
    for table in ("mdm_merge_events", "master_record_history"):  # append-only: a merge test leaves rows only a guard bypass removes
        with seed.tenant_conn(eng, w["tid"]) as c:
            if c.execute(text("SELECT to_regclass(:n)"), {"n": table}).scalar() is not None:
                c.execute(text("SET LOCAL session_replication_role = replica"))
                c.execute(text(f"DELETE FROM {table} WHERE tenant_id = :t"), {"t": w["tid"]})
    for table in ("merge_requests", "blast_assessments", "open_document_totals", "proven_cost_results",
                  "process_evidence_runs", "match_scores", "golden_writeback_requests", "mdm_pair_constraints", "finding_records",
                  "analysis_versions"):
        with seed.tenant_conn(eng, w["tid"]) as c:
            if c.execute(text("SELECT to_regclass(:n)"), {"n": table}).scalar() is not None:
                c.execute(text(f"DELETE FROM {table} WHERE tenant_id = :t"), {"t": w["tid"]})
    seed.drop_tenant(eng, w["tid"])
