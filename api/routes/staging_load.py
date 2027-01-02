"""Load a migration run's cleaned records into Migration Cockpit staging tables of its target system.

Three staging paths (staging_load's module docstring; ``PATHS``). ``cockpit_file``, the default, writes nothing to SAP:
the approved filled workbook goes into the project's own Cockpit template, which the customer uploads in the Cockpit.
``hana_sql`` inserts into the remote SAP HANA staging schema (S/4HANA on premise, and S/4HANA Cloud Public Edition
through SAP_COM_0678). ``function_module`` is the legacy customer function module: off by default, not certifiable.

GET  /api/v1/migration/runs/{run_id}/staging/paths the three paths for the run's target: which is available, why not,
                                                   which is certifiable, and the default. Reads Meridian only.
GET  /api/v1/migration/runs/{run_id}/staging       dry run: staging tables read from the target (the SAP HANA staging
                                                   schema for ``hana_sql``, the DDIC otherwise), the suggested table
                                                   for each load table, and the validation of each. No write to SAP.
                                                   Keeps the rows' sha256 (staging_load.rows_sha256) and counts on the
                                                   run (migration_runs.staging_filled): what a second user approves.
POST /api/v1/migration/runs/{run_id}/staging/load  explicit load on ``path`` hana_sql (default) or function_module.
                                                   ``testrun`` (the default) writes nothing: SQL inserts and rolls back,
                                                   the function module gets IV_TESTRUN='X'; it runs in the request. A
                                                   real load is queued for the worker (202 and the job, as POST
                                                   /api/v1/runs/{run_id}/load/staging/load with the dry run's sha256),
                                                   which sends the payload the dry run kept. Any call needs
                                                   MERIDIAN_LIVE_WRITEBACK_ENABLED, a non-sandbox tenant, a target that
                                                   is not PRD, differs from the source and is flagged as a migration
                                                   target (check_safety), and a target that answers a ping
                                                   (auth_preflight). A real load also needs a second user's approval of
                                                   exactly these rows (the dry run's rows_sha256, checked again on the
                                                   rows sent). It validates and test-runs every table first; any
                                                   failure stops the load before the first write, and the SQL path
                                                   commits all tables in one transaction or none.
POST /api/v1/migration/runs/{run_id}/staging/template
                                                   slice P1.3: the data-collection workbook of a migration object, laid
                                                   out as the project's Cockpit template when one is sent, else as the
                                                   object's staging tables read from the target (read only, never a PRD
                                                   system); help, DDIC dropdowns and the run's rows prefilled.
POST /api/v1/migration/runs/{run_id}/staging/template/cockpit-file
                                                   path cockpit_file: the approved filled workbook written into the
                                                   Cockpit template, in its own format: the file the customer uploads
                                                   in the Migration Cockpit. Needs a second user's approval of the
                                                   workbook's bytes on the run's target (live_write_gate.check_handoff);
                                                   answers the file's sha256 (X-Meridian-File-Sha256) and audits it.
POST /api/v1/migration/runs/{run_id}/staging/target-rules
                                                   the P1 join-up: the target's rules (POST /systems/{id}/target-rules)
                                                   generated with the object's staging tables read from the target and
                                                   the mandatory fields of the project's Cockpit template, when sent.
POST /api/v1/migration/runs/{run_id}/staging/filled[/load]
                                                   a filled collection workbook of this run, dry run or test run / load,
                                                   through the same checks and guards as the run's cleaned tables.
                                                   The dry run keeps the workbook's sha256 on the run; a real load
                                                   needs an approval that names those bytes (check_workbook_approval).
                                                   With the project's Cockpit ``template`` the dry run checks the
                                                   workbook against the template's Field List and connects to nothing:
                                                   the cockpit_file path of a target Meridian cannot reach.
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
from typing import Any, Literal, Optional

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
from api.services.step_up import require_step_up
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
    # the live path; the legacy function module is never the default (PATHS)
    path: Literal["hana_sql", "function_module"] = "hana_sql"


StagingPath = Literal["cockpit_file", "hana_sql", "function_module"]
PATHS: tuple[str, ...] = ("cockpit_file", "hana_sql", "function_module")
DEFAULT_PATH = "cockpit_file"


class StagingPathOut(BaseModel):
    id: StagingPath
    available: bool
    reason: Optional[str] = Field(None, description="Why the path cannot be used now, in the user's words")
    certifiable: bool = Field(description="An SAP-documented way to fill staging tables (KBA 3588725)")
    writes: bool = Field(description="Meridian itself writes to SAP on this path")
    source: str = Field(description="Where SAP documents the path, or why it is not SAP's")
    interface: Optional[str] = Field(None, description="The sap/interfaces.yaml entry the path calls")
    unverified: list[str] = Field(default_factory=list, description="What of the path is not verified")


class StagingPathsOut(BaseModel):
    """The staging paths for the run's target: what each needs, which is available, and the default."""
    default: StagingPath
    target: Optional[dict[str, Any]] = Field(None, description="id, name, system_type, environment of the target")
    staging_db: Optional[dict[str, Any]] = Field(None, description="The target's staging schema, no password")
    driver_installed: bool
    paths: list[StagingPathOut]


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
    path: Optional[str] = None
    rows_sha256: Optional[str] = None
    finish: Optional[dict[str, Any]] = None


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


