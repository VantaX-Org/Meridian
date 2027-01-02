"""Load a migration run's cleaned records into Migration Cockpit staging tables of its target system.

GET  /api/v1/migration/runs/{run_id}/staging       dry run: staging tables read from the target, the suggested
                                                   table for each load table, and the validation of each. No write.
POST /api/v1/migration/runs/{run_id}/staging/load  explicit load. ``testrun`` (the default) sends IV_TESTRUN='X' only.
                                                   Any call needs MERIDIAN_LIVE_WRITEBACK_ENABLED,
                                                   MERIDIAN_STAGING_LOAD_FUNCTION, a non-sandbox tenant, a target that
                                                   is not PRD, differs from the source and is flagged as a migration
                                                   target (check_safety), and a target that answers a ping
                                                   (auth_preflight). A real load also needs the run's four-eyes
                                                   approval (check_live_approval: approved, and by a user other than
                                                   the preparer and the one starting the load). It
                                                   validates and, when the function supports it, test-runs every
                                                   table first; any failure stops the load before the first write.
POST /api/v1/migration/runs/{run_id}/staging/template
                                                   slice P1.3: the data-collection workbook of a migration object, laid
                                                   out as the project's Cockpit template when one is sent, else as the
                                                   object's staging tables read from the target (read only, never a PRD
                                                   system); help, DDIC dropdowns and the run's rows prefilled.
POST /api/v1/migration/runs/{run_id}/staging/template/cockpit-file
                                                   the filled workbook written into the Cockpit template, in its own
                                                   format: the file the customer uploads in the Migration Cockpit.
POST /api/v1/migration/runs/{run_id}/staging/target-rules
                                                   the P1 join-up: the target's rules (POST /systems/{id}/target-rules)
                                                   generated with the object's staging tables read from the target and
                                                   the mandatory fields of the project's Cockpit template, when sent.
POST /api/v1/migration/runs/{run_id}/staging/filled[/load]
                                                   a filled collection workbook of this run, dry run or test run / load,
                                                   through the same checks and guards as the run's cleaned tables.
                                                   The dry run keeps the workbook's sha256 on the run; a real load
                                                   needs an approval that names those bytes (check_workbook_approval).
POST|GET /api/v1/migration/runs/{run_id}/staging/reconcile
                                                   slice P1.5's read-back of the staging tables after a load, kept on
                                                   the run (migration_runs.staging_reconcile).

Every dry run, test run and load runs the target's stored DDIC rules (slice P1.1) on each record before any write;
a high rule's failure blocks the load, as SuccessFactors' dry-run findings do.

The service (api/services/migration/staging_load.py) states the function module interface and what is discovered.
"""
from __future__ import annotations

import hashlib
import uuid
from typing import Any, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from api.deps import Tenant, get_db, get_tenant
from api.middleware.licence import licensed_module
from api.routes.migration import _audit, _load_approval, _read_workbook, _set_rls
from api.routes.sap_load_reconcile import ReconcileOut
from api.services.rbac import current_user_id, require_permission, scope_from_path
from api.server_error import refused_as_http

router = APIRouter(prefix="/api/v1/migration", tags=["migration"], dependencies=[Depends(licensed_module())])


class StagingLoadIn(BaseModel):
    migration_object: Optional[str] = Field(None, max_length=120)
    # the SAP move slices (M1-M5): the mapping pack whose consistency checks also judge the load, and the object of
    # its target map being loaded (move_join.OBJECTS), for the load order
    pack: Optional[str] = Field(None, max_length=120)
    move_object: Optional[str] = Field(None, max_length=120)
    # load table -> staging table; omitted tables use the suggestion
    tables: dict[str, str] = Field(default_factory=dict)
    testrun: bool = True


class MovePrerequisiteOut(BaseModel):
    objects: list[str] = Field(description="target:key of the objects any one of which carries the prerequisite")
    names: list[str] = Field(description="Their Migration Cockpit object names")
    entity: str
    via: str
    via_id: str = Field(description="Stable id of the via text in the interface's catalogue (move_join.via_id)")


class MoveFindingOut(BaseModel):
    """One move consistency finding in the finding contract every rule finding carries
    (sap/dictionaries/migration/move_checks.yaml, api/services/migration/move_checks.py)."""
    id: str = Field(description="The check id of the slice")
    table: str = Field(description="The canonical table the failing keys are in")
    table_text: str = Field("", description="The canonical table's description, in words")
    level: str = Field(description="error (blocks the load) or warning")
    message: str
    message_id: str = Field(description="Stable id of the message, why it matters and fix in the interface's catalogue")
    message_vars: dict[str, str] = Field(default_factory=dict, description="Values a message built from them holds")
    failed: int = Field(description="Failing keys (or rows, for the rule-shaped slices)")
    checked: int = Field(description="Rows checked: the pass rate's denominator")
    pass_rate: float = Field(description="Percent of rows passing, never 100 while one fails")
    keys: list[str] = Field(description="Every failing key, fields joined by |")
    severity: str
    dimension: str = Field(description="DAMA dimension")
    why_it_matters: str
    fix: str
    rule_authority: str
    source: str = Field(description="Where SAP, the DDIC or Meridian practice states the check")
    cite: str = Field(description='The source as the registry writes it ("[MO] p.95"), citation not spelled out')
    module: str = Field(description="The Meridian object the finding counts against")


class MoveEvaluatedOut(BaseModel):
    id: str
    table: str
    checked: int
    failed: int


class MoveNotRunOut(BaseModel):
    id: str
    table: str
    reason: str


class MoveConsistencyOut(BaseModel):
    checks: Optional[int] = Field(None, description="(check, table) pairs that ran; null when none ran")
    rows_checked: int
    pass_rate: float
    evaluated: list[MoveEvaluatedOut]
    errors: int
    warnings: int
    not_run: list[MoveNotRunOut]
    findings: list[MoveFindingOut]


