"""Reconcile a load into an ABAP target (ECC, S/4HANA on-premise) and draft its undo (slice P1.5).

GET  /api/v1/sap-loads/{kind}/{load_id}/reconcile  per-record read-back by key over RFC and the undo plan in counts.
                                                   Reads only. kind: ``writeback`` (a write-back batch, load_id the
                                                   batch), ``change_request`` (load_id the request) or ``staging``
                                                   (a migration run loaded into Migration Cockpit staging tables).
POST /api/v1/sap-loads/{kind}/{load_id}/undo       a fresh reconciliation, then its undo plan as a NEW draft
                                                   write-back batch. Nothing is written to SAP here: the batch is
                                                   approved by a second person and sent through the existing
                                                   guards (live write-back switch, approved-items hash, the creator
                                                   never sends, sandbox, the worker's stale check).

What each kind reads and what its undo is: api/services/migration/sap_reconcile.py.
"""
from __future__ import annotations

import json
import uuid
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from api.deps import Tenant, get_db, get_tenant
from api.middleware.licence import licensed_module
from api.services.migration import sap_reconcile as sr
from api.services.rbac import (
    current_user_id, current_user_label, require_any_permission, require_permission, write_audit,
)

router = APIRouter(prefix="/api/v1/sap-loads", tags=["migration"], dependencies=[Depends(licensed_module())])

Kind = Literal["writeback", "change_request", "staging"]
ABAP = ("ecc", "s4hana_onprem", "ewm")
RECORD_CAP = 500  # per-record rows in a response; the summary counts them all


class ReconcileSummaryOut(BaseModel):
    """Counts over every record read back; the kind adds its own (field_diffs, by_status, unreadable_tables)."""
    model_config = ConfigDict(extra="allow")
    records: int
    found: int
    missing: int
    records_with_diffs: int


class UndoCountsOut(BaseModel):
    """The undo plan in counts (sap_reconcile.counts), without keys or values."""
    items: int
    not_undoable: int
    reasons: list[str]
    notes: list[str]


class NotUndoableOut(BaseModel):
    reason: str
    count: int


class ReconcileOut(BaseModel):
    """A load read back by key: the summary, the per-record rows (capped at RECORD_CAP) and the undo plan."""
    summary: ReconcileSummaryOut
    records: list[dict[str, Any]]
    records_truncated: bool
    undo: UndoCountsOut
    not_undoable: list[NotUndoableOut]


class UndoDraftOut(UndoCountsOut):
    """The undo drafted as a new write-back batch, for a second person to approve and send."""
    batch_id: str
    status: str
    not_undoable_by_reason: list[NotUndoableOut]


def _connect(s: Any, tenant_id: str, system_id: str) -> Any:
    """A connected RFC connector to a registered ABAP system; 409 for any other system."""
    from api.services.golden_writeback import connect_system

    t = s.execute(text("SELECT system_type FROM sap_systems WHERE tenant_id = :t AND CAST(id AS text) = :s"),
                  {"t": tenant_id, "s": str(system_id)}).scalar()
    if t not in ABAP:
        raise HTTPException(status_code=409, detail="The target is not an ABAP system (ECC, S/4HANA on-premise, EWM).")
    return connect_system(s, tenant_id, str(system_id))


def _writeback(s: Any, tenant_id: str, batch_id: str) -> list[tuple[str, dict]]:
    rows = s.execute(text(
        "SELECT x.system_id, x.module, x.record_key, x.changes, x.state, x.result FROM writeback_run_records x "
        "JOIN writeback_runs r ON r.id = x.run_id WHERE r.tenant_id = :t AND x.tenant_id = :t AND r.batch_id = :b "
        "ORDER BY r.created_at, x.seq"), {"t": tenant_id, "b": batch_id}).fetchall()
    if not rows:
        raise HTTPException(status_code=404, detail="No run of this batch was sent to SAP.")
    latest: dict[tuple, tuple[str, dict]] = {}  # a record a later run sent again: its latest outcome
    for sid, module, key, changes, state, result in rows:
        latest[(sid, module, key)] = (str(sid), {"module": module, "record_key": key, "changes": changes or {},
                                                 "state": state, "result": result or {}})
    return list(latest.values())