def _ledger(tenant_id: str, run_id: Any, results: list[dict], pack: Optional[str], move_object: Optional[str],
            payload_sha256: Optional[str], by: Optional[str], path: Optional[str] = None,
            job_id: Optional[str] = None) -> None:
    """A real staging load in the load ledger (load_records, destination ``staging``): one row per staging table it
    reached, with its status, rows, path and move object, the approved payload and the job. The writer reports per
    table, so the table is the grain. Never fails the load, which already ran: the job and its audit row keep the
    same results."""
    import logging

    from api.services.migration import load_ledger
    from workers.db import get_sync_engine, tenant_session
    rows = [{"object": r["table"], "key": f"table:{r['table']}", "op": "staging_load", "status": r.get("status") or
             "unknown", "message": r.get("reason"), "detail": {"grain": "table", "rows": r.get("rows"), "path": path,
                                                              "move_object": move_object, "pack": pack, "by": by}}
            for r in results if r.get("table")]
    try:
        with tenant_session(get_sync_engine(), tenant_id) as s:
            load_ledger.store(s, tenant_id, run_id, "staging", rows, payload_sha256=payload_sha256, job_id=job_id)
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


def _found(conn: Any, migration_object: Optional[str]) -> dict:
    """staging_load.discover's answer from wherever the staging tables are read: the SAP HANA staging schema
    (staging_hana.HanaStaging) or the target's DDIC over RFC."""
    from api.services.migration import staging_load as sl

    if hasattr(conn, "staging_tables"):
        return conn.staging_tables(migration_object)
    if not hasattr(conn, "call"):
        raise HTTPException(status_code=409, detail="Staging tables need an RFC connection to the target, or its SAP "
                                                    "HANA staging schema (Systems, staging database). The Cockpit's "
                                                    "own template file needs neither.")
    return sl.discover(conn, migration_object)


def _template_found(template: tuple[bytes, str]) -> dict:
    """The filled workbook's sheets as the project's Cockpit template's Field List states them (type, length,
    mandatory): the cockpit_file dry run that connects to nothing."""
    from api.services.migration import cockpit_templates as ct
    from api.services.migration import staging_load as sl
    from api.services.migration.workbook_formats import WorkbookError

    try:
        sheets = ct.from_template(*template)
    except WorkbookError as e:
        raise HTTPException(status_code=422, detail=str(e))
    kind = {"DATE": "DATS", "NUMBER": "DEC"}
    return {"available": True, "mapping": [], "tables": {
        sh.name: [sl.StagingField(c.id, c.mandatory, kind.get((c.type or "").upper(), "CHAR"), c.max_length)
                  for c in sh.columns] for sh in sheets}}


def _checks(s: Any, tenant_id: str, run: Any, found: dict, tables: dict, chosen: dict[str, str], filled: bool,
            pack_id: Optional[str], move_object: Optional[str], transport: str = "tab512",
            rules: bool = True) -> tuple[dict, dict, dict]:
    """(the dry run's answer, load table -> staging table, staging tables) on the staging tables ``found``. Reads
    only. ``transport``: how the rows travel (staging_load.validate). ``rows_sha256`` names the rows as sent."""
    from api.config import settings
    from api.services.migration import staging_load as sl

    if not found["available"]:
        raise HTTPException(status_code=409, detail=f"{sl.MAPPING_TABLE} is not in the target system.")
    staging = found["tables"]
    pick = {**sl.suggest({t: list(df.columns) for t, df in tables.items()}, staging),
            **{k: v for k, v in chosen.items() if k in tables}}
    if not rules:  # a template's sheets pair with the workbook's sets by name
        pick = {t: t for t in tables if t in staging}
    unknown = [v for v in pick.values() if v not in staging]
    if unknown:
        raise HTTPException(status_code=422, detail=f"Not a staging table of this object: {unknown[0]}")
    checks = [{"table": t, "staging_table": st, **sl.validate(tables[t], staging[st], transport)}
              for t, st in pick.items()]
    tr: dict = {"rules": 0, "tables": {}, "not_run": 0,
                "note": "Checked against the Cockpit template's Field List; the target's rules need its staging tables."}
    if rules and run.dest_system_id:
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
           "function": settings.staging_load_function or None, "results": [],
           "rows_sha256": sl.rows_sha256([(st, tables[t], staging[st]) for t, st in pick.items()])}
    if pack_id:
        out["move"] = _move_checks(s, tenant_id, run, pack_id, move_object, filled)
        cons = out["move"]["consistency"]
        out["ok"] = out["ok"] and not (cons and cons["errors"])
    return out, pick, staging


def _staging_db(s: Any, tenant_id: str, system_id: Any) -> tuple[dict, Any, str]:
    """(the target's row, its staging schema, the decrypted password) for the hana_sql path; 409 without one."""
    from api.services.credential_store import decrypt_password
    from api.services.migration import staging_hana as sh

    row = s.execute(text("SELECT id, system_type, interface_policy, staging_db FROM sap_systems "
                         "WHERE id = :s AND tenant_id = :t"), {"s": str(system_id), "t": tenant_id}).mappings().first()
    cfg = sh.StagingDatabase.of(dict(row["staging_db"] or {})) if row else None
    if row is None or cfg is None:
        raise HTTPException(status_code=409, detail="The target has no SAP HANA staging schema. Set it under "
                                                    "Systems (staging database), or hand the Cockpit its own "
                                                    "template file.")
    return dict(row), cfg, decrypt_password(tenant_id, row["staging_db"].get("password_encrypted") or "")