class MoveIssuesOut(BaseModel):
    """What the dry run kept as record issues of the run's source analysis run (api/services/migration/move_issues)."""
    status: str = Field(description="written, skipped (reason) or failed (reason)")
    reason: Optional[str] = None
    version_id: Optional[str] = None
    scope: Optional[str] = None
    checks: Optional[int] = None
    failing_records: Optional[int] = None
    created: Optional[int] = None
    reopened: Optional[int] = None
    resolved: Optional[int] = None


class MoveCheckOut(BaseModel):
    """A move slice's part of a staging dry run, test run or load."""
    pack: str
    target: str
    object: Optional[str] = None
    consistency: Optional[MoveConsistencyOut] = None
    consistency_source: str
    missing_prerequisites: list[MovePrerequisiteOut]
    issues: Optional[MoveIssuesOut] = None


class StagingReportOut(BaseModel):
    """A test run or load of the staging tables, or ``{status: skipped, reason: sandbox}`` when the sandbox holds it
    back; served with exclude_unset so neither shape gains keys. Tables and checks stay open-ended."""
    model_config = ConfigDict(extra="allow")
    checks: list[dict[str, Any]] = []
    unmatched: list[str] = []
    ok: Optional[bool] = None
    function: Optional[str] = None
    results: list[dict[str, Any]] = []
    status: Optional[str] = None
    reason: Optional[str] = None
    target_rules: Optional[dict[str, Any]] = None
    source: Optional[str] = None
    move: Optional[MoveCheckOut] = None


class MoveReconcileRowOut(BaseModel):
    entity: str
    key: str
    found: Optional[bool] = None
    diff: list[str]


class MoveReconcilePartOut(BaseModel):
    """One read-back of a move slice (move_join.reconcile): per-record masters or totals."""
    name: str
    kind: str
    records: int
    found: int
    missing: int
    differ: int
    unreadable: dict[str, str]
    rows: list[MoveReconcileRowOut]
    notes: list[str]


class MoveReconcileOut(BaseModel):
    pack: str
    target: str
    parts: list[MoveReconcilePartOut]
    ok: bool


class StagingReconcileOut(ReconcileOut):
    """Slice P1.5's staging read-back as kept on the run: what was loaded, by whom and when; with a move slice's pack,
    the slice's read-back of what the Cockpit's Execute created in the target (``move``)."""
    source: str
    by: Optional[str] = None
    at: str
    move: Optional[MoveReconcileOut] = None
    move_note: Optional[str] = None


class MoveObjectOut(BaseModel):
    ref: str
    target: str
    key: str
    name: str
    slice: str
    wave: int
    prerequisites: list[MovePrerequisiteOut]
    missing: list[MovePrerequisiteOut]


class MoveOrderOut(BaseModel):
    """The cross-object load order of a move slice's pack, with what Meridian already loaded into staging for the
    run's target (``loaded``) and the prerequisites the chosen object still misses."""
    pack: str
    target: str
    objects: list[MoveObjectOut]
    entities: list[str]
    loaded: list[str]
    object: Optional[str] = None
    missing: list[MovePrerequisiteOut] = []


class StagingReconcileResultOut(BaseModel):
    result: Optional[StagingReconcileOut] = None


def _run(s, tenant_id: str, run_id: uuid.UUID, need_target: bool = True):
    run = s.execute(text("SELECT * FROM migration_runs WHERE id = :r AND tenant_id = :t"),
                    {"r": run_id, "t": tenant_id}).fetchone()
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found.")
    if run.status not in ("analysed", "exported"):
        raise HTTPException(status_code=409, detail="The run has not finished analysing.")
    if need_target and not run.dest_system_id:
        raise HTTPException(status_code=409, detail="The run has no target system.")
    return run


def _filled_tables(run_id: uuid.UUID, filled: tuple[bytes, str]) -> dict:
    """The filled collection workbook's frames (cockpit_templates.filled), refused unless it was made for this run."""
    from api.services import sf_roundtrip as rt
    from api.services.migration import cockpit_templates as ct

    try:
        frames, marker = ct.filled(*filled)
    except rt.InvalidValues as e:
        raise HTTPException(status_code=422, detail={"message": str(e), "cells": e.rows[:200]})
    except rt.RoundTripError as e:
        raise HTTPException(status_code=422, detail=str(e))
    if str(marker.get("version_id") or "") != str(run_id):
        raise HTTPException(status_code=422, detail="This workbook was made for another run. Download the collection "
                                                    "template of this run and fill that one.")
    return {t: df for t, df in frames.items() if len(df)}


def _target_rules(s, tenant_id: str, system_id: str, pick: dict, tables: dict, staging: dict) -> dict:
    """The stored target rules of the destination (POST /systems/{id}/target-rules) on the load tables
    (staging_load.target_findings), with the destination's configuration rows as the check-table values."""
    from api.services import sf_target_rules_store as store
    from api.services.migration import staging_load as sl
    from api.services.source_design import latest_snapshot_id
    from sap import ddic_target_rules

    got = store.load(s, tenant_id, system_id)
    if not got["rules"]:
        return {"rules": 0, "tables": {}, "not_run": {}, "note": "No target rules yet: generate them for the target."}
    values = ddic_target_rules.values_from_config(ddic_target_rules.config_rows(s, system_id), got["rules"])
    out = sl.target_findings(got["rules"], values, pick, tables, staging)
    if got["metadata_hash"] != f"ddic:{latest_snapshot_id(s, system_id) or 'bundle'}":
        out["stale"] = True
    out["not_run"] = len(out["not_run"])
    return out


