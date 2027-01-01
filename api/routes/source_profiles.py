"""Source profiles (api/services/migration/source_profiles.py): profile an uploaded HR or payroll export or SQLite
database, and dry-run it, or a registered database connection's tables, through a mapping pack against a destination.

A database server is a connection of the external database source (api/routes/external_db.py), which lists its
tables; an uploaded SQLite database is profiled like any file. Nothing here writes to any system. The dry run reads the destination through its catalogue cache (GETs only, as
the collection templates do); the uploaded file is read in memory and not kept. Reports carry counts and names.
"""
from __future__ import annotations

import json
import uuid
from typing import Any, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import text
from starlette.concurrency import run_in_threadpool

from api.deps import Tenant, get_tenant
from api.middleware.licence import licensed_module
from api.routes.migration import MAX_WORKBOOK_BYTES, _read_workbook
from api.services.migration import source_profiles as sp
from api.services.migration.workbook_formats import WorkbookError
from api.services.rbac import require_permission

_XDB_COLS = "id, name, engine, host, port, database, username, ssl_mode"
router = APIRouter(prefix="/api/v1/migration/source-profiles", tags=["migration"],
                   dependencies=[Depends(licensed_module())])


class DryRunSpec(BaseModel):
    pack: str = Field(min_length=1, max_length=100, description="The mapping pack, for example generic_hr_csv")
    version: Optional[int] = Field(default=None, ge=1, description="A saved version; none: the latest")
    target_system_id: uuid.UUID = Field(description="The SuccessFactors destination")
    profiles: list[dict[str, Any]] = Field(min_length=1, max_length=50, description="One profile per source table")


@router.post("/sniff", dependencies=[Depends(require_permission("view"))])
async def sniff_file(file: UploadFile = File(...)) -> dict:
    """A proposed profile per table of the uploaded file (CSV, TSV, a workbook or a SQLite database): delimiter,
    encoding, header row, date format and date columns, with what was found: row count, headers, dates that did
    not parse, formats that fit as well."""
    data = await _read_workbook(file)
    try:
        return {"file": file.filename, "max_bytes": MAX_WORKBOOK_BYTES,
                "tables": await run_in_threadpool(sp.sniff, data, file.filename or "")}
    except (WorkbookError, sp.ProfileError) as e:
        raise HTTPException(status_code=422, detail=str(e)) from None


def _spec(raw: str) -> DryRunSpec:
    try:
        return DryRunSpec.model_validate(json.loads(raw))
    except (ValueError, ValidationError) as e:
        raise HTTPException(status_code=422, detail=f"The dry-run spec is not valid: {e}") from None


async def _dry_run(tenant: Tenant, body: DryRunSpec, read) -> dict:
    """``read(session)`` gives the profiled source frames and reports; the rest is the pack and the destination."""

    def _run() -> dict:
        from api.services.migration import mapping_packs as mp
        from api.services.migration import sf_templates as st
        from workers.db import get_sync_engine, tenant_session

        with tenant_session(get_sync_engine(), tenant.id) as s:
            try:
                pack, v = mp.pick(s.execute(text(mp.BODY_SQL), {"t": str(tenant.id), "p": body.pack,
                                                                "v": body.version}).first(), body.pack)
            except mp.PackError:
                raise HTTPException(status_code=404, detail="No such mapping pack.") from None
            try:
                cat, values, _h = st.destination(s, str(tenant.id), str(body.target_system_id))
            except ValueError as e:
                raise HTTPException(status_code=422, detail=f"The destination could not be read: {e}") from None
            doc = s.execute(text("SELECT edmx FROM system_catalogue_cache WHERE tenant_id = :t AND system_id = :s"),
                            {"t": str(tenant.id), "s": str(body.target_system_id)}).scalar()
            src, reports = read(s)
        out = sp.dry_run(pack, src, cat, values, doc)
        return {"pack": body.pack, "version": v, "profiles": reports, **out}

    try:
        return await run_in_threadpool(_run)
    except (sp.ProfileError, WorkbookError) as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    except KeyError as e:
        raise HTTPException(status_code=422, detail=f"A profile lacks {e}.") from None


@router.post("/dry-run", dependencies=[Depends(require_permission("view"))])
async def dry_run_file(spec: str = Form(..., description="DryRunSpec as JSON"), file: UploadFile = File(...),
                       tenant: Tenant = Depends(get_tenant)) -> dict:
    """The uploaded file (an export, a workbook or a SQLite database) under its profiles, through the mapping pack
    to destination rows, checked as the move's dry run checks them. Nothing is sent to any system; the file is not
    kept."""
    body = _spec(spec)
    data = await _read_workbook(file)
    name = file.filename or ""
    return await _dry_run(tenant, body, lambda _s: sp.read_sqlite(data, body.profiles) if sp.is_sqlite(data)
                          else sp.read_file(data, name, body.profiles))


@router.post("/connections/{conn_id}/dry-run", dependencies=[Depends(require_permission("manage_systems"))])
async def dry_run_connection(conn_id: uuid.UUID, body: DryRunSpec, tenant: Tenant = Depends(get_tenant)) -> dict:
    """A registered read-only database connection's profiled tables (api/routes/external_db.py: read-only session,
    checked address, row cap), through the mapping pack, checked as the move's dry run checks them."""
    from api.services.credential_store import decrypt_password

    def _read(s) -> tuple[dict, dict]:
        row = s.execute(text(f"SELECT {_XDB_COLS}, encrypted_password FROM external_db_connections "
                             "WHERE id = CAST(:i AS uuid) AND tenant_id = :t"),
                        {"i": str(conn_id), "t": str(tenant.id)}).mappings().first()
        if row is None:
            raise HTTPException(status_code=404, detail="Connection not found")
        conn = dict(row)
        return sp.read_connection(conn, decrypt_password(str(tenant.id), conn.pop("encrypted_password")),
                                  body.profiles)

    return await _dry_run(tenant, body, _read)