def _hana(s: Any, tenant_id: str, system_id: Any, write: Optional[dict] = None) -> Any:
    """A connection to the target's SAP HANA staging schema, guarded by its interface policy (the register's
    hana.staging_schema.sql), counted under the database user. ``write``: the staging part of the target's write
    credential ({staging_user, staging_password}, handed over by the live-write gate), which a test run or load logs
    on with; without it (dry runs, reads) the staging schema's own read user."""
    import dataclasses

    from api.services.migration import staging_hana as sh
    from sap.interface_register import InterfaceGuard

    row, cfg, password = _staging_db(s, tenant_id, system_id)
    if write is not None:
        cfg, password = dataclasses.replace(cfg, user=write["staging_user"]), write["staging_password"]
    guard = InterfaceGuard(row["system_type"] or "")
    guard.bind(row.get("interface_policy") or "", cfg.user)
    return sh.connect(cfg, password, guard)


def _connect(s: Any, tenant_id: str, run: Any, path: Optional[str]) -> Any:
    """What a dry run reads the staging tables from: the SAP HANA staging schema on hana_sql, the target's DDIC over
    RFC on function_module; on cockpit_file (or none) the staging schema when the target has one and the driver is
    installed, else RFC."""
    from api.services.golden_writeback import connect_system
    from api.services.migration import staging_hana as sh

    if path == "hana_sql":
        return _hana(s, tenant_id, run.dest_system_id)
    if path != "function_module" and sh.driver_installed():
        has = s.execute(text("SELECT staging_db IS NOT NULL FROM sap_systems WHERE id = :s AND tenant_id = :t"),
                        {"s": str(run.dest_system_id), "t": tenant_id}).scalar()
        if has:
            return _hana(s, tenant_id, run.dest_system_id)
    return connect_system(s, tenant_id, str(run.dest_system_id))


def _transport(path: Optional[str]) -> str:
    return {"hana_sql": "sql", "function_module": "tab512"}.get(path or "", "file")


def _work(tenant_id: str, run_id: uuid.UUID, migration_object: Optional[str], chosen: dict[str, str],
          mode: str, filled: Optional[tuple[bytes, str]] = None, pack_id: Optional[str] = None,
          move_object: Optional[str] = None, starter: Optional[str] = None, path: Optional[str] = "hana_sql",
          template: Optional[tuple[bytes, str]] = None, rows: Optional[dict] = None,
          sha: Optional[str] = None) -> dict:
    """mode: dry (validate only), test (a test run: nothing kept), load (validate, test-run, then write). ``path``:
    the staging path (PATHS); a dry run on cockpit_file reads the staging tables wherever it can, or, with the
    project's Cockpit ``template``, connects to nothing. ``filled``: a filled collection workbook of this run (slice
    P1.3) loaded in place of the run's cleaned tables. ``pack_id``: a move slice's pack (M1-M5): its consistency
    errors block the test run and the load as the target rules' do. A test run or load reaches the target only
    through the live-write gate (api/services/live_write_gate.py), and a load only with the approval of exactly the
    rows it sends: the workbook's bytes, or the rows_sha256 the run's dry run kept, computed again here. The worker
    (send_job) passes the approved ``rows`` (staging table to frame, staging_load.rows_frames) and their ``sha``: the
    payload the dry run kept, sent in place of the run's tables as they are now. A dry run of the run's tables
    answers the rows' document under ``_payload``, for the route to keep (_keep_payload)."""
    from api.config import settings
    from api.services import live_write_gate as gate
    from api.services.migration import staging_hana as sh
    from api.services.migration import staging_load as sl
    from api.services.migration.export import load_run_tables
    from sap.base import SAPConnectorError
    from sap.interface_register import InterfacePolicyError
    from workers.db import get_sync_engine, tenant_session

    with tenant_session(get_sync_engine(), tenant_id) as s:
        run = _run(s, tenant_id, run_id, need_target=not (mode == "dry" and template))
        if rows is not None:
            tables, chosen = rows, {t: t for t in rows}
        else:
            tables = _filled_tables(run_id, filled) if filled else load_run_tables(s, run)[0]
        try:
            if mode == "dry":
                if template:
                    out = _checks(s, tenant_id, run, _template_found(template), tables, chosen, bool(filled), pack_id,
                                  move_object, "file", rules=False)[0]
                    return {**out, "path": "cockpit_file"}
                conn = _connect(s, tenant_id, run, path)
                try:
                    out, pick, staging = _checks(s, tenant_id, run, _found(conn, migration_object), tables, chosen,
                                                 bool(filled), pack_id, move_object, _transport(path))
                    if not filled:
                        out["_payload"] = sl.rows_doc([(st, tables[t], staging[st]) for t, st in pick.items()])
                    return {**out, "path": path or DEFAULT_PATH}
                finally:
                    if hasattr(conn, "close"):
                        conn.close()
            source = _system(s, run.source_system_id)
            why = sl.target_refusal(source, _system(s, run.dest_system_id), write=True)
            if why:
                raise gate.LiveWriteRefused(409, why, "target")
            kind = "staging_testrun" if mode == "test" else ("staging_workbook" if filled else "staging_load")
            if filled:
                sha = hashlib.sha256(filled[0]).hexdigest()
            elif mode == "load" and sha is None:  # the rows the approver saw: the run's last dry run, checked below
                sha = ((s.execute(text("SELECT staging_filled FROM migration_runs WHERE id = :r AND tenant_id = :t"),
                                  {"r": run_id, "t": tenant_id}).scalar() or {}).get("sha256"))
            approval = None if mode == "test" else gate.load_approval(s, tenant_id, run_id, sha)
            connect = (lambda p: _hana(s, tenant_id, run.dest_system_id, p)) if path == "hana_sql" else None
            with gate.opened(s, kind, tenant_id, target_id=run.dest_system_id, subject=str(run_id), source=source,
                             approval=approval, starter=starter, content_sha256=sha, connect=connect,
                             credential="staging" if path == "hana_sql" else "sap") as conn:
                out, pick, staging = _checks(s, tenant_id, run, _found(conn, migration_object), tables, chosen,
                                             bool(filled), pack_id, move_object, _transport(path))
                out["path"] = path
                if not out["ok"]:  # the checks block it: their findings, and nothing is sent
                    return out
                if mode == "load" and not filled and out["rows_sha256"] != sha:
                    raise gate.LiveWriteRefused(409, gate.CONTENT_CHANGED, "approval")
                writer: sl.StagingWriter = (
                    sh.HanaSqlWriter(conn, frozenset(staging)) if path == "hana_sql"
                    else sl.FunctionModuleWriter(conn, settings.staging_load_function))
                tests = [writer.write(st, tables[t], staging[st], testrun=True) for t, st in pick.items()]
                out["results"] = tests
                if mode == "test" or any(r["status"] not in ("checked", "skipped") for r in tests):
                    return out
                out["results"] = []
                for t, st in pick.items():
                    r = writer.write(st, tables[t], staging[st], testrun=False)
                    out["results"].append(r)
                    if r["status"] != "written":
                        break  # the SQL path rolls every table back in finish; the function module cannot
                ok = all(r["status"] == "written" for r in out["results"])
                out["finish"] = writer.finish(ok)
                if out["finish"].get("rolled_back"):
                    out["results"] = [{**r, "status": "rolled_back", "rows": 0} if r["status"] == "written" else r
                                      for r in out["results"]]
                return out
        except InterfacePolicyError as e:  # refused before it was sent: the system's clean-core policy
            raise HTTPException(status_code=409, detail=str(e)[:600])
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