def _loaded(s, tenant_id: str, dest_system_id: Any) -> set[str]:
    """The move objects ("target:key") Meridian has loaded into the staging tables of this target, from any run: the
    load ledger's written tables of each real staging load (_ledger; migration 264 copied the earlier audit rows)."""
    if not dest_system_id:
        return set()
    got = s.execute(text(
        "SELECT DISTINCT l.detail->>'move_object' FROM load_records l JOIN migration_runs r ON r.id = l.run_id "
        "WHERE l.tenant_id = :t AND l.destination = 'staging' AND r.dest_system_id = :d AND l.status = 'written' "
        "AND l.detail->>'move_object' IS NOT NULL"),
        {"t": tenant_id, "d": str(dest_system_id)}).fetchall()
    return {r[0] for r in got if r[0]}


def _ledger(tenant_id: str, run_id: uuid.UUID, results: list[dict], pack: Optional[str], move_object: Optional[str],
            workbook_sha256: Optional[str], by: Optional[str]) -> None:
    """A real staging load in the load ledger (load_records, destination ``staging``): one row per staging table it
    reached, with its status, rows and move object. The writer reports per table, so the table is the grain. Never
    fails the load, which already ran: the audit row (_guarded) keeps the same results."""
    import logging

    from api.services.migration import load_ledger
    from workers.db import get_sync_engine, tenant_session
    rows = [{"object": r["table"], "key": f"table:{r['table']}", "op": "staging_load", "status": r.get("status") or
             "unknown", "message": r.get("reason"), "detail": {"grain": "table", "rows": r.get("rows"),
                                                              "move_object": move_object, "pack": pack, "by": by}}
            for r in results if r.get("table")]
    try:
        with tenant_session(get_sync_engine(), tenant_id) as s:
            load_ledger.store(s, tenant_id, run_id, "staging", rows, payload_sha256=workbook_sha256)
            s.commit()
    except Exception:  # noqa: BLE001
        logging.getLogger("meridian.load_ledger").warning("staging load not kept in load_records", exc_info=True)


def _move_ref(pack: dict, move_object: Optional[str]) -> Optional[str]:
    """"target:key" of the chosen object of the pack's target map; 422 for an object of another target map."""
    from api.services.migration import move_join as mj

    if not move_object:
        return None
    target = mj.target_of(pack)
    if move_object not in mj.objects(target):
        raise HTTPException(status_code=422, detail=f"{move_object} is not a migration object of the pack's target "
                                                    f"map ({target}).")
    return f"{target}:{move_object}"


def _move_checks(s, tenant_id: str, run, pack_id: str, move_object: Optional[str], filled: bool) -> dict:
    """The move slice's part of a dry run: the pack's consistency checks on its canonical model, made from the run's
    cleaned tables with the target's configuration rows (move_join.findings), and the prerequisites the chosen
    object misses in the target's staging loads so far (move_join.object_order). A filled workbook holds target
    rows, not the source tables the pack reads: its consistency is not run (``consistency`` null). The findings
    become record issues of the run's source analysis run (move_issues: worklist, readiness forecast, Aletheia)."""
    from api.services.migration import mapping_packs as mp
    from api.services.migration import move_join as mj
    from api.services.migration.export import load_run_tables
    from sap import ddic_target_rules

    pack = _pack(s, tenant_id, pack_id)
    ref = _move_ref(pack, move_object)
    cons = None
    if not filled:
        tables = load_run_tables(s, run)[0]
        config = ddic_target_rules.config_rows(s, str(run.dest_system_id)) if run.dest_system_id else {}
        res = mp.apply(pack, {t: tables[t] for t in mp.source_tables(pack) if t in tables}, config=config)
        cons = mj.findings(pack, res["canonical"], config)
    order = mj.object_order(pack, _loaded(s, tenant_id, run.dest_system_id))
    missing: list[dict] = next((o["missing"] for o in (order or {}).get("objects", []) if o["ref"] == ref), [])
    from api.services.migration import move_issues

    return {"pack": pack_id, "target": mj.target_of(pack), "object": ref, "consistency": cons,
            "consistency_source": "filled" if filled else "run", "missing_prerequisites": missing,
            "issues": move_issues.store(tenant_id, run, mp.model_of(pack), pack_id, cons)}


def _checks(s: Any, tenant_id: str, run: Any, conn: Any, tables: dict, migration_object: Optional[str],
            chosen: dict[str, str], filled: bool, pack_id: Optional[str], move_object: Optional[str]) -> tuple[dict, dict, dict]:
    """(the dry run's answer, load table -> staging table, staging tables) on a connected target. Reads only."""
    from api.config import settings
    from api.services.migration import staging_load as sl

    if not hasattr(conn, "call"):
        raise HTTPException(status_code=409, detail="Staging tables need an RFC connection to the target.")
    found = sl.discover(conn, migration_object)
    if not found["available"]:
        raise HTTPException(status_code=409, detail=f"{sl.MAPPING_TABLE} is not in the target system.")
    staging = found["tables"]
    pick = {**sl.suggest({t: list(df.columns) for t, df in tables.items()}, staging),
            **{k: v for k, v in chosen.items() if k in tables}}
    unknown = [v for v in pick.values() if v not in staging]
    if unknown:
        raise HTTPException(status_code=422, detail=f"Not a staging table of this object: {unknown[0]}")
    checks = [{"table": t, "staging_table": st, **sl.validate(tables[t], staging[st])} for t, st in pick.items()]
    # the destination's own DDIC rules (slice P1.1) judge every record before any write, as SF's dry run does
    tr = _target_rules(s, tenant_id, str(run.dest_system_id), pick, tables, staging)
    for c in checks:
        f = tr["tables"].get(c["table"]) or {}
        c["target_errors"], c["target_warnings"] = f.get("errors", 0), f.get("warnings", 0)
        c["target_rules"] = f.get("by_rule", [])
        c["ok"] = c["ok"] and not c["target_errors"]
    out = {"mapping": found["mapping"], "staging_tables": {t: [f.__dict__ for f in fs] for t, fs in staging.items()},
           "unmatched": [t for t in tables if t not in pick], "checks": checks,
           "ok": bool(checks) and all(c["ok"] for c in checks),
           "target_rules": {k: v for k, v in tr.items() if k != "tables"},
           "source": "filled" if filled else "run",
           "function": settings.staging_load_function or None, "results": []}
    if pack_id:
        out["move"] = _move_checks(s, tenant_id, run, pack_id, move_object, filled)
        cons = out["move"]["consistency"]
        out["ok"] = out["ok"] and not (cons and cons["errors"])
    return out, pick, staging