def _work(tenant_id: str, kind: str, load_id: str) -> dict:
    """The reconciliation of one load (sync, on a tenant session); every connection is closed."""
    from sap.base import SAPConnectorError
    from workers.db import get_sync_engine, tenant_session

    with tenant_session(get_sync_engine(), tenant_id) as s:
        try:
            if kind == "writeback":
                by_system: dict[str, list[dict]] = {}
                for sid, rec in _writeback(s, tenant_id, load_id):
                    by_system.setdefault(sid, []).append(rec)
                parts = []
                for sid, recs in by_system.items():
                    conn = _connect(s, tenant_id, sid)
                    try:
                        parts.append(sr.reconcile_changes(conn, sid, recs))
                    finally:
                        conn.close()
                return _merge(parts, "bapi_change")
            if kind == "change_request":
                return _change_request(s, tenant_id, load_id)
            return _staging(s, tenant_id, load_id)
        except SAPConnectorError as e:
            raise HTTPException(status_code=502, detail=f"Target system: {e}"[:300])


def _merge(parts: list[dict], kind: str) -> dict:
    if len(parts) == 1:
        return parts[0]
    out: dict = {"summary": {"kind": kind, "records": 0, "found": 0, "missing": 0, "records_with_diffs": 0,
                             "field_diffs": {}, "by_status": {}},
                 "records": [], "undo": {"items": [], "not_undoable": [], "notes": []}}
    for p in parts:
        for k in ("records", "found", "missing", "records_with_diffs"):
            out["summary"][k] += p["summary"][k]
        for k in ("field_diffs", "by_status"):
            for f, n in p["summary"][k].items():
                out["summary"][k][f] = out["summary"][k].get(f, 0) + n
        out["records"] += p["records"]
        out["undo"]["items"] += p["undo"]["items"]
        out["undo"]["not_undoable"] += p["undo"]["not_undoable"]
        out["undo"]["notes"] = sorted(set(out["undo"]["notes"]) | set(p["undo"]["notes"]))
    return out


def _change_request(s: Any, tenant_id: str, cr_id: str) -> dict:
    from api.services.change_requests import normalise
    from sap.bapi_create import MODULE_OF

    cr = s.execute(text("SELECT id, kind, object, object_key, payload, status, sap_key, sap_result, target_system_id "
                        "FROM change_requests WHERE tenant_id = :t AND id = CAST(:i AS uuid)"),
                   {"t": tenant_id, "i": cr_id}).mappings().first()
    if cr is None:
        raise HTTPException(status_code=404, detail="Change request not found.")
    if cr["status"] != "created" or not cr["target_system_id"]:
        raise HTTPException(status_code=409, detail="This request was not written to SAP.")
    sid = str(cr["target_system_id"])
    payload, result = normalise(cr["payload"] or {}), dict(cr["sap_result"] or {})
    conn = _connect(s, tenant_id, sid)
    try:
        if cr["kind"] == "create":
            return sr.reconcile_creates(conn, sid, [{"id": str(cr["id"]), "object": cr["object"],
                                                     "sap_key": cr["sap_key"], "payload": payload,
                                                     "status": cr["status"]}])
        sent = {f: payload[f] for f in result.get("fields") or [] if f in payload}
        return sr.reconcile_changes(conn, sid, [{"module": MODULE_OF[cr["object"]], "record_key": cr["object_key"],
                                                 "changes": sent, "state": "committed", "result": result}])
    finally:
        conn.close()