def _rows_record(out: dict, by: Optional[str], prev: Optional[dict]) -> dict:
    """What migration_runs.staging_filled keeps of the run's cleaned records' dry run, for its approver: the rows'
    sha256 (staging_load.rows_sha256), who ran it and when, rows per table and the findings counts; never a value."""
    from datetime import datetime, timezone

    sha = out["rows_sha256"]
    checks = out.get("checks") or []
    name = "Cleaned records: " + ", ".join(f"{c['staging_table']} {int(c.get('rows') or 0)}" for c in checks)
    return {"sha256": sha, "name": name[:200], "by": by, "source": "run",
            "at": prev["at"] if prev and prev.get("sha256") == sha else datetime.now(timezone.utc).isoformat(),
            "tables": {c["staging_table"]: int(c.get("rows") or 0) for c in checks}, "ok": bool(out.get("ok")),
            "checks_failed": sum(1 for c in checks if not c.get("ok")),
            "target_errors": sum(int(c.get("target_errors") or 0) for c in checks),
            "target_warnings": sum(int(c.get("target_warnings") or 0) for c in checks)}


async def _keep(db: AsyncSession, tenant: Tenant, request: Request, run_id: uuid.UUID, rec: dict, action: str) -> None:
    """Keep a dry run's record on the run (what the approver sees and approves) and audit it."""
    import json

    await db.execute(text("UPDATE migration_runs SET staging_filled = CAST(:j AS jsonb) WHERE id = :r AND tenant_id = :t"),
                     {"j": json.dumps(rec), "r": run_id, "t": str(tenant.id)})
    await _audit(db, tenant, request, action, run_id, 200,
                 {k: rec[k] for k in ("sha256", "name", "ok", "checks_failed", "target_errors")})


async def _prev(db: AsyncSession, tenant: Tenant, run_id: uuid.UUID) -> Optional[dict]:
    return (await db.execute(text("SELECT staging_filled FROM migration_runs WHERE id = :r AND tenant_id = :t"),
                             {"r": run_id, "t": str(tenant.id)})).scalar()


def _keep_payload(tenant_id: str, run_id: uuid.UUID, data: bytes, sha: str, by: Optional[str], n: int) -> None:
    """Keep what a dry run checked as the load's payload (load_payloads, destination ``staging``), under the sha256
    its approver approves: the filled workbook's bytes, or the rows' document (staging_load.rows_doc). The approval
    pins it; the worker sends exactly it (send_job)."""
    from api.services.migration import load_ledger
    from workers.db import get_sync_engine, tenant_session

    with tenant_session(get_sync_engine(), tenant_id) as s:
        load_ledger.put_raw(s, tenant_id, run_id, "staging", data, sha, by, n)
        s.commit()