def _work(tenant_id: str, run_id: uuid.UUID, migration_object: Optional[str], chosen: dict[str, str],
          mode: str, filled: Optional[tuple[bytes, str]] = None, pack_id: Optional[str] = None,
          move_object: Optional[str] = None, starter: Optional[str] = None) -> dict:
    """mode: dry (validate only), test (IV_TESTRUN), load (validate, test-run, then write). ``filled``: a filled
    collection workbook of this run (slice P1.3) loaded in place of the run's cleaned tables. ``pack_id``: a move
    slice's pack (M1-M5): its consistency errors block the test run and the load as the target rules' do. A test
    run or load reaches the target only through the live-write gate (api/services/live_write_gate.py)."""
    from api.config import settings
    from api.services import live_write_gate as gate
    from api.services.golden_writeback import connect_system
    from api.services.migration import staging_load as sl
    from api.services.migration.export import load_run_tables
    from sap.base import SAPConnectorError
    from workers.db import get_sync_engine, tenant_session

    with tenant_session(get_sync_engine(), tenant_id) as s:
        run = _run(s, tenant_id, run_id)
        tables = _filled_tables(run_id, filled) if filled else load_run_tables(s, run)[0]
        try:
            if mode == "dry":
                conn = connect_system(s, tenant_id, str(run.dest_system_id))
                try:
                    return _checks(s, tenant_id, run, conn, tables, migration_object, chosen, bool(filled), pack_id,
                                   move_object)[0]
                finally:
                    if hasattr(conn, "close"):
                        conn.close()
            source = _system(s, run.source_system_id)
            why = sl.target_refusal(source, _system(s, run.dest_system_id), write=True)
            if why:
                raise gate.LiveWriteRefused(409, why, "target")
            sha = hashlib.sha256(filled[0]).hexdigest() if filled else None
            kind = "staging_testrun" if mode == "test" else ("staging_workbook" if filled else "staging_load")
            approval = None if mode == "test" else gate.load_approval(s, tenant_id, run_id, sha)
            with gate.opened(s, kind, tenant_id, target_id=run.dest_system_id, subject=str(run_id), source=source,
                             approval=approval, starter=starter, content_sha256=sha) as conn:
                out, pick, staging = _checks(s, tenant_id, run, conn, tables, migration_object, chosen, bool(filled),
                                             pack_id, move_object)
                if not out["ok"]:
                    return out
                writer: sl.StagingWriter = sl.FunctionModuleWriter(conn, settings.staging_load_function)
                tests = [writer.write(st, tables[t], staging[st], testrun=True) for t, st in pick.items()]
                out["results"] = tests
                if mode == "test" or any(r["status"] not in ("checked", "skipped") for r in tests):
                    return out
                out["results"] = []
                for t, st in pick.items():
                    r = writer.write(st, tables[t], staging[st], testrun=False)
                    out["results"].append(r)
                    if r["status"] != "written":
                        break  # ponytail: no rollback of tables already written; the staging data is re-loadable in the Cockpit
                return out
        except SAPConnectorError as e:
            raise HTTPException(status_code=502, detail=f"Target system: {e}"[:300])


def _system(s, sid) -> dict:
    """The sap_systems row check_safety and the PRD check read; {} for a run without that system."""
    if not sid:
        return {}
    row = s.execute(text("SELECT id, name, system_type, host, client, sysnr, base_url, company_id, migration_target, "
                         "environment FROM sap_systems WHERE id = :s"), {"s": str(sid)}).mappings().first()
    return dict(row) if row else {"id": str(sid)}


def _store_log(tenant_id: str, run_id: uuid.UUID, results: list[dict]) -> None:
    """Wave 4: keep the messages the load returned as a load log of the run (source ``staging_load``), so the shadow
    load can count them. They carry a type and a text and no record key. Never fails the load: it already ran."""
    import logging

    from api.config import settings

    if not settings.shadow_load:
        return
    try:
        from api.services.migration import shadow_load
        from workers.db import get_sync_engine, tenant_session

        with tenant_session(get_sync_engine(), tenant_id) as s:
            shadow_load.store_staging_log(s, tenant_id, str(run_id), results)
            s.commit()
    except Exception:  # noqa: BLE001
        logging.getLogger("meridian.shadow_load").warning("staging load messages not stored", exc_info=True)


@router.get("/runs/{run_id}/staging", response_model=StagingReportOut, response_model_exclude_unset=True)
async def staging_dry_run(
    run_id: uuid.UUID,
    migration_object: Optional[str] = Query(None, max_length=120),
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("export", scope=scope_from_path)),
    pack: Optional[str] = Query(None, max_length=120),
    move_object: Optional[str] = Query(None, max_length=120),
):
    """Dry run: reads the staging metadata from the target and validates the run's load tables. Writes nothing to
    the target. With a move slice's ``pack``, its consistency checks run too (``move``) and their findings become
    record issues of the run's source (``move.issues``); with ``move_object`` the prerequisites that object still
    misses are listed."""
    await _set_rls(db, tenant.id)
    return await run_in_threadpool(_work, str(tenant.id), run_id, migration_object, {}, "dry", None, pack, move_object)