def _staging(s: Any, tenant_id: str, run_id: str, tables: Optional[dict] = None) -> dict:
    """``tables``: what was loaded when it was not the run's cleaned tables (a filled collection workbook)."""
    from api.services.migration import staging_load as sl
    from api.services.migration.export import load_run_tables

    run = s.execute(text("SELECT * FROM migration_runs WHERE id = CAST(:r AS uuid) AND tenant_id = :t"),
                    {"r": run_id, "t": tenant_id}).fetchone()
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found.")
    if not run.dest_system_id:
        raise HTTPException(status_code=409, detail="The run has no target system.")
    if tables is None:
        tables, _ = load_run_tables(s, run)
    conn = _connect(s, tenant_id, str(run.dest_system_id))
    try:
        found = sl.discover(conn)
        if not found["available"]:
            raise HTTPException(status_code=409, detail=f"{sl.MAPPING_TABLE} is not in the target system.")
        pick = sl.suggest({t: list(df.columns) for t, df in tables.items()}, found["tables"])
        return sr.reconcile_staging(conn, pick, tables, found["tables"])
    finally:
        conn.close()


def _public(res: dict) -> dict:
    """What the route returns: the summary, the per-record rows (capped) and the undo plan in counts."""
    return {"summary": res["summary"], "records": res["records"][:RECORD_CAP],
            "records_truncated": len(res["records"]) > RECORD_CAP, "undo": sr.counts(res),
            "not_undoable": [{k: x[k] for k in ("reason", "count")} for x in res["undo"]["not_undoable"]]}


@router.get("/{kind}/{load_id}/reconcile", response_model=ReconcileOut,
            dependencies=[Depends(require_any_permission("apply", "approve"))])
async def reconcile_load(kind: Kind, load_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                         tenant: Tenant = Depends(get_tenant)):
    """Read the load back from SAP by key, per record, and plan its undo. Reads only."""
    return _public(await run_in_threadpool(_work, str(tenant.id), kind, str(load_id)))


def _draft(tenant_id: str, name: str, source: dict, items: list[dict], user: str | None, label: str | None) -> dict:
    from api.services.remediation import store_batch
    from workers.db import get_sync_engine, tenant_session

    with tenant_session(get_sync_engine(), tenant_id) as s:
        out = store_batch(s, tenant_id, name, json.dumps(source), items, user, label)
        s.commit()
        return out


@router.post("/{kind}/{load_id}/undo", response_model=UndoDraftOut, dependencies=[Depends(require_permission("apply"))])
async def draft_undo(kind: Kind, load_id: uuid.UUID, request: Request, db: AsyncSession = Depends(get_db),
                     tenant: Tenant = Depends(get_tenant)):
    """A fresh reconciliation, then its undo plan as a new draft write-back batch for a second person to approve and
    send. 409 when nothing can be undone (the reasons say why)."""
    tid = str(tenant.id)
    res = await run_in_threadpool(_work, tid, kind, str(load_id))
    items = res["undo"]["items"]
    if not items:
        raise HTTPException(status_code=409, detail={"message": "Nothing of this load can be undone through SAP.",
                                                     "reasons": sr.counts(res)["reasons"]})
    me = current_user_id(request)
    batch = await run_in_threadpool(_draft, tid, f"Undo of {kind.replace('_', ' ')} {str(load_id)[:8]}",
                                    {"source": sr.PROPOSAL_SOURCE, "undo_of": {"kind": kind, "id": str(load_id)}},
                                    items, str(me) if me else None, current_user_label())
    await write_audit(db, tenant.id, request, "sap_load_undo_drafted", "remediation_batch", batch["id"], None,
                      {"undo_of": {"kind": kind, "id": str(load_id)}, **sr.counts(res)})
    await db.commit()
    return {"batch_id": batch["id"], "status": "draft", **sr.counts(res),
            "not_undoable_by_reason": [{k: x[k] for k in ("reason", "count")} for x in res["undo"]["not_undoable"]]}