@router.get("/runs/{run_id}/staging", response_model=StagingReportOut, response_model_exclude_unset=True)
async def staging_dry_run(
    run_id: uuid.UUID,
    request: Request,
    migration_object: Optional[str] = Query(None, max_length=120),
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("export", scope=scope_from_path)),
    pack: Optional[str] = Query(None, max_length=120),
    move_object: Optional[str] = Query(None, max_length=120),
    path: Optional[StagingPath] = Query(None, description="The staging path the rows are checked for (PATHS)"),
):
    """Dry run: reads the staging metadata from the target (its SAP HANA staging schema on hana_sql) and validates
    the run's load tables for the chosen path. Writes nothing to the target. Keeps the rows' sha256 and counts on the
    run (``rows_sha256``): what a second user approves, and the only rows a load then sends. With a move slice's
    ``pack``, its consistency checks run too (``move``) and their findings become record issues of the run's source
    (``move.issues``); with ``move_object`` the prerequisites that object still misses are listed."""
    await _set_rls(db, tenant.id)
    out = await run_in_threadpool(_work, str(tenant.id), run_id, migration_object, {}, "dry", None, pack, move_object,
                                  None, path)
    me = current_user_id(request)
    rec = _rows_record(out, str(me) if me else None, await _prev(db, tenant, run_id))
    await run_in_threadpool(_keep_payload, str(tenant.id), run_id, out.pop("_payload"), rec["sha256"], rec["by"],
                            sum(rec["tables"].values()))
    await _keep(db, tenant, request, run_id, rec, "staging_rows_check")
    await db.commit()
    return out


def _path_refusal(path: str, testrun: bool) -> Optional[str]:
    """Why a live path cannot be used on this server, before anything is read; None when it can."""
    from api.config import settings
    from api.services.migration import staging_hana as sh

    if path == "function_module" and not settings.staging_load_function:
        return ("The legacy staging function module is off: no MERIDIAN_STAGING_LOAD_FUNCTION is configured. It is "
                "not certifiable; hand the Cockpit its own template file, or load by SQL into the staging schema.")
    if path == "hana_sql" and not sh.driver_installed():
        return sh.DRIVER_MISSING
    return None


@refused_as_http
async def _guarded(db: AsyncSession, tenant: Tenant, request: Request, run_id: uuid.UUID, testrun: bool,
                   migration_object: Optional[str], tables: dict[str, str],
                   filled: Optional[tuple[bytes, str]] = None, pack: Optional[str] = None,
                   move_object: Optional[str] = None, path: str = "hana_sql") -> dict:
    """A test run or load behind every guard: the server flag, the path, the sandbox and, for a real load, a step-up
    of the person within five minutes (api/services/step_up.py). A test run runs here and answers its report; a real
    load is queued for the worker (``start``: the four-eyes approval of exactly these rows or this workbook, then a
    job) and answers the job. The worker adds check_safety, the PRD refusal, auth_preflight, the run's lock and the
    rows' hash checked again on what it sends (send_job)."""
    if not testrun:
        await require_step_up(request)
    from api.services import live_write_gate as gate

    await _set_rls(db, tenant.id)
    if not testrun:
        if filled:
            sha = hashlib.sha256(filled[0]).hexdigest()
        else:  # the rows of the run's last dry run, which its approver approved
            gate.require_enabled("staging_load")
            prev = await _prev(db, tenant, run_id) or {}
            if prev.get("source") != "run" or not prev.get("sha256"):
                raise HTTPException(status_code=409, detail="No dry run of the run's cleaned records is waiting for "
                                                            "a load: run the dry run, and have a second user approve "
                                                            "those exact records.")
            sha = prev["sha256"]
        return await start(db, tenant, request, run_id, sha, path, migration_object, tables, pack, move_object,
                           filled)
    gate.require_enabled("staging_testrun")
    if why := _path_refusal(path, testrun):
        raise HTTPException(status_code=409, detail=why)
    if await gate.admit(db, tenant.id, "staging_testrun", str(run_id)):
        await db.commit()
        return {"status": "skipped", "reason": "sandbox"}
    me = str(current_user_id(request) or "") or None
    out = await run_in_threadpool(_work, str(tenant.id), run_id, migration_object, tables, "test", filled, pack,
                                  move_object, me, path)
    await run_in_threadpool(_store_log, str(tenant.id), run_id, out["results"])
    move = out.get("move") or {}
    await _audit(db, tenant, request, "staging_testrun", run_id, 200,
                 {"by": me, "migration_object": migration_object, "source": out["source"],
                  "path": path, "pack": pack, "move_object": move.get("object"), "written": False,
                  "workbook_sha256": hashlib.sha256(filled[0]).hexdigest() if filled else None,
                  "rows_sha256": out.get("rows_sha256"), "finish": out.get("finish"),
                  "results": [{k: r.get(k) for k in ("table", "status", "rows", "reason")} for r in out["results"]]})
    await db.commit()
    return out


async def start(db: AsyncSession, tenant: Tenant, request: Request, run_id: uuid.UUID, sha: str, path: str,
                migration_object: Optional[str], tables: dict[str, str], pack: Optional[str],
                move_object: Optional[str], filled: Optional[tuple[bytes, str]] = None) -> dict:
    """Queue a real staging load of the approved payload ``sha`` (POST /api/v1/runs/{id}/load/staging/load and the
    old staging routes): the path available on this server, then the load family's request-time gate (the server
    flag, the sandbox, four eyes on exactly this payload: api/routes/loads.py ``start_load``), then a job the worker
    runs (workers/tasks/run_destination_load.py). The payload is the one the dry run kept; a workbook sent here is
    kept under its sha256 when it is not yet. Answers {status: queued, job_id} or {status: skipped} (sandbox)."""
    from api.routes import loads
    from api.services.migration import destinations as dst

    if why := _path_refusal(path, False):
        raise HTTPException(status_code=409, detail=why)
    options = {"path": path, "migration_object": migration_object, "tables": tables or {}, "pack": pack,
               "move_object": move_object}

    def work(tenant_id: str, rid: Any, data: Optional[tuple[bytes, str]], starter: Optional[str]) -> dict:
        return _enqueue(tenant_id, rid, sha, options, starter, data)
    return await loads.start_load(db, tenant, request, run_id, dst.get("staging"), sha, work, filled,
                                  approval=_load_approval, user=current_user_id, audit=_audit, audit_extra=options)