@refused_as_http
async def _guarded(db: AsyncSession, tenant: Tenant, request: Request, run_id: uuid.UUID, testrun: bool,
                   migration_object: Optional[str], tables: dict[str, str],
                   filled: Optional[tuple[bytes, str]] = None, pack: Optional[str] = None,
                   move_object: Optional[str] = None) -> dict:
    """A test run or load behind every guard: the server flag, the load function, the sandbox and, for a real load,
    the run's four-eyes approval; then the worker, which adds check_safety, the PRD refusal and auth_preflight."""
    from api.config import settings
    from api.services import live_write_gate as gate

    await _set_rls(db, tenant.id)
    gate.require_enabled("staging_testrun" if testrun else "staging_load")
    if not settings.staging_load_function:
        raise HTTPException(status_code=409, detail="No staging load function is configured for this server.")
    if await gate.admit(db, tenant.id, "staging_testrun" if testrun else "staging_load", str(run_id)):
        await db.commit()
        return {"status": "skipped", "reason": "sandbox"}
    me = str(current_user_id(request) or "") or None
    if not testrun:
        a = await _load_approval(db, tenant, run_id)
        if filled:  # the approval must name these bytes; the run's approval never covers a workbook
            refused = gate.check_workbook_approval(a.workbook.model_dump() if a.workbook else None,
                                                   hashlib.sha256(filled[0]).hexdigest(), me)
        else:
            refused = gate.check_live_approval({"decision": a.decision, "decided_by": a.decided_by}
                                               if a.decision else None, me)
        if refused:
            raise gate.LiveWriteRefused(refused[0], refused[1], "approval")
    out = await run_in_threadpool(_work, str(tenant.id), run_id, migration_object, tables,
                                  "test" if testrun else "load", filled, pack, move_object, me)
    await run_in_threadpool(_store_log, str(tenant.id), run_id, out["results"])
    move = out.get("move") or {}
    if not testrun:
        await run_in_threadpool(_ledger, str(tenant.id), run_id, out["results"], pack, move.get("object"),
                                hashlib.sha256(filled[0]).hexdigest() if filled else None, me)
    await _audit(db, tenant, request, "staging_testrun" if testrun else "staging_load", run_id, 200,
                 {"by": str(current_user_id(request)), "migration_object": migration_object, "source": out["source"],
                  "pack": pack, "move_object": move.get("object"),
                  "written": any(r.get("status") == "written" for r in out["results"]),
                  "workbook_sha256": hashlib.sha256(filled[0]).hexdigest() if filled else None,
                  "results": [{k: r.get(k) for k in ("table", "status", "rows", "reason")} for r in out["results"]]})
    await db.commit()
    return out


@router.post("/runs/{run_id}/staging/load", response_model=StagingReportOut, response_model_exclude_unset=True)
async def staging_load(
    run_id: uuid.UUID,
    body: StagingLoadIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("apply", scope=scope_from_path)),
):
    """Explicit load into the staging tables (or a test run). Gated by the server flag, the sandbox and four eyes."""
    return await _guarded(db, tenant, request, run_id, body.testrun, body.migration_object, body.tables, None,
                          body.pack, body.move_object)


async def _filled_upload(filled: UploadFile) -> tuple[bytes, str]:
    return await _read_workbook(filled), filled.filename or "filled.xlsx"


def _workbook_record(data: bytes, name: str, by: Optional[str], out: dict, prev: Optional[dict]) -> dict:
    """What migration_runs.staging_filled keeps of a filled workbook's dry run, for its approver: the sha256 of the
    bytes, the name, who sent it and when, rows per table and the findings counts; never a field value. A re-check of
    the same bytes keeps the first upload's time, so an approval given in between still stands."""
    from datetime import datetime, timezone

    sha = hashlib.sha256(data).hexdigest()
    checks = out.get("checks") or []
    return {"sha256": sha, "name": name[:200], "by": by,
            "at": prev["at"] if prev and prev.get("sha256") == sha else datetime.now(timezone.utc).isoformat(),
            "tables": {c["table"]: int(c.get("rows") or 0) for c in checks}, "ok": bool(out.get("ok")),
            "checks_failed": sum(1 for c in checks if not c.get("ok")),
            "target_errors": sum(int(c.get("target_errors") or 0) for c in checks),
            "target_warnings": sum(int(c.get("target_warnings") or 0) for c in checks)}


@router.post("/runs/{run_id}/staging/filled", response_model=StagingReportOut, response_model_exclude_unset=True)
async def staging_filled_dry_run(
    run_id: uuid.UUID,
    request: Request,
    filled: UploadFile = File(...),
    migration_object: Optional[str] = Form(None, max_length=120),
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("export", scope=scope_from_path)),
    pack: Optional[str] = Form(None, max_length=120),
    move_object: Optional[str] = Form(None, max_length=120),
):
    """Dry run of a filled collection workbook of this run: the staging checks and the target rules on its rows,
    in place of the run's cleaned tables. Writes nothing to the target. Keeps the workbook's sha256 and counts on the
    run (``workbook``): the file a second user approves, and the only one that load approval lets through."""
    import json

    f = await _filled_upload(filled)
    await _set_rls(db, tenant.id)
    out = await run_in_threadpool(_work, str(tenant.id), run_id, migration_object, {}, "dry", f, pack, move_object)
    prev = (await db.execute(text("SELECT staging_filled FROM migration_runs WHERE id = :r AND tenant_id = :t"),
                             {"r": run_id, "t": str(tenant.id)})).scalar()
    me = current_user_id(request)
    rec = _workbook_record(f[0], f[1], str(me) if me else None, out, prev)
    await db.execute(text("UPDATE migration_runs SET staging_filled = CAST(:j AS jsonb) WHERE id = :r AND tenant_id = :t"),
                     {"j": json.dumps(rec), "r": run_id, "t": str(tenant.id)})
    await _audit(db, tenant, request, "staging_filled_check", run_id, 200,
                 {k: rec[k] for k in ("sha256", "name", "ok", "checks_failed", "target_errors")})
    await db.commit()
    return {**out, "workbook": rec}