def _enqueue(tenant_id: str, run_id: Any, sha: str, options: dict, starter: Optional[str],
             filled: Optional[tuple[bytes, str]]) -> dict:
    """The staging load's job: the run's last dry run must be this payload (migration_runs.staging_filled), which is
    kept under its sha256 (a workbook sent with the load is kept now when it is not); then the job is queued."""
    from api.routes import loads
    from api.services.migration import destinations as dst
    from api.services.migration import load_ledger as ledger

    with loads._session(tenant_id) as s:
        run = dst.run_row(s, tenant_id, run_id)
        rec = dict(run.staging_filled or {})
        if rec.get("sha256") != sha:
            raise dst.LoadRefused(409, "This is not the run's last dry run: run the dry run again and have a second "
                                       "user approve it.")
        if filled and not ledger.stored(s, tenant_id, sha):
            ledger.put_raw(s, tenant_id, run_id, "staging", filled[0], sha, starter, sum((rec.get("tables") or {})
                                                                                          .values()))
        if not ledger.stored(s, tenant_id, sha):
            raise dst.LoadRefused(409, dst.NOT_STORED)
        opts = {**options, "source": rec.get("source") or "run", "name": rec.get("name") if filled or
                rec.get("source") == "filled" else None}
        return loads.queue(s, tenant_id, run_id, dst.get("staging"), sha, opts, starter)


def send_job(tenant_id: str, run_id: Any, payload: bytes, options: dict, starter: Optional[str],
             job_id: Optional[str]) -> dict:
    """The worker's staging load (CockpitStaging.load): the approved payload, a filled workbook's bytes or the rows'
    document, through ``_work``: validation, a test run of every table, then the write behind the live-write gate
    (the switch, the sandbox, PRD and check_safety, the approval of this payload on the target as it is now, the
    run's lock, auth_preflight). Each table reached goes into load_records with the path and the job; the status is
    ``completed`` when every table was written, else ``stopped`` with the report (checks that block, a failed test
    run, a rolled-back or partial write). A refusal raises LoadRefused with its status."""
    from api.services.migration import destinations as dst
    from api.services.migration import staging_load as sl

    filled = (payload, options.get("name") or "filled.xlsx") if options.get("source") == "filled" else None
    rows = None if filled else sl.rows_frames(payload)
    sha = hashlib.sha256(payload).hexdigest()
    try:
        out = _work(tenant_id, uuid.UUID(str(run_id)), options.get("migration_object"),
                    dict(options.get("tables") or {}), "load", filled, options.get("pack"),
                    options.get("move_object"), starter, options.get("path") or "hana_sql", rows=rows, sha=sha)
    except HTTPException as e:
        d = e.detail
        raise dst.LoadRefused(e.status_code, str(d.get("message") if isinstance(d, dict) else d)) from None
    results = out.get("results") or []
    _store_log(tenant_id, run_id, results)
    move = out.get("move") or {}
    _ledger(tenant_id, run_id, results, options.get("pack"), move.get("object"), sha, starter,
            options.get("path"), job_id)
    done = bool(results) and all(r.get("status") == "written" for r in results)
    return {**out, "status": "completed" if done else "stopped", "written": any(r.get("status") == "written"
                                                                                 for r in results)}


QUEUED = {202: {"description": "A real load, queued: {status: queued, job_id, records_sha256}. The worker sends it; "
                                "GET /api/v1/runs/{run_id}/load/staging/jobs/{job_id} (the Location header) answers "
                                "the job and, when it finishes, this route's report as its result."}}


def _queued(response: Response, run_id: uuid.UUID, out: dict) -> dict:
    """A queued load answers 202 with the job's address; a test run or a sandbox skip answers 200 as before."""
    if out.get("job_id"):
        response.status_code = 202
        response.headers["Location"] = f"/api/v1/runs/{run_id}/load/staging/jobs/{out['job_id']}"
    return out


@router.post("/runs/{run_id}/staging/load", response_model=StagingReportOut, response_model_exclude_unset=True,
             responses=QUEUED)
async def staging_load(
    run_id: uuid.UUID,
    body: StagingLoadIn,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("apply", scope=scope_from_path)),
):
    """A test run of the staging tables on ``path`` (answered here), or the real load (``testrun`` false): queued
    for the worker, as POST /api/v1/runs/{run_id}/load/staging/load does, and answered 202 with the job. SQL into
    the SAP HANA staging schema (the default live path), or the legacy function module. Gated by the server flag,
    the sandbox and four eyes on the rows of the run's last dry run."""
    return _queued(response, run_id, await _guarded(db, tenant, request, run_id, body.testrun, body.migration_object,
                                                    body.tables, None, body.pack, body.move_object, body.path))


KBA_3588725 = "https://userapps.support.sap.com/sap/support/knowledge/en/3588725"


def _paths(tenant_id: str, run_id: uuid.UUID) -> dict:
    """The three staging paths for the run's target (StagingPathsOut). Reads Meridian only."""
    from api.config import settings
    from api.services.connectivity_manager import RFC_SYSTEM_TYPES
    from api.services.migration import staging_hana as sh
    from sap.interface_register import allowed, register, resolve_policy
    from workers.db import get_sync_engine, tenant_session

    with tenant_session(get_sync_engine(), tenant_id) as s:
        run = s.execute(text("SELECT id, dest_system_id FROM migration_runs WHERE id = :r AND tenant_id = :t"),
                        {"r": run_id, "t": tenant_id}).fetchone()
        if run is None:
            raise HTTPException(status_code=404, detail="Run not found.")
        t = s.execute(text("SELECT id, name, system_type, environment, interface_policy, staging_db FROM sap_systems "
                           "WHERE id = :s AND tenant_id = :t"),
                      {"s": str(run.dest_system_id), "t": tenant_id}).mappings().first() if run.dest_system_id else None
    target = dict(t) if t else None
    stype = (target or {}).get("system_type") or ""
    db = sh.StagingDatabase.of((target or {}).get("staging_db"))
    driver = sh.driver_installed()
    live = settings.live_writeback_enabled
    try:
        policy = resolve_policy((target or {}).get("interface_policy"))
    except Exception:  # noqa: BLE001 - a bad deployment setting: the policy refuses, and says so on the load
        policy = "released"
    reg = register()
    cloud = stype == "s4hana_cloud"

    def first(*why: tuple[bool, str]) -> Optional[str]:
        return next((w for bad, w in why if bad), None)

    hana_why = first(
        (target is None, "The run has no target system."),
        (stype not in ("s4hana_onprem", "s4hana_cloud"),
         "SAP documents SQL into a remote SAP HANA staging schema for S/4HANA targets only."),
        (db is None, "The target has no SAP HANA staging schema yet: set it under Systems (staging database)" +
         (", the SAP HANA Cloud schema the Cockpit reaches through SAP_COM_0678." if cloud else ".")),
        (not driver, sh.DRIVER_MISSING),
        (not live, "Live writes are off on this server (MERIDIAN_LIVE_WRITEBACK_ENABLED)."),
        (not allowed(reg.by_id.get(sh.INTERFACE), policy), f"The target's interface policy '{policy}' refuses it."))
    fm = reg.by_id.get("customer.staging_load_function")
    fm_why = first(
        (not settings.staging_load_function, "Off: no MERIDIAN_STAGING_LOAD_FUNCTION is configured (legacy, not "
                                             "certifiable)."),
        (target is None or stype not in RFC_SYSTEM_TYPES, "Needs an RFC target (ECC or S/4HANA on premise)."),
        (not live, "Live writes are off on this server (MERIDIAN_LIVE_WRITEBACK_ENABLED)."),
        (not allowed(fm, policy), f"The target's interface policy '{policy}' refuses customer function modules."))
    unverified_hana = ["hdbcli's connection properties encrypt and sslValidateCertificate and Connection.setautocommit "
                       "are taken from SAP's HANA client reference, not run against SAP HANA here",
                       "SYS.TABLE_COLUMNS and SYS.CONSTRAINTS column names are as the SAP HANA SQL reference gives them"]
    if cloud:
        unverified_hana.insert(0, "SAP_COM_0678 (Migration Cockpit Integration) is cited from KBA 3588725 by the "
                                  "certification research; its setup steps were not verified")
    paths = [
        {"id": "cockpit_file", "available": True, "reason": None, "certifiable": True, "writes": False,
         "source": f"KBA 3588725: XML or CSV template files fill the staging tables ({KBA_3588725})",
         "interface": None,
         "unverified": [] if not cloud else ["The Migrate Your Data template layout was verified on a synthetic "
                                             "template only (api/services/migration/cockpit_templates.py)"]},
        {"id": "hana_sql", "available": hana_why is None, "reason": hana_why, "certifiable": True, "writes": True,
         "source": f"KBA 3588725: SQL into a remote SAP HANA staging schema ({KBA_3588725})",
         "interface": sh.INTERFACE, "unverified": unverified_hana},
        {"id": "function_module", "available": fm_why is None, "reason": fm_why, "certifiable": False, "writes": True,
         "source": "A function module the customer writes: not an SAP-documented way to fill staging tables",
         "interface": "customer.staging_load_function", "unverified": []},
    ]
    return {"default": DEFAULT_PATH, "driver_installed": driver, "paths": paths,
            "staging_db": db.public() if db else None,
            "target": {k: (str(target[k]) if target[k] is not None else None)
                       for k in ("id", "name", "system_type", "environment")} if target else None}


@router.get("/runs/{run_id}/staging/paths", response_model=StagingPathsOut)
async def staging_paths(
    run_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("view", scope=scope_from_path)),
):
    """The staging paths for the run's target: the Cockpit's own template file (the default; Meridian writes nothing
    to SAP), SQL into the remote SAP HANA staging schema, and the legacy customer function module (not certifiable).
    Each says whether it is available, why not, whether it is certifiable and where SAP documents it."""
    await _set_rls(db, tenant.id)
    return await run_in_threadpool(_paths, str(tenant.id), run_id)


async def _filled_upload(filled: UploadFile) -> tuple[bytes, str]:
    return await _read_workbook(filled), filled.filename or "filled.xlsx"