@router.post("/runs/{run_id}/staging/filled/load", response_model=StagingReportOut, response_model_exclude_unset=True)
async def staging_filled_load(
    run_id: uuid.UUID,
    request: Request,
    filled: UploadFile = File(...),
    testrun: bool = Form(True),
    migration_object: Optional[str] = Form(None, max_length=120),
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("apply", scope=scope_from_path)),
    pack: Optional[str] = Form(None, max_length=120),
    move_object: Optional[str] = Form(None, max_length=120),
):
    """A filled collection workbook of this run into the staging tables (or a test run), behind the same guards as
    the load of its cleaned tables. A real load needs a second user's approval of this workbook's bytes (its sha256,
    kept by the dry run); the run's own approval does not cover it."""
    f = await _filled_upload(filled)
    return await _guarded(db, tenant, request, run_id, testrun, migration_object, {}, f, pack, move_object)


XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _discover(s, tenant_id: str, run, migration_object: Optional[str]) -> dict:
    """staging_load.discover on the run's target, read only: never a PRD system, nor one that is the source."""
    from api.services.golden_writeback import connect_system
    from api.services.migration import staging_load as sl
    from sap.base import SAPConnectorError

    if not run.dest_system_id:
        raise HTTPException(status_code=409, detail="Send the Cockpit template, or give the run a target system.")
    why = sl.target_refusal(_system(s, run.source_system_id), _system(s, run.dest_system_id), write=False)
    if why:
        raise HTTPException(status_code=409, detail=why)
    conn = None
    try:
        conn = connect_system(s, tenant_id, str(run.dest_system_id))
        if not hasattr(conn, "call"):
            raise HTTPException(status_code=409, detail="Staging tables need an RFC connection to the target.")
        return sl.discover(conn, migration_object)
    except SAPConnectorError as e:
        raise HTTPException(status_code=502, detail=f"Target system: {e}"[:300])
    finally:
        if conn is not None and hasattr(conn, "close"):
            conn.close()


def _pack(s, tenant_id: str, pack_id: str) -> dict:
    from api.services.migration import mapping_packs as mp

    row = s.execute(text(mp.BODY_SQL), {"t": tenant_id, "p": pack_id, "v": None}).first()
    try:
        return mp.pick(row, pack_id)[0]
    except mp.PackError:
        raise HTTPException(status_code=404, detail="No such mapping pack.") from None


def _template_work(tenant_id: str, run_id: uuid.UUID, migration_object: Optional[str],
                   template: Optional[tuple[bytes, str]], pack_id: Optional[str] = None,
                   move_object: Optional[str] = None) -> tuple[bytes, dict]:
    """The collection workbook (cockpit_templates.build). The prefill: the run's cleaned tables through the chosen
    mapping pack (cockpit_templates.prefill_rows, with the target's configuration rows, so a target map's codes
    and slots apply), else the cleaned tables as they are. With ``move_object`` (a move slice's object,
    move_join.OBJECTS) only that object's entities and rows are prefilled, so no table pairs with another
    object's staging table."""
    from api.services.migration import cockpit_templates as ct
    from api.services.migration import mapping_packs as mp
    from api.services.migration.export import load_run_tables
    from api.services.migration.workbook_formats import WorkbookError
    from sap import ddic_target_rules
    from workers.db import get_sync_engine, tenant_session

    with tenant_session(get_sync_engine(), tenant_id) as s:
        run = _run(s, tenant_id, run_id, need_target=False)
        tables, dictionary = load_run_tables(s, run)
        pack = _pack(s, tenant_id, pack_id) if pack_id else None
        if move_object and not pack:
            raise HTTPException(status_code=422, detail="Choose the mapping pack of the migration object.")
        ref = _move_ref(pack, move_object) if pack else None
        if template:
            try:
                sheets = ct.from_template(*template)
            except WorkbookError as e:
                raise HTTPException(status_code=422, detail=str(e))
        else:
            found = _discover(s, tenant_id, run, migration_object)
            if not found["tables"]:
                raise HTTPException(status_code=409, detail="The target has no staging tables for this object.")
            sheets = ct.from_staging(found["tables"])
        # check-table codes from the configuration Meridian already synced for the target (no call to it)
        config = ddic_target_rules.config_rows(s, str(run.dest_system_id)) if run.dest_system_id else {}
    if pack:
        sources = {t: tables[t] for t in mp.source_tables(pack) if t in tables}
        prefill, _ = ct.prefill_rows(pack, sources, config)
        if ref:
            from api.services.migration import move_join as mj

            prefill = mj.restrict(prefill, *ref.split(":"))
    else:
        prefill = {t: df.to_dict(orient="records") for t, df in tables.items()}
    marker = ct.marker_of(pack, version_id=str(run_id), basis="template" if template else "staging",
                          template_file=template[1] if template else None, migration_object=migration_object)
    return ct.build(sheets, dictionary, prefill=prefill, config=config, marker=marker)


@router.post("/runs/{run_id}/staging/template", response_class=Response)
async def staging_template(
    run_id: uuid.UUID,
    request: Request,
    template: Optional[UploadFile] = File(None),
    migration_object: Optional[str] = Form(None, max_length=120),
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("export", scope=scope_from_path)),
    pack: Optional[str] = Form(None, max_length=120),
    move_object: Optional[str] = Form(None, max_length=120),
):
    """The data-collection workbook of a Migration Cockpit object: the layout of the sent Cockpit template, else of
    the object's staging tables read from the target; prefilled through the mapping ``pack`` when one is chosen.
    Writes nothing to any system."""
    tpl = (await _read_workbook(template), template.filename or "template.xml") if template else None
    await _set_rls(db, tenant.id)
    content, summary = await run_in_threadpool(_template_work, str(tenant.id), run_id, migration_object, tpl, pack,
                                               move_object)
    await _audit(db, tenant, request, "staging_template", run_id, 200,
                 {"migration_object": migration_object, "basis": "template" if tpl else "staging", "pack": pack,
                  "move_object": move_object,
                  "sheets": len(summary["sheets"]), "prefilled_rows": summary["prefilled_rows"]})
    await db.commit()
    return Response(content, media_type=XLSX,
                    headers={"Content-Disposition": f"attachment; filename=collection_{run_id}.xlsx",
                             "X-Meridian-Prefilled-Rows": str(summary["prefilled_rows"]),
                             "X-Meridian-Required-Blank": str(summary["required_blank"])})


def _rules_work(tenant_id: str, run_id: uuid.UUID, migration_object: Optional[str],
                template: Optional[tuple[bytes, str]]) -> tuple[str, dict, dict, list[str]]:
    """(target system, staging fields, cockpit_mandatory, gaps) for generating the target's rules: the object's
    staging tables read from the target, and the fields the project's Cockpit template marks mandatory."""
    from api.services.migration import cockpit_templates as ct
    from api.services.migration.workbook_formats import WorkbookError
    from workers.db import get_sync_engine, tenant_session

    with tenant_session(get_sync_engine(), tenant_id) as s:
        run = _run(s, tenant_id, run_id, need_target=False)
        found = _discover(s, tenant_id, run, migration_object)
        if not found["available"]:
            raise HTTPException(status_code=409, detail="/1LT/DS_MAPPING is not in the target system.")
    mandatory: dict[str, list[str]] = {}
    gaps: list[str] = []
    if template:
        try:
            mandatory, gaps = ct.cockpit_mandatory(ct.from_template(*template), found["mapping"])
        except WorkbookError as e:
            raise HTTPException(status_code=422, detail=str(e))
    staging = {t: [f.__dict__ for f in fs] for t, fs in found["tables"].items()}
    return str(run.dest_system_id), staging, mandatory, gaps


class StagingRulesOut(BaseModel):
    """POST /systems/{id}/target-rules's answer with the staging tables read and the template's mandatory fields."""
    model_config = ConfigDict(extra="allow")
    summary: dict
    gaps: list[str]
    system_id: str
    staging_tables: int
    mandatory: int


@router.post("/runs/{run_id}/staging/target-rules", response_model=StagingRulesOut)
async def staging_target_rules(
    run_id: uuid.UUID,
    request: Request,
    template: Optional[UploadFile] = File(None),
    migration_object: Optional[str] = Form(None, max_length=120),
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    role: str = Depends(require_permission("manage_systems", scope=scope_from_path)),
):
    """Generate the run's target system's rules (POST /systems/{id}/target-rules) with the Migration Cockpit object's
    staging tables read from the target and, when the project's Cockpit template is sent, the fields its Field List
    marks mandatory. Reads the target only; the rules are stored per system and judge every staging dry run."""
    from api.routes.sf_target_rules import StagingField, TargetRulesBody, generate_target_rules

    tpl = (await _read_workbook(template), template.filename or "template.xml") if template else None
    await _set_rls(db, tenant.id)
    sid, staging, mandatory, gaps = await run_in_threadpool(_rules_work, str(tenant.id), run_id, migration_object, tpl)
    body = TargetRulesBody(cockpit_mandatory=mandatory,
                           staging={t: [StagingField(**f) for f in fs] for t, fs in staging.items()})
    out = await generate_target_rules(sid, body, request, db, tenant, role)
    return {**out, "system_id": sid, "staging_tables": len(staging), "gaps": sorted(set(out["gaps"]) | set(gaps)),
            "mandatory": sum(len(v) for v in mandatory.values())}


@router.post("/runs/{run_id}/staging/template/cockpit-file", response_class=Response)
async def staging_cockpit_file(
    run_id: uuid.UUID,
    filled: UploadFile = File(...),
    template: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("export", scope=scope_from_path)),
):
    """The filled collection workbook written into the project's Cockpit template, in the template's own format:
    the file to upload in the Migration Cockpit. A formula or Excel error is refused with its cell."""
    import re

    from api.services import sf_roundtrip as rt
    from api.services.migration import cockpit_templates as ct
    from api.services.migration.workbook_formats import WorkbookError, media_type

    data, tpl = await _read_workbook(filled), await _read_workbook(template)
    name = template.filename or "template.xml"
    try:
        out, ext = await run_in_threadpool(ct.to_cockpit, data, tpl, name, filled.filename or "filled.xlsx")
    except rt.InvalidValues as e:
        raise HTTPException(status_code=422, detail={"message": str(e), "cells": e.rows[:200]})
    except (rt.RoundTripError, WorkbookError) as e:
        raise HTTPException(status_code=422, detail=str(e))
    stem = re.sub(r"[^A-Za-z0-9._-]", "_", name.rsplit(".", 1)[0]) or "cockpit"
    return Response(out, media_type=media_type(ext),
                    headers={"Content-Disposition": f"attachment; filename={stem}_filled.{ext}"})