def _workbook_record(data: bytes, name: str, by: Optional[str], out: dict, prev: Optional[dict]) -> dict:
    """What migration_runs.staging_filled keeps of a filled workbook's dry run, for its approver: the sha256 of the
    bytes, the name, who sent it and when, rows per table and the findings counts; never a field value. A re-check of
    the same bytes keeps the first upload's time, so an approval given in between still stands."""
    from datetime import datetime, timezone

    sha = hashlib.sha256(data).hexdigest()
    checks = out.get("checks") or []
    return {"sha256": sha, "name": name[:200], "by": by, "source": "filled",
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
    path: Optional[StagingPath] = Form(None),
    template: Optional[UploadFile] = File(None),
):
    """Dry run of a filled collection workbook of this run: the staging checks and the target rules on its rows,
    in place of the run's cleaned tables, for the chosen ``path``. With the project's Cockpit ``template`` the rows
    are checked against its Field List and nothing is connected to (the cockpit_file path, for a target Meridian
    cannot reach). Writes nothing to the target. Keeps the workbook's sha256 and counts on the run (``workbook``):
    the file a second user approves, and the only one that load approval or the Cockpit file lets through."""
    f = await _filled_upload(filled)
    tpl = (await _read_workbook(template), template.filename or "template.xml") if template else None
    await _set_rls(db, tenant.id)
    out = await run_in_threadpool(_work, str(tenant.id), run_id, migration_object, {}, "dry", f, pack, move_object,
                                  None, path, tpl)
    me = current_user_id(request)
    rec = _workbook_record(f[0], f[1], str(me) if me else None, out, await _prev(db, tenant, run_id))
    await run_in_threadpool(_keep_payload, str(tenant.id), run_id, f[0], rec["sha256"], rec["by"],
                            sum(rec["tables"].values()))
    await _keep(db, tenant, request, run_id, rec, "staging_filled_check")
    await db.commit()
    return {**out, "workbook": rec}


@router.post("/runs/{run_id}/staging/filled/load", response_model=StagingReportOut, response_model_exclude_unset=True,
             responses=QUEUED)
async def staging_filled_load(
    run_id: uuid.UUID,
    request: Request,
    response: Response,
    filled: UploadFile = File(...),
    testrun: bool = Form(True),
    migration_object: Optional[str] = Form(None, max_length=120),
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("apply", scope=scope_from_path)),
    pack: Optional[str] = Form(None, max_length=120),
    move_object: Optional[str] = Form(None, max_length=120),
    path: Literal["hana_sql", "function_module"] = Form("hana_sql"),
):
    """A filled collection workbook of this run into the staging tables (or a test run) on ``path``, behind the same
    guards as the load of its cleaned tables. A real load needs a second user's approval of this workbook's bytes (its
    sha256, kept by the dry run); the run's own approval does not cover it. It is queued for the worker and answered
    202 with the job, as POST /api/v1/runs/{run_id}/load/staging/load with the workbook's sha256 does."""
    f = await _filled_upload(filled)
    return _queued(response, run_id, await _guarded(db, tenant, request, run_id, testrun, migration_object, {}, f,
                                                    pack, move_object, path))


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
    request: Request,
    filled: UploadFile = File(...),
    template: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("export", scope=scope_from_path)),
    _step_up: None = Depends(require_step_up),
):
    """Path cockpit_file, the default hand-off: the approved filled collection workbook written into the project's
    Cockpit template, in the template's own format: the file to upload in the Migration Cockpit. It hands an approved
    file to SAP, so it asks for a step-up like every live send (api/services/step_up.py). The workbook must
    be the one the run last dry-ran, approved by a user other than the one downloading, on the run's target as it is
    now (live_write_gate.check_handoff). Answers the file's sha256 (X-Meridian-File-Sha256) and audits it with the
    workbook's, so the file uploaded in the Cockpit can be traced to the approval. A formula or Excel error is
    refused with its cell."""
    import re

    from api.services import live_write_gate as gate
    from api.services import sf_roundtrip as rt
    from api.services.migration import cockpit_templates as ct
    from api.services.migration.workbook_formats import WorkbookError, media_type
    from workers.db import get_sync_engine, tenant_session

    data, tpl = await _read_workbook(filled), await _read_workbook(template)
    name = template.filename or "template.xml"
    sha = hashlib.sha256(data).hexdigest()
    me = str(current_user_id(request) or "") or None
    await _set_rls(db, tenant.id)

    def handoff() -> None:
        with tenant_session(get_sync_engine(), str(tenant.id)) as s:
            run = _run(s, str(tenant.id), run_id, need_target=False)
            _filled_tables(run_id, (data, filled.filename or "filled.xlsx"))  # made for this run, readable
            gate.check_handoff(s, str(tenant.id), run_id=run_id, target_id=run.dest_system_id, content_sha256=sha,
                               starter=me)

    try:
        await run_in_threadpool(handoff)
    except gate.LiveWriteRefused as e:
        raise HTTPException(status_code=e.status, detail=e.detail)
    try:
        out, ext = await run_in_threadpool(ct.to_cockpit, data, tpl, name, filled.filename or "filled.xlsx")
    except rt.InvalidValues as e:
        raise HTTPException(status_code=422, detail={"message": str(e), "cells": e.rows[:200]})
    except (rt.RoundTripError, WorkbookError) as e:
        raise HTTPException(status_code=422, detail=str(e))
    file_sha = hashlib.sha256(out).hexdigest()
    await _audit(db, tenant, request, "staging_cockpit_file", run_id, 200,
                 {"by": me, "workbook_sha256": sha, "file_sha256": file_sha, "template": name[:200], "format": ext})
    await db.commit()
    stem = re.sub(r"[^A-Za-z0-9._-]", "_", name.rsplit(".", 1)[0]) or "cockpit"
    return Response(out, media_type=media_type(ext),
                    headers={"Content-Disposition": f"attachment; filename={stem}_filled.{ext}",
                             "X-Meridian-File-Sha256": file_sha, "X-Meridian-Workbook-Sha256": sha})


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