def _move_reconcile(s, tenant_id: str, run, pack_id: str) -> tuple[Optional[dict], Optional[str]]:
    """(the move slice's read-back, a note when there is none): the run's cleaned tables through the pack to the
    target map's rows, read back from the target's own tables after the Cockpit's Execute (move_join.reconcile)."""
    from api.routes import sap_load_reconcile as slr
    from api.services.migration import mapping_packs as mp
    from api.services.migration import move_join as mj
    from api.services.migration.export import load_run_tables
    from sap import ddic_target_rules

    pack = _pack(s, tenant_id, pack_id)
    if mj.target_of(pack) not in mj.OBJECTS:
        return None, "The pack's target map has no move read-back."
    if not run.dest_system_id:
        return None, "The run has no target system."
    tables = load_run_tables(s, run)[0]
    config = ddic_target_rules.config_rows(s, str(run.dest_system_id))
    rows = mp.apply(pack, {t: tables[t] for t in mp.source_tables(pack) if t in tables}, config=config)["rows"]
    release = s.execute(text("SELECT system_type FROM sap_systems WHERE tenant_id = :t AND id = :s"),
                        {"t": tenant_id, "s": str(run.dest_system_id)}).scalar() or "ecc6"
    conn = slr._connect(s, tenant_id, str(run.dest_system_id))
    try:
        got = mj.reconcile(pack, conn, rows, release)
    finally:
        if hasattr(conn, "close"):
            conn.close()
    return ({"pack": pack_id, **got} if got else None), None


def _reconcile_work(tenant_id: str, run_id: uuid.UUID, filled: Optional[tuple[bytes, str]], by: Optional[str],
                    pack_id: Optional[str] = None) -> dict:
    """Slice P1.5's staging reconciliation of what was loaded (the run's cleaned tables, or the filled workbook),
    stored on the run (migration_runs.staging_reconcile) so the screen shows it again. With a move slice's
    ``pack_id``, the slice's read-back of the target's own tables too (``move``; from the run's cleaned tables)."""
    import json
    from datetime import datetime, timezone

    from api.routes import sap_load_reconcile as slr
    from workers.db import get_sync_engine, tenant_session

    with tenant_session(get_sync_engine(), tenant_id) as s:
        run = _run(s, tenant_id, run_id)
        tables = _filled_tables(run_id, filled) if filled else None
        res = slr._staging(s, tenant_id, str(run_id), tables)
        out = {**slr._public(res), "source": "filled" if filled else "run", "by": by,
               "at": datetime.now(timezone.utc).isoformat()}
        if pack_id:
            out["move"], out["move_note"] = _move_reconcile(s, tenant_id, run, pack_id)
        s.execute(text("UPDATE migration_runs SET staging_reconcile = CAST(:j AS jsonb) WHERE id = :r AND tenant_id = :t"),
                  {"j": json.dumps(out, default=str), "r": run_id, "t": tenant_id})
        s.commit()
        return out


@router.post("/runs/{run_id}/staging/reconcile", response_model=StagingReconcileOut)
async def staging_reconcile(
    run_id: uuid.UUID,
    request: Request,
    filled: Optional[UploadFile] = File(None),
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("apply", scope=scope_from_path)),
    pack: Optional[str] = Form(None, max_length=120),
):
    """After a staging load: read the staging tables back by their DDIC key and compare each record with what was
    sent (send the filled workbook when that was loaded). With a move slice's ``pack``, also the slice's read-back
    of the target's own tables after the Cockpit's Execute (totals for finance and documents, masters otherwise).
    Reads only; the result is kept on the run."""
    f = await _filled_upload(filled) if filled else None
    await _set_rls(db, tenant.id)
    me = current_user_id(request)
    out = await run_in_threadpool(_reconcile_work, str(tenant.id), run_id, f, str(me) if me else None, pack)
    await _audit(db, tenant, request, "staging_reconcile", run_id, 200,
                 {"source": out["source"], **{k: out["summary"].get(k) for k in ("records", "found", "missing")}})
    await db.commit()
    return out


@router.get("/runs/{run_id}/staging/reconcile", response_model=StagingReconcileResultOut)
async def staging_reconcile_result(
    run_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("view", scope=scope_from_path)),
):
    """The last staging reconciliation kept on the run; ``result`` is null before the first one."""
    await _set_rls(db, tenant.id)
    row = (await db.execute(text("SELECT staging_reconcile FROM migration_runs WHERE id = :r AND tenant_id = :t"),
                            {"r": run_id, "t": str(tenant.id)})).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Run not found.")
    return {"result": row[0]}


def _order_work(tenant_id: str, run_id: uuid.UUID, pack_id: str, move_object: Optional[str]) -> dict:
    from api.services.migration import move_join as mj
    from workers.db import get_sync_engine, tenant_session

    with tenant_session(get_sync_engine(), tenant_id) as s:
        run = s.execute(text("SELECT id, dest_system_id FROM migration_runs WHERE id = :r AND tenant_id = :t"),
                        {"r": run_id, "t": tenant_id}).fetchone()
        if run is None:
            raise HTTPException(status_code=404, detail="Run not found.")
        pack = _pack(s, tenant_id, pack_id)
        ref = _move_ref(pack, move_object)
        got = mj.object_order(pack, _loaded(s, tenant_id, run.dest_system_id))
    if got is None:
        raise HTTPException(status_code=409, detail="The pack's target map is not one of the SAP move slices.")
    missing: list[dict] = next((o["missing"] for o in got["objects"] if o["ref"] == ref), [])
    return {"pack": pack_id, **got, "object": ref, "missing": missing}


@router.get("/runs/{run_id}/staging/move-order", response_model=MoveOrderOut)
async def staging_move_order(
    run_id: uuid.UUID,
    pack: str = Query(..., max_length=120),
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("view", scope=scope_from_path)),
    move_object: Optional[str] = Query(None, max_length=120),
):
    """The cross-object load order of a move slice's pack (the slice's load_order lifted to its Migration Cockpit
    objects, with the other slices' objects it needs), the objects Meridian has loaded into the staging tables of
    the run's target so far, and the prerequisites ``move_object`` still misses. Reads Meridian only."""
    await _set_rls(db, tenant.id)
    return await run_in_threadpool(_order_work, str(tenant.id), run_id, pack, move_object)
