"""SAP Systems and Sync Profile management routes.

CRUD for sap_systems and sync_profiles.
All endpoints apply require_permission checks.
"""

import asyncio
import logging
import re
import uuid
from datetime import date
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.services import attention, run_schedules, write_credential
from api.services.config_pairing import enqueue_config_load, pair_error
from api.services.rbac import Scope, _as_uuid, current_user_label, require_permission, require_scope, scope_from_path
from api.services.step_up import require_step_up
from api.services.version_status import finished_sql
from sap.base import rfc_route_params
from sap.interface_register import default_policy
from sap.egress import HTTPS_ONLY_TYPES, url_refusal
from api.services.connectivity_manager import (
    RFC_SYSTEM_TYPES,
    CLOUD_SYSTEM_TYPES,
    connect_sap_system,
)

router = APIRouter(prefix="/api/v1", tags=["systems"])
logger = logging.getLogger("meridian.systems")


# ── Request / Response models ────────────────────────────────────────────────


# How an ABAP system's tables are read (migration 118). odata: S/4HANA on premise through its Gateway only.
ExtractionPath = Literal["table_reader", "odp", "odata", "auto"]
# The table reader (sap/rfc.py READ_FUNCTIONS); None keeps the deployment's MERIDIAN_RFC_READ_FUNCTION.
ReadFunction = Literal["RFC_READ_TABLE", "/BODS/RFC_READ_TABLE2", "BBP_RFC_READ_TABLE", "auto"]


def extraction_path_error(system_type: str, path: Optional[str], base_url: Optional[str]) -> Optional[str]:
    """Why ``path`` cannot be used on this system, or None."""
    if not path or path == "table_reader":
        return None
    if system_type not in RFC_SYSTEM_TYPES:
        return "The extraction path applies to ECC, S/4HANA on premise and EWM systems only."
    if path == "odata" and system_type != "s4hana_onprem":
        return "The OData extraction path is for S/4HANA on premise systems only."
    if path == "odata" and not (base_url or "").strip():
        return "The OData extraction path needs the Gateway's base URL, for example https://s4host:44300."
    return None


SncQop = Literal["1", "2", "3", "8", "9", ""]
# Clean-core interface policy of a system (sap/interface_register.py POLICIES)
InterfacePolicy = Literal["released", "classic", "any"]
# A SAProuter string: one or more /H/<host> hops, each with an optional /S/<service> and /W/ or /P/ password-free part.
_SAPROUTER_RE = re.compile(r"^(/H/[^/\s]+(/S/[^/\s]+)?)+(/H/)?/?$", re.IGNORECASE)


def rfc_route_error(system_type: str, saprouter: Optional[str], snc_mode: Optional[bool],
                    snc_partnername: Optional[str]) -> Optional[str]:
    """Why the router string or SNC settings cannot be stored for this system, or None."""
    router = (saprouter or "").strip()
    if system_type not in RFC_SYSTEM_TYPES and (router or snc_mode):
        return "The router string and SNC apply to ECC, S/4HANA on premise and EWM systems only."
    if router and not _SAPROUTER_RE.match(router):
        return "The router string must look like /H/saprouter.example.com/S/3299/H/ (one /H/ hop or more)."
    if router and re.search(r"/[WP]/", router, re.IGNORECASE):
        return "Leave route passwords (/W/ or /P/) out of the router string: it is not a secret field."
    if snc_mode and not (snc_partnername or "").strip():
        return "SNC needs the partner name of the application server, for example p:CN=P01, O=Example, C=ZA."
    return None


# PRD, QAS or DEV in any case, stored upper case: the live-write gate refuses a production target by this label
# (api/services/live_write_gate.py is_production), so create and update accept nothing else.
ENVIRONMENT_PATTERN = "^([Pp][Rr][Dd]|[Qq][Aa][Ss]|[Dd][Ee][Vv])$"  # no inline flag: JS validators read it too


def _environment(v: Optional[str]) -> Optional[str]:
    from api.services.live_write_gate import normalise_environment
    return normalise_environment(v)


class RegisterSystemRequest(BaseModel):
    name: str
    system_type: str = Field(default="ecc")
    environment: str = Field(default="DEV", pattern=ENVIRONMENT_PATTERN)
    description: Optional[str] = None
    # RFC fields — required when system_type in RFC_SYSTEM_TYPES
    host: Optional[str] = None
    client: Optional[str] = None
    sysnr: Optional[str] = None
    # Cloud fields — required when system_type in CLOUD_SYSTEM_TYPES
    base_url: Optional[str] = None
    company_id: Optional[str] = None
    auth_type: Optional[str] = None
    token_url: Optional[str] = None  # OAuth client credentials, e.g. the BTP XSUAA /oauth/token URL
    # RFC: overrides the global SAP_RFC_USER for this system if set. Cloud
    # basic-auth: the actual username (e.g. SuccessFactors username@company_id).
    username: Optional[str] = None
    # RFC: {"password": ...}. Cloud: {"client_id", "client_secret", "api_key", "password" (basic auth),
    # "private_key" (SuccessFactors SAML bearer: the PEM key of the OAuth client's X.509 certificate)}.
    # SuccessFactors SAML bearer: username is the API user id the assertion is issued for.
    credentials: dict[str, str] = Field(default_factory=dict)
    role: str = Field(default="source", pattern="^(source|target)$")
    # ABAP systems: how tables are read (sap/extraction_plan.py EXTRACTION_PATHS) and which table reader
    extraction_path: ExtractionPath = "table_reader"
    read_function: Optional[ReadFunction] = None
    # ABAP systems: SAProuter string and Secure Network Communication (migration 150). None of them is a secret.
    saprouter: Optional[str] = None
    snc_mode: bool = False
    snc_partnername: Optional[str] = None
    snc_qop: SncQop = ""
    snc_myname: Optional[str] = None
    # Clean-core interface policy (sap/interface_register.py). None: released for a new S/4HANA Cloud system, the
    # deployment default (MERIDIAN_INTERFACE_POLICY, else any) for every other type.
    interface_policy: Optional[InterfacePolicy] = None

    _env = field_validator("environment")(_environment)


class SystemResponse(BaseModel):
    id: str
    name: str
    host: Optional[str] = None
    client: Optional[str] = None
    sysnr: Optional[str] = None
    description: Optional[str] = None
    environment: str
    is_active: bool
    system_type: str = "ecc"
    base_url: Optional[str] = None
    company_id: Optional[str] = None
    auth_type: Optional[str] = None
    token_url: Optional[str] = None  # not a secret: the edit form shows and changes it
    username: Optional[str] = None
    health_status: str = "unknown"
    health_message: Optional[str] = None
    last_health_check: Optional[str] = None
    config_last_synced_at: Optional[str] = None
    config_sync_status: Optional[str] = None
    created_at: str
    updated_at: str
    last_sync_at: Optional[str] = None
    last_sync_status: Optional[str] = None
    discovery_status: Optional[str] = None
    discovered_at: Optional[str] = None
    sap_release: Optional[str] = None
    last_analysis_at: Optional[str] = None
    role: str = "source"
    migration_target: bool = False
    production_writes_allowed: bool = False
    target_system_id: Optional[str] = None
    extraction_path: str = "table_reader"
    read_function: Optional[str] = None
    saprouter: Optional[str] = None
    snc_mode: bool = False
    snc_partnername: Optional[str] = None
    snc_qop: Optional[str] = None
    snc_myname: Optional[str] = None
    interface_policy: Optional[str] = None  # None: the deployment default


class UpdateSystemRequest(BaseModel):
    name: Optional[str] = None
    host: Optional[str] = None
    client: Optional[str] = None
    sysnr: Optional[str] = None
    base_url: Optional[str] = None
    company_id: Optional[str] = None
    auth_type: Optional[str] = None
    username: Optional[str] = None
    token_url: Optional[str] = None  # "" clears it
    description: Optional[str] = None
    environment: Optional[str] = Field(default=None, pattern=ENVIRONMENT_PATTERN)
    is_active: Optional[bool] = None
    # migration cut-over: records created before it and never changed are migration-era (root cause)
    go_live: Optional[date] = None
    credentials: dict[str, str] = Field(default_factory=dict)
    role: Optional[str] = Field(default=None, pattern="^(source|target)$")
    target_system_id: Optional[str] = None  # "" clears the target
    extraction_path: Optional[ExtractionPath] = None
    read_function: Optional[Literal["RFC_READ_TABLE", "/BODS/RFC_READ_TABLE2", "BBP_RFC_READ_TABLE", "auto", ""]] = None  # "" clears it
    # "" clears the text fields; a changed router string needs the password typed again (see _ENDPOINT_FIELDS)
    saprouter: Optional[str] = None
    snc_mode: Optional[bool] = None
    snc_partnername: Optional[str] = None
    snc_qop: Optional[SncQop] = None
    snc_myname: Optional[str] = None
    interface_policy: Optional[Literal["released", "classic", "any", ""]] = None  # "" clears it (deployment default)

    _env = field_validator("environment")(_environment)


class TestConnectionResponse(BaseModel):
    connected: bool
    message: str


class CreateSyncProfileRequest(BaseModel):
    system_id: str
    domain: str
    tables: list[str]
    schedule_cron: Optional[str] = None
    active: bool = True
    # delta: re-read only what SAP's change documents say changed since the last download
    extraction_mode: Literal["full", "delta"] = "full"


class UpdateSyncProfileRequest(BaseModel):
    # "" clears the schedule (manual sync only)
    schedule_cron: Optional[str] = None
    active: Optional[bool] = None
    extraction_mode: Optional[Literal["full", "delta"]] = None


class SyncProfileResponse(BaseModel):
    id: str
    system_id: str
    domain: str
    tables: list[str]
    schedule_cron: Optional[str]
    active: bool
    last_run_at: Optional[str]
    next_run_at: Optional[str]
    extraction_mode: str = "full"


class SyncRunResponse(BaseModel):
    id: str
    profile_id: str
    started_at: str
    completed_at: Optional[str]
    rows_extracted: int
    findings_delta: int
    golden_records_updated: int
    status: str
    error_detail: Optional[str]
    ai_quality_score: Optional[float]
    anomaly_flags: Optional[list[dict]] = None


# ── System CRUD ──────────────────────────────────────────────────────────────


@router.post("/systems", response_model=SystemResponse)
async def register_system(
    body: RegisterSystemRequest,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    role: str = Depends(require_permission("manage_systems", scope=scope_from_path)),
):
    """Register a new SAP system. Admin and Steward only."""
    await db.execute(text(f"SET app.tenant_id = \'{str(tenant.id)}\'"))

    if body.system_type not in RFC_SYSTEM_TYPES and body.system_type not in CLOUD_SYSTEM_TYPES:
        raise HTTPException(status_code=400, detail=f"Unsupported system_type: {body.system_type}")

    if body.system_type in RFC_SYSTEM_TYPES:
        if not (body.host and body.client and body.sysnr and body.credentials.get("password")):
            raise HTTPException(
                status_code=400,
                detail="host, client, sysnr and credentials.password are required for this system_type",
            )
        auth_type = "rfc"
    else:
        if not body.base_url:
            raise HTTPException(status_code=400, detail="base_url is required for this system_type")
        auth_type = body.auth_type or ("oauth2_saml" if body.system_type == "successfactors" else "oauth2_client_credentials")
        body = body.model_copy(update=_sf_urls(body.system_type, body.base_url, body.token_url))
    if msg := extraction_path_error(body.system_type, body.extraction_path, body.base_url):
        raise HTTPException(status_code=400, detail=msg)
    if msg := rfc_route_error(body.system_type, body.saprouter, body.snc_mode, body.snc_partnername):
        raise HTTPException(status_code=400, detail=msg)
    rfc = body.system_type in RFC_SYSTEM_TYPES
    policy = body.interface_policy or default_policy(body.system_type)

    from api.services.credential_store import encrypt_password

    result = await db.execute(
        text("""
            INSERT INTO sap_systems (
                id, tenant_id, name, system_type, host, client, sysnr, username,
                base_url, company_id, auth_type, token_url, description, environment, role,
                extraction_path, read_function, saprouter, snc_mode, snc_partnername, snc_qop, snc_myname,
                interface_policy
            )
            VALUES (
                gen_random_uuid(), :tid, :name, :system_type, :host, :client, :sysnr, :username,
                :base_url, :company_id, :auth_type, :token_url, :description, :environment, :role,
                :extraction_path, :read_function, :saprouter, :snc_mode, :snc_partnername, :snc_qop, :snc_myname,
                :interface_policy
            )
            RETURNING id, name, system_type, host, client, sysnr, username, base_url, company_id,
                      auth_type, description, environment, is_active,
                      created_at::text, updated_at::text
        """),
        {
            "tid": str(tenant.id),
            "name": body.name,
            "system_type": body.system_type,
            "host": body.host,
            "client": body.client,
            "sysnr": body.sysnr,
            "username": body.username,
            "base_url": body.base_url,
            "company_id": body.company_id,
            "auth_type": auth_type,
            "token_url": body.token_url,
            "description": body.description,
            "environment": body.environment,
            "role": body.role,
            "extraction_path": body.extraction_path if body.system_type in RFC_SYSTEM_TYPES else "table_reader",
            "read_function": body.read_function if body.system_type in RFC_SYSTEM_TYPES else None,
            "interface_policy": policy,
            **_route_values(body, rfc),
        },
    )
    row = result.fetchone()
    system_id = str(row[0])

    # Password-based secret (RFC user/password, or cloud basic auth) -> system_credentials
    password = body.credentials.get("password")
    if password:
        encrypted = encrypt_password(str(tenant.id), password)
        await db.execute(
            text("""
                INSERT INTO system_credentials (id, system_id, encrypted_password, key_version)
                VALUES (gen_random_uuid(), :sid, :epw, 1)
            """),
            {"sid": system_id, "epw": encrypted},
        )

    # OAuth/API-key secrets live directly on sap_systems
    cloud_secret_columns = {
        "client_id": "client_id_encrypted",
        "client_secret": "client_secret_encrypted",
        "api_key": "api_key_encrypted",
        "private_key": "private_key_encrypted",  # SuccessFactors SAML bearer (migration 237)
    }
    cloud_updates = {
        column: encrypt_password(str(tenant.id), body.credentials[cred_key])
        for cred_key, column in cloud_secret_columns.items()
        if body.credentials.get(cred_key)
    }
    if cloud_updates:
        set_clause = ", ".join(f"{col} = :{col}" for col in cloud_updates)
        await db.execute(
            text(f"UPDATE sap_systems SET {set_clause} WHERE id = :sid AND tenant_id = :tid"),
            {**cloud_updates, "sid": system_id, "tid": str(tenant.id)},
        )

    await db.commit()
    await enqueue_config_load(db, str(tenant.id), system_id)  # config on connect; never fails the register
    # Learn the source system's design straight away (DDIC, Z-objects,
    # configuration). A connection failure is recorded on the snapshot.
    enqueue_discovery(str(tenant.id), system_id)

    return SystemResponse(
        id=system_id,
        name=row[1],
        system_type=row[2],
        host=row[3],
        client=row[4],
        sysnr=row[5],
        username=row[6],
        base_url=row[7],
        company_id=row[8],
        auth_type=row[9],
        description=row[10],
        environment=row[11],
        is_active=row[12],
        created_at=row[13],
        updated_at=row[14],
        role=body.role,
        token_url=body.token_url,
        extraction_path=body.extraction_path if body.system_type in RFC_SYSTEM_TYPES else "table_reader",
        read_function=body.read_function if body.system_type in RFC_SYSTEM_TYPES else None,
        interface_policy=policy,
        **_route_values(body, rfc),
    )


def _route_values(body: BaseModel, rfc: bool) -> dict:
    """The router and SNC columns of a register body: empty text is stored as NULL, all of it off for cloud types."""
    def clean(v: Optional[str]) -> Optional[str]:
        return (v or "").strip() or None
    snc = rfc and bool(getattr(body, "snc_mode", False))
    return {"saprouter": clean(body.saprouter) if rfc else None, "snc_mode": snc,
            "snc_partnername": clean(body.snc_partnername) if snc else None,
            "snc_qop": clean(body.snc_qop) if snc else None, "snc_myname": clean(body.snc_myname) if snc else None}


@router.get("/systems", response_model=list[SystemResponse])
async def list_systems(
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    role: str = Depends(require_permission("view", scope=scope_from_path)),
):
    """List all SAP systems for the tenant with last sync status."""
    await db.execute(text(f"SET app.tenant_id = \'{str(tenant.id)}\'"))

    result = await db.execute(
        text(f"""
            SELECT s.id, s.name, s.host, s.client, s.sysnr, s.description,
                   s.environment, s.is_active, s.created_at::text, s.updated_at::text,
                   s.system_type, s.base_url, s.company_id, s.auth_type, s.username,
                   s.health_status, s.health_message, s.last_health_check::text,
                   s.config_last_synced_at::text, s.config_sync_status,
                   (SELECT sr.started_at::text FROM sync_runs sr
                    JOIN sync_profiles sp ON sr.profile_id = sp.id
                    WHERE sp.system_id = s.id
                    ORDER BY sr.started_at DESC LIMIT 1) as last_sync_at,
                   (SELECT sr.status FROM sync_runs sr
                    JOIN sync_profiles sp ON sr.profile_id = sp.id
                    WHERE sp.system_id = s.id
                    ORDER BY sr.started_at DESC LIMIT 1) as last_sync_status,
                   s.discovery_status, s.discovered_at::text, s.sap_release,
                   (SELECT max(v.run_at)::text FROM analysis_versions v
                    WHERE v.metadata->>'system_id' = s.id::text AND {finished_sql('v.status')}) AS last_analysis_at,
                   s.role, s.target_system_id::text, s.token_url, s.extraction_path, s.read_function,
                   s.saprouter, s.snc_mode, s.snc_partnername, s.snc_qop, s.snc_myname,
                   COALESCE(s.migration_target, false), COALESCE(s.production_writes_allowed, false), s.interface_policy
            FROM sap_systems s
            WHERE s.tenant_id = :tid
            ORDER BY s.created_at DESC
        """),
        {"tid": str(tenant.id)},
    )
    rows = result.fetchall()
    return [
        SystemResponse(
            id=str(r[0]), name=r[1], host=r[2], client=r[3], sysnr=r[4],
            description=r[5], environment=r[6], is_active=r[7],
            created_at=r[8], updated_at=r[9],
            system_type=r[10] or "ecc", base_url=r[11], company_id=r[12],
            auth_type=r[13], username=r[14], health_status=r[15] or "unknown",
            health_message=r[16], last_health_check=r[17],
            config_last_synced_at=r[18], config_sync_status=r[19],
            last_sync_at=r[20], last_sync_status=r[21],
            discovery_status=r[22], discovered_at=r[23], sap_release=r[24], last_analysis_at=r[25],
            role=r[26], target_system_id=r[27], token_url=r[28],
            extraction_path=r[29] or "table_reader", read_function=r[30],
            saprouter=r[31], snc_mode=bool(r[32]), snc_partnername=r[33], snc_qop=r[34], snc_myname=r[35],
            migration_target=bool(r[36]), production_writes_allowed=bool(r[37]), interface_policy=r[38],
        )
        for r in rows
    ]


@router.put("/systems/{system_id}", response_model=SystemResponse)
async def update_system(
    system_id: str,
    body: UpdateSystemRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    role: str = Depends(require_permission("manage_systems", scope=scope_from_path)),
):
    """Update an SAP system. Admin and Steward only."""
    if body.target_system_id:  # pairing with another system needs rights on it too
        tgt = _as_uuid(body.target_system_id)
        if tgt:
            await require_scope(request, db, tenant, "manage_systems", Scope(tgt, None))
    if body.role == "source":  # the cascade below writes other systems' rows: tenant-wide only
        await require_scope(request, db, tenant, "manage_systems", Scope())
    await db.execute(text(f"SET app.tenant_id = \'{str(tenant.id)}\'"))

    # An endpoint change must bring its own secrets: the stored ones are never kept for a new endpoint.
    stored = await _stored_connection(db, system_id, str(tenant.id))
    if stored is None:
        raise HTTPException(status_code=404, detail="System not found")
    body = body.model_copy(update=_sf_urls(stored["system_type"], body.base_url, body.token_url))
    changed = _endpoint_changes(stored, body)
    if changed:
        missing = _missing_secrets(stored, stored["system_type"], body.auth_type or stored["auth_type"], body.credentials)
        if missing:
            raise HTTPException(status_code=422, detail=_reenter_message(changed, missing))

    if body.extraction_path is not None:
        if msg := extraction_path_error(stored["system_type"], body.extraction_path,
                                        body.base_url if body.base_url is not None else stored["base_url"]):
            raise HTTPException(status_code=400, detail=msg)
    if body.saprouter is not None or body.snc_mode is not None or body.snc_partnername is not None:
        snc_on = body.snc_mode if body.snc_mode is not None else stored.get("snc_mode")
        partner = body.snc_partnername if body.snc_partnername is not None else stored.get("snc_partnername")
        if msg := rfc_route_error(stored["system_type"], body.saprouter, snc_on, partner):
            raise HTTPException(status_code=400, detail=msg)
    if body.read_function and stored["system_type"] not in RFC_SYSTEM_TYPES:
        raise HTTPException(status_code=400, detail="The table reader applies to ECC, S/4HANA on premise and EWM "
                                                    "systems only.")

    # Build dynamic SET clause
    updates: dict[str, Any] = {}
    set_parts = []
    if body.extraction_path is not None:
        set_parts.append("extraction_path = :extraction_path")
        updates["extraction_path"] = body.extraction_path
    if body.read_function is not None:
        set_parts.append("read_function = :read_function")
        updates["read_function"] = body.read_function or None
    if body.interface_policy is not None:
        set_parts.append("interface_policy = :interface_policy")
        updates["interface_policy"] = body.interface_policy or None
    for col in ("saprouter", "snc_partnername", "snc_qop", "snc_myname"):
        if getattr(body, col) is not None:
            set_parts.append(f"{col} = :{col}")
            updates[col] = getattr(body, col).strip() or None
    if body.snc_mode is not None:
        set_parts.append("snc_mode = :snc_mode")
        updates["snc_mode"] = body.snc_mode
    if body.name is not None:
        set_parts.append("name = :name")
        updates["name"] = body.name
    if body.host is not None:
        set_parts.append("host = :host")
        updates["host"] = body.host
    if body.client is not None:
        set_parts.append("client = :client")
        updates["client"] = body.client
    if body.sysnr is not None:
        set_parts.append("sysnr = :sysnr")
        updates["sysnr"] = body.sysnr
    if body.base_url is not None:
        set_parts.append("base_url = :base_url")
        updates["base_url"] = body.base_url
    if body.company_id is not None:
        set_parts.append("company_id = :company_id")
        updates["company_id"] = body.company_id
    if body.auth_type is not None:
        set_parts.append("auth_type = :auth_type")
        updates["auth_type"] = body.auth_type
    if body.username is not None:
        set_parts.append("username = :username")
        updates["username"] = body.username
    if body.token_url is not None:
        set_parts.append("token_url = :token_url")
        updates["token_url"] = body.token_url.strip() or None
    if body.description is not None:
        set_parts.append("description = :description")
        updates["description"] = body.description
    if body.environment is not None:
        set_parts.append("environment = :environment")
        updates["environment"] = body.environment
    if body.is_active is not None:
        set_parts.append("is_active = :is_active")
        updates["is_active"] = body.is_active
    if body.go_live is not None:
        set_parts.append("go_live = :go_live")
        updates["go_live"] = body.go_live
    if body.role is not None:
        set_parts.append("role = :role")
        updates["role"] = body.role
        if body.role == "target":
            set_parts.append("target_system_id = NULL")  # a target has no target of its own
    if body.target_system_id is not None and body.role != "target":
        if body.target_system_id == "":
            set_parts.append("target_system_id = NULL")
        else:
            try:
                uuid.UUID(body.target_system_id)
            except ValueError:
                raise HTTPException(status_code=400, detail="The assigned system must have the target role.")
            roles = (await db.execute(text(
                "SELECT (SELECT role FROM sap_systems WHERE id = CAST(:sid AS uuid) AND tenant_id = :tid), "
                "(SELECT role FROM sap_systems WHERE id = CAST(:tgt AS uuid) AND tenant_id = :tid)"),
                {"sid": system_id, "tgt": body.target_system_id, "tid": str(tenant.id)})).one()
            msg = pair_error(body.role or roles[0] or "source", roles[1] or "", body.target_system_id == system_id)
            if msg:
                raise HTTPException(status_code=400, detail=msg)
            set_parts.append("target_system_id = CAST(:tgt AS uuid)")
            updates["tgt"] = body.target_system_id

    if set_parts:
        set_parts.append("updated_at = now()")
        updates["sid"] = system_id
        updates["tid"] = str(tenant.id)
        await db.execute(
            text(f"UPDATE sap_systems SET {', '.join(set_parts)} WHERE id = :sid AND tenant_id = :tid"),
            updates,
        )
    if body.role == "source":  # no source may keep pointing at a system that is no longer a target
        await db.execute(
            text("UPDATE sap_systems SET target_system_id = NULL "
                 "WHERE target_system_id = CAST(:sid AS uuid) AND tenant_id = :tid"),
            {"sid": system_id, "tid": str(tenant.id)},
        )

    # Update credentials if provided
    if password := body.credentials.get("password"):
        from api.services.credential_store import encrypt_password
        encrypted = encrypt_password(str(tenant.id), password)
        await db.execute(
            text("""
                INSERT INTO system_credentials (id, system_id, encrypted_password, key_version)
                VALUES (gen_random_uuid(), :sid, :epw, 1)
                ON CONFLICT (system_id) DO UPDATE
                    SET encrypted_password = :epw, key_version = system_credentials.key_version + 1
            """),
            {"epw": encrypted, "sid": system_id},
        )

    cloud_secret_columns = {
        "client_id": "client_id_encrypted",
        "client_secret": "client_secret_encrypted",
        "api_key": "api_key_encrypted",
        "private_key": "private_key_encrypted",  # SuccessFactors SAML bearer (migration 237)
    }
    cloud_secret_updates = {}
    for cred_key, column in cloud_secret_columns.items():
        if value := body.credentials.get(cred_key):
            from api.services.credential_store import encrypt_password
            cloud_secret_updates[column] = encrypt_password(str(tenant.id), value)
    if cloud_secret_updates:
        set_clause = ", ".join(f"{col} = :{col}" for col in cloud_secret_updates)
        await db.execute(
            text(f"UPDATE sap_systems SET {set_clause} WHERE id = :sid AND tenant_id = :tid"),
            {**cloud_secret_updates, "sid": system_id, "tid": str(tenant.id)},
        )
    if password or cloud_secret_updates:
        await db.execute(  # new credentials: the scheduled health check may try this system again
            text("UPDATE sap_systems SET health_status = NULL, consecutive_failures = 0 "
                 "WHERE id = :sid AND tenant_id = :tid AND health_status = 'auth_failed'"),
            {"sid": system_id, "tid": str(tenant.id)},
        )
    if changed:  # a new endpoint never receives the stored write credential either: it is set again for it
        from api.services.rbac import write_audit

        gone = (await db.execute(text("DELETE FROM system_write_credentials WHERE system_id = CAST(:sid AS uuid) "
                                      "AND tenant_id = :tid RETURNING username"),
                                 {"sid": system_id, "tid": str(tenant.id)})).fetchone()
        if gone:
            await write_audit(db, tenant.id, request, "write_credential", "sap_system", system_id,
                              {"username": gone[0]}, {"removed": "endpoint changed: " + ", ".join(changed)})

    await db.commit()

    result = await db.execute(
        text("""
            SELECT id, name, system_type, host, client, sysnr, username, base_url, company_id,
                   auth_type, description, environment, is_active,
                   created_at::text, updated_at::text, role, target_system_id::text, token_url,
                   extraction_path, read_function, saprouter, snc_mode, snc_partnername, snc_qop, snc_myname,
                   interface_policy
            FROM sap_systems WHERE id = :sid AND tenant_id = :tid
        """),
        {"sid": system_id, "tid": str(tenant.id)},
    )
    row = result.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="System not found")

    return SystemResponse(
        id=str(row[0]), name=row[1], system_type=row[2], host=row[3], client=row[4],
        sysnr=row[5], username=row[6], base_url=row[7], company_id=row[8], auth_type=row[9],
        description=row[10], environment=row[11], is_active=row[12],
        created_at=row[13], updated_at=row[14], role=row[15], target_system_id=row[16],
        token_url=row[17], extraction_path=row[18] or "table_reader", read_function=row[19],
        saprouter=row[20], snc_mode=bool(row[21]), snc_partnername=row[22], snc_qop=row[23], snc_myname=row[24],
        interface_policy=row[25],
    )


class MigrationTargetBody(BaseModel):
    enabled: bool


class MigrationTargetOut(BaseModel):
    id: str
    migration_target: bool


@router.patch("/systems/{system_id}/migration-target", response_model=MigrationTargetOut)
async def set_migration_target(
    system_id: str,
    body: MigrationTargetBody,
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    role: str = Depends(require_permission("manage_systems", scope=scope_from_path)),
):
    """Flag or unflag a system as a migration target. A move writes only to a flagged system."""
    from api.services.rbac import write_audit

    await db.execute(text(f"SET app.tenant_id = '{str(tenant.id)}'"))
    p = {"sid": system_id, "tid": str(tenant.id)}
    found = (await db.execute(text("SELECT id, name, migration_target FROM sap_systems WHERE id = :sid AND tenant_id = :tid"),
                              p)).fetchone()
    if not found:
        raise HTTPException(status_code=404, detail="System not found")
    await db.execute(text("UPDATE sap_systems SET migration_target = :on WHERE id = :sid AND tenant_id = :tid"),
                     {**p, "on": body.enabled})
    await write_audit(db, tenant.id, request, "migration_target", "sap_system", system_id,
                      {"migration_target": bool(found[2])}, {"migration_target": body.enabled})
    await db.commit()
    return {"id": system_id, "migration_target": body.enabled}


class ProductionWritesBody(BaseModel):
    enabled: bool


class ProductionWritesOut(BaseModel):
    id: str
    production_writes_allowed: bool


@router.patch("/systems/{system_id}/production-writes", response_model=ProductionWritesOut)
async def set_production_writes(
    system_id: str,
    body: ProductionWritesBody,
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    role: str = Depends(require_permission("manage_systems", scope=scope_from_path)),
):
    """Open or close a production system to writes from Meridian (write-back, golden records, change requests and
    instance moves; migration loads never write to production). The live-write gate refuses a write to a production
    system that is not open, and the setting is part of the system's fingerprint: changing it voids every approval
    given before (api/services/live_write_gate.py). Opening one needs a step-up of the person within five minutes
    (api/services/step_up.py); closing one never does."""
    from api.services.rbac import write_audit

    if body.enabled:
        await require_step_up(request)

    try:
        uuid.UUID(system_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="System not found")
    await db.execute(text(f"SET app.tenant_id = '{str(tenant.id)}'"))
    p = {"sid": system_id, "tid": str(tenant.id)}
    found = (await db.execute(text("SELECT id, production_writes_allowed FROM sap_systems "
                                   "WHERE id = CAST(:sid AS uuid) AND tenant_id = :tid"), p)).fetchone()
    if not found:
        raise HTTPException(status_code=404, detail="System not found")
    await db.execute(text("UPDATE sap_systems SET production_writes_allowed = :on "
                          "WHERE id = CAST(:sid AS uuid) AND tenant_id = :tid"), {**p, "on": body.enabled})
    await write_audit(db, tenant.id, request, "production_writes", "sap_system", system_id,
                      {"production_writes_allowed": bool(found[1])}, {"production_writes_allowed": body.enabled})
    await db.commit()
    return {"id": system_id, "production_writes_allowed": body.enabled}


_HOST = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")


class StagingDatabaseBody(BaseModel):
    """The Migration Cockpit's remote SAP HANA staging schema of a target (staging path hana_sql). For S/4HANA Cloud
    Public Edition: the SAP HANA Cloud instance connected to the Cockpit by communication scenario SAP_COM_0678."""
    host: str = Field(..., min_length=1, max_length=253, description="Host name only: no scheme, port or path")
    port: int = Field(443, ge=1, le=65535, description="443 for SAP HANA Cloud; 3<NN>13 or 3<NN>15 on premise")
    user: str = Field(..., min_length=1, max_length=256)
    password: Optional[str] = Field(None, min_length=1, max_length=1024,
                                    description="Omit to keep the stored one")
    schema_name: str = Field(..., alias="schema", min_length=1, max_length=256,
                             description="The schema that holds /1LT/DS_MAPPING and the staging tables")
    encrypt: bool = True
    validate_certificate: bool = True

    model_config = {"populate_by_name": True}


class StagingDatabaseOut(BaseModel):
    id: str
    staging_db: Optional[dict[str, Any]] = Field(None, description="host, port, user, schema, encrypt, "
                                                                   "validate_certificate; never the password")
    has_password: bool = False


async def _staging_row(db: AsyncSession, tenant: Tenant, system_id: str) -> Any:
    try:
        uuid.UUID(system_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="System not found")
    await db.execute(text(f"SET app.tenant_id = '{str(tenant.id)}'"))
    row = (await db.execute(text("SELECT system_type, staging_db FROM sap_systems "
                                 "WHERE id = CAST(:sid AS uuid) AND tenant_id = :tid"),
                            {"sid": system_id, "tid": str(tenant.id)})).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="System not found")
    return row


def _staging_out(system_id: str, stored: Optional[dict]) -> dict:
    from api.services.migration.staging_hana import StagingDatabase

    db = StagingDatabase.of(stored)
    return {"id": system_id, "staging_db": db.public() if db else None,
            "has_password": bool((stored or {}).get("password_encrypted"))}


@router.get("/systems/{system_id}/staging-database", response_model=StagingDatabaseOut)
async def get_staging_database(
    system_id: str,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("view", scope=scope_from_path)),
):
    """The target's Migration Cockpit staging schema (SAP HANA), without the password; null when none is set."""
    row = await _staging_row(db, tenant, system_id)
    return _staging_out(system_id, row[1])


@router.put("/systems/{system_id}/staging-database", response_model=StagingDatabaseOut)
async def set_staging_database(
    system_id: str,
    body: StagingDatabaseBody,
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    role: str = Depends(require_permission("manage_systems", scope=scope_from_path)),
    _step_up: None = Depends(require_step_up),
):
    """Set the Migration Cockpit's remote SAP HANA staging schema of a target, for the staging path hana_sql. The
    password is stored encrypted and never returned. The schema is part of the system's fingerprint: changing it voids
    every load approval given before (api/services/live_write_gate.py). An S/4HANA Cloud target needs TLS with a
    validated certificate (SAP HANA Cloud always encrypts). It sets the credentials Meridian writes to SAP with, so
    it asks for a step-up (api/services/step_up.py)."""
    import json

    from api.services.credential_store import encrypt_password
    from api.services.rbac import write_audit

    row = await _staging_row(db, tenant, system_id)
    host = body.host.strip()
    if not _HOST.match(host):
        raise HTTPException(status_code=422, detail="Give the SAP HANA host name only, without a scheme, port or path.")
    if row[0] in HTTPS_ONLY_TYPES and not (body.encrypt and body.validate_certificate):
        raise HTTPException(status_code=422, detail="An S/4HANA Cloud staging schema is SAP HANA Cloud: encrypt the "
                                                    "connection and validate its certificate.")
    before = dict(row[1] or {})
    secret = encrypt_password(str(tenant.id), body.password) if body.password else before.get("password_encrypted")
    if not secret:
        raise HTTPException(status_code=422, detail="Give the database user's password.")
    stored = {"host": host, "port": body.port, "user": body.user.strip(), "schema": body.schema_name.strip(),
              "encrypt": body.encrypt, "validate_certificate": body.validate_certificate, "password_encrypted": secret}
    await db.execute(text("UPDATE sap_systems SET staging_db = CAST(:j AS jsonb) "
                          "WHERE id = CAST(:sid AS uuid) AND tenant_id = :tid"),
                     {"j": json.dumps(stored), "sid": system_id, "tid": str(tenant.id)})
    await write_audit(db, tenant.id, request, "staging_database", "sap_system", system_id,
                      _staging_out(system_id, before)["staging_db"] or {},
                      {**_staging_out(system_id, stored)["staging_db"], "password_changed": bool(body.password)})
    await db.commit()
    return _staging_out(system_id, stored)


@router.delete("/systems/{system_id}/staging-database", response_model=StagingDatabaseOut)
async def clear_staging_database(
    system_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    role: str = Depends(require_permission("manage_systems", scope=scope_from_path)),
):
    """Remove the target's staging schema and its password; the target then loads through the Cockpit's own file."""
    from api.services.rbac import write_audit

    row = await _staging_row(db, tenant, system_id)
    await db.execute(text("UPDATE sap_systems SET staging_db = NULL WHERE id = CAST(:sid AS uuid) AND tenant_id = :tid"),
                     {"sid": system_id, "tid": str(tenant.id)})
    await write_audit(db, tenant.id, request, "staging_database", "sap_system", system_id,
                      _staging_out(system_id, row[1])["staging_db"] or {}, {})
    await db.commit()
    return _staging_out(system_id, None)


class ProductionWritesChange(BaseModel):
    enabled: bool
    actor: Optional[str] = None  # the email the audit row names; None for a row with no person
    at: str  # ISO-8601


class ProductionWritesState(BaseModel):
    id: str
    environment: Optional[str] = None
    production: bool  # the gate reads the environment as production (live_write_gate.is_production)
    production_writes_allowed: bool
    changes: list[ProductionWritesChange]  # newest first, at most 20, from audit_log


@router.get("/systems/{system_id}/production-writes", response_model=ProductionWritesState)
async def get_production_writes(
    system_id: str,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    role: str = Depends(require_permission("view", scope=scope_from_path)),
) -> ProductionWritesState:
    """Whether a production system is open to writes from Meridian, and who opened or closed it and when: the
    audit rows PATCH /systems/{id}/production-writes wrote. Read with view, like the system list, so the people a
    refusal stops can see who may open the system; the audit log itself stays with view audit."""
    from api.services.live_write_gate import is_production

    try:
        uuid.UUID(system_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="System not found")
    await db.execute(text(f"SET app.tenant_id = '{str(tenant.id)}'"))
    p = {"sid": system_id, "tid": str(tenant.id)}
    found = (await db.execute(text("SELECT environment, COALESCE(production_writes_allowed, false) FROM sap_systems "
                                   "WHERE id = CAST(:sid AS uuid) AND tenant_id = :tid"), p)).fetchone()
    if not found:
        raise HTTPException(status_code=404, detail="System not found")
    rows = (await db.execute(text(
        "SELECT after_json, actor_email, created_at FROM audit_log WHERE tenant_id = :tid AND action = "
        "'production_writes' AND entity_type = 'sap_system' AND entity_id = :sid ORDER BY created_at DESC LIMIT 20"),
        p)).fetchall()
    changes = [ProductionWritesChange(enabled=bool((r[0] or {}).get("production_writes_allowed")), actor=r[1],
                                      at=r[2].isoformat()) for r in rows]
    return ProductionWritesState(id=system_id, environment=found[0], production=is_production(found[0]),
                                 production_writes_allowed=bool(found[1]), changes=changes)


class WriteCredentialBody(BaseModel):
    """The separate SAP user Meridian writes with (api/services/write_credential.py). A secret left out keeps the
    stored one (rotate a password alone); a new user name needs its password typed again. ``staging_user`` empty
    removes the staging part."""
    username: Optional[str] = Field(None, max_length=256, description="The SAP write user (RFC, basic, SAML API user)")
    password: Optional[str] = Field(None, min_length=1, max_length=1024)
    client_id: Optional[str] = Field(None, min_length=1, max_length=1024)
    client_secret: Optional[str] = Field(None, min_length=1, max_length=4096)
    private_key: Optional[str] = Field(None, min_length=1, max_length=16384)
    api_key: Optional[str] = Field(None, min_length=1, max_length=1024)
    staging_user: Optional[str] = Field(None, max_length=256, description="The staging schema's write user")
    staging_password: Optional[str] = Field(None, min_length=1, max_length=1024)


class WriteCredentialOut(BaseModel):
    id: str
    set: bool  # a write credential is stored: live writes to this system may go
    username: Optional[str] = None
    staging_user: Optional[str] = None
    stored: list[str]  # the secrets stored (names only, never a value)
    needs_username: bool  # this system's connection logs on as a named user
    needed: list[str]  # the secrets this system's connection sends
    staging: bool  # the system has a Migration Cockpit staging schema, so a staging write user applies
    read_username: Optional[str] = None  # the extraction user, which the write user must differ from
    set_by: Optional[str] = None
    rotated_at: Optional[str] = None


_WC_SECRETS = write_credential.SECRET_KEYS + (write_credential.STAGING_SECRET,)
_WC_FIELD = {"password": "password", "client_id": "client ID", "client_secret": "client secret",
             "private_key": "private key", "api_key": "API key", "staging_password": "staging user's password"}


async def _write_credential_state(db: AsyncSession, tenant: Tenant, system_id: str) -> tuple[Any, Optional[dict]]:
    """(the system row, its write credential row or None); 404 when the tenant has no such system."""
    if not _as_uuid(system_id):
        raise HTTPException(status_code=404, detail="System not found")
    await db.execute(text(f"SET app.tenant_id = '{str(tenant.id)}'"))
    p = {"sid": system_id, "tid": str(tenant.id)}
    sysrow = (await db.execute(text(
        "SELECT system_type, auth_type, username, client_id_encrypted, staging_db FROM sap_systems "
        "WHERE id = CAST(:sid AS uuid) AND tenant_id = :tid"), p)).mappings().first()
    if not sysrow:
        raise HTTPException(status_code=404, detail="System not found")
    row = (await db.execute(text(
        "SELECT username, staging_user, secret_sealed, set_by_email, rotated_at FROM system_write_credentials "
        "WHERE system_id = CAST(:sid AS uuid) AND tenant_id = :tid"), p)).mappings().first()
    return sysrow, dict(row) if row else None


def _write_credential_out(system_id: str, sysrow: Any, row: Optional[dict], stored: list[str]) -> WriteCredentialOut:
    st, auth = sysrow["system_type"], sysrow["auth_type"]
    return WriteCredentialOut(
        id=system_id, set=row is not None, username=(row or {}).get("username") or None,
        staging_user=(row or {}).get("staging_user") or None, stored=stored,
        needs_username=write_credential.needs_username(st, auth), needed=list(write_credential.needed_secrets(st, auth)),
        staging=bool((sysrow["staging_db"] or {}).get("host")), read_username=sysrow["username"],
        set_by=(row or {}).get("set_by_email"),
        rotated_at=row["rotated_at"].isoformat() if row and row.get("rotated_at") else None)


@router.get("/systems/{system_id}/write-credential", response_model=WriteCredentialOut)
async def get_write_credential(
    system_id: str,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("view", scope=scope_from_path)),
) -> WriteCredentialOut:
    """Whether the system has its separate SAP write credential, the write user's name, which secrets are stored
    (names only) and who set it when. Without one, every live write to the system is refused."""
    from api.services.crypto import tenant_jwt_secret

    sysrow, row = await _write_credential_state(db, tenant, system_id)
    opened = write_credential.open_sealed(row["secret_sealed"], await tenant_jwt_secret(db, tenant.id)) if row else {}
    return _write_credential_out(system_id, sysrow, row, sorted(k for k in _WC_SECRETS if (opened or {}).get(k)))


@router.put("/systems/{system_id}/write-credential", response_model=WriteCredentialOut)
async def set_write_credential(
    system_id: str,
    body: WriteCredentialBody,
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    role: str = Depends(require_permission("manage_systems", scope=scope_from_path)),
    _step_up: None = Depends(require_step_up),
) -> WriteCredentialOut:
    """Set or rotate the system's SAP write credential: a second technical user, with the write and load roles of
    docs/sap/authorisations.md, that every live write logs on with (api/services/live_write_gate.py); extraction
    keeps the read credential. It must be a different user (or OAuth client) from the extraction one. The secrets
    are sealed with MERIDIAN_DATA_KEY and never returned. Needs a step-up within five minutes. A different write
    user name voids the approvals given before (it is part of the target's fingerprint); a new password does not."""
    from api.services.credential_store import decrypt_password
    from api.services.crypto import tenant_jwt_secret
    from api.services.rbac import current_user_id, current_user_label, write_audit

    sysrow, row = await _write_credential_state(db, tenant, system_id)
    st, auth = sysrow["system_type"], sysrow["auth_type"]
    jwt_plain = await tenant_jwt_secret(db, tenant.id)
    old: dict[str, str] = {}
    if row:
        opened = write_credential.open_sealed(row["secret_sealed"], jwt_plain)
        old = opened or {}  # unreadable (another data key): every secret is typed again below
    old_user = (row or {}).get("username") or ""
    user = (body.username if body.username is not None else old_user).strip()
    typed = {k: v for k in _WC_SECRETS if (v := getattr(body, k))}
    if row and user.lower() != old_user.strip().lower():
        old = {k: v for k, v in old.items() if k == write_credential.STAGING_SECRET}  # a new user brings its secrets
    secrets = {**old, **typed}
    needs_user = write_credential.needs_username(st, auth)
    if needs_user and not user:
        raise HTTPException(status_code=422, detail="Give the SAP write user's name.")
    missing = [k for k in write_credential.needed_secrets(st, auth) if not secrets.get(k)]
    if missing:
        raise HTTPException(status_code=422, detail="Type the write user's " + ", ".join(_WC_FIELD[k] for k in missing)
                                                    + ".")
    read_user = (sysrow["username"] or "").strip()
    if needs_user and read_user and user.lower() == read_user.lower():
        raise HTTPException(status_code=422, detail=(
            f"The write user must be a different SAP user from the extraction user {read_user}: the extraction user "
            "has the read role only and never changes data."))
    if secrets.get("client_id") and sysrow["client_id_encrypted"]:
        try:
            same = decrypt_password(str(tenant.id), sysrow["client_id_encrypted"]).strip() == secrets["client_id"].strip()
        except Exception:  # noqa: BLE001 - an unreadable read client id cannot be the same client
            same = False
        if same:
            raise HTTPException(status_code=422, detail="The write client ID must be a different OAuth client from "
                                                        "the one extraction uses.")
    staging_user = (body.staging_user if body.staging_user is not None else (row or {}).get("staging_user") or "").strip()
    if not staging_user:
        secrets.pop(write_credential.STAGING_SECRET, None)
    else:
        stg = sysrow["staging_db"] or {}
        if not stg.get("host"):
            raise HTTPException(status_code=422, detail="The system has no staging schema: set it under Staging "
                                                        "database first, or leave the staging write user empty.")
        if staging_user.lower() != ((row or {}).get("staging_user") or "").strip().lower() and \
                "staging_password" not in typed:
            raise HTTPException(status_code=422, detail="Type the staging write user's password.")
        if not secrets.get(write_credential.STAGING_SECRET):
            raise HTTPException(status_code=422, detail="Type the staging write user's password.")
        if staging_user.lower() == str(stg.get("user") or "").strip().lower():
            raise HTTPException(status_code=422, detail=(
                "The staging write user must be a different database user from the one dry runs read the staging "
                "schema with."))
    sealed = write_credential.seal(secrets, jwt_plain)
    await db.execute(text("""
        INSERT INTO system_write_credentials (tenant_id, system_id, username, staging_user, secret_sealed, set_by,
                                              set_by_email)
        VALUES (:tid, CAST(:sid AS uuid), :u, :su, :sec, CAST(:by AS uuid), :email)
        ON CONFLICT (system_id) DO UPDATE SET username = :u, staging_user = :su, secret_sealed = :sec,
            set_by = CAST(:by AS uuid), set_by_email = :email, rotated_at = now()"""),
        {"tid": str(tenant.id), "sid": system_id, "u": user, "su": staging_user or None, "sec": sealed,
         "by": _as_uuid(current_user_id(request) or ""), "email": current_user_label()})
    stored = sorted(k for k in _WC_SECRETS if secrets.get(k))
    await write_audit(db, tenant.id, request, "write_credential", "sap_system", system_id,
                      {"username": old_user or None, "staging_user": (row or {}).get("staging_user")} if row else None,
                      {"username": user or None, "staging_user": staging_user or None, "stored": stored,
                       "rotated": sorted(typed)})
    await db.commit()
    _, row = await _write_credential_state(db, tenant, system_id)
    return _write_credential_out(system_id, sysrow, row, stored)


@router.delete("/systems/{system_id}/write-credential", response_model=WriteCredentialOut)
async def clear_write_credential(
    system_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    role: str = Depends(require_permission("manage_systems", scope=scope_from_path)),
) -> WriteCredentialOut:
    """Remove the system's write credential: every live write to it is refused from now on. Needs no step-up, like
    closing a production system."""
    from api.services.rbac import write_audit

    sysrow, row = await _write_credential_state(db, tenant, system_id)
    if row:
        await db.execute(text("DELETE FROM system_write_credentials WHERE system_id = CAST(:sid AS uuid) "
                              "AND tenant_id = :tid"), {"sid": system_id, "tid": str(tenant.id)})
        await write_audit(db, tenant.id, request, "write_credential", "sap_system", system_id,
                          {"username": row["username"] or None, "staging_user": row["staging_user"]}, None)
        await db.commit()
    return _write_credential_out(system_id, sysrow, None, [])


@router.post("/systems/{system_id}/write-credential/test", response_model=TestConnectionResponse)
async def test_write_credential(
    system_id: str,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    role: str = Depends(require_permission("manage_systems", scope=scope_from_path)),
) -> TestConnectionResponse:
    """Log on to the system with its write credential and ping: nothing is written. Proves the write user exists and
    its password or client is right before an approved write needs it."""
    from api.services.live_write_gate import LiveWriteRefused

    await _write_credential_state(db, tenant, system_id)
    tid = str(tenant.id)
    try:
        params = await db.run_sync(lambda s: write_credential.write_params(s, tid, system_id))
    except LiveWriteRefused as e:
        return TestConnectionResponse(connected=False, message=e.detail)
    return await _run_connection_test(params["system_type"], params,
                                      [params[k] for k in write_credential.SECRET_KEYS if params.get(k) and k != "client_id"])


@router.delete("/systems/{system_id}")
async def delete_system(
    system_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    role: str = Depends(require_permission("manage_systems", scope=scope_from_path)),
):
    """Delete an SAP system and its credentials. Admin and Steward only.

    Refused (409) while a migration run or wave points at the system, or a run on it is still in flight: deleting
    it would orphan their history or fail half way. The refusal names what holds it."""
    from sqlalchemy.exc import IntegrityError

    from api.services.rbac import write_audit
    from api.services.version_status import ENDED

    await db.execute(text(f"SET app.tenant_id = \'{str(tenant.id)}\'"))

    result = await db.execute(
        text("SELECT id, name, system_type FROM sap_systems WHERE id = :sid AND tenant_id = :tid"),
        {"sid": system_id, "tid": str(tenant.id)},
    )
    found = result.fetchone()
    if not found:
        raise HTTPException(status_code=404, detail="System not found")

    p = {"sid": system_id, "tid": str(tenant.id)}
    runs = [str(r[0]) for r in (await db.execute(text(
        "SELECT id FROM migration_runs WHERE tenant_id = :tid AND (source_system_id = :sid OR dest_system_id = :sid) "
        "ORDER BY created_at DESC LIMIT 20"), p)).fetchall()]
    waves = [r[0] for r in (await db.execute(text(
        "SELECT name FROM migration_waves WHERE tenant_id = :tid "
        "AND (source_system_id = :sid OR target_system_id = :sid) ORDER BY name LIMIT 20"), p)).fetchall()]
    ended = ", ".join(repr(s) for s in ENDED)
    jobs = [str(r[0]) for r in (await db.execute(text(
        f"SELECT id FROM analysis_versions WHERE tenant_id = :tid AND metadata->>'system_id' = :sid "
        f"AND status NOT IN ({ended}) LIMIT 20"), p)).fetchall()]
    if runs or waves or jobs:
        parts = ([f"{len(runs)} migration run(s) ({', '.join(runs[:5])})"] if runs else []) + \
                ([f"{len(waves)} wave(s) ({', '.join(waves[:5])})"] if waves else []) + \
                ([f"{len(jobs)} active job(s) ({', '.join(jobs[:5])})"] if jobs else [])
        raise HTTPException(status_code=409, detail={
            "message": "This system is still in use by " + "; ".join(parts)
                       + ". Remove or reassign them, or wait for the jobs to finish, then delete it.",
            "runs": runs, "waves": waves, "active_jobs": jobs})

    # CASCADE will handle credentials and profiles
    try:
        await db.execute(
            text("DELETE FROM sap_systems WHERE id = :sid AND tenant_id = :tid"),
            {"sid": system_id, "tid": str(tenant.id)},
        )
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=409, detail="This system is still referenced by other records.")
    await write_audit(db, tenant.id, request, "delete", "sap_system", system_id,
                      {"name": found[1], "system_type": found[2]}, None)
    await db.commit()
    return {"status": "deleted"}


@router.delete("/systems/{system_id}/profiles/{profile_id}", status_code=204)
async def delete_sync_profile(
    system_id: str,
    profile_id: str,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    role: str = Depends(require_permission("manage_systems", scope=scope_from_path)),
):
    """Delete one extraction schedule (sync profile). Its extraction log (sync_runs) cascades; analysis runs stay."""
    if not _as_uuid(system_id) or not _as_uuid(profile_id):
        raise HTTPException(status_code=404, detail="Schedule not found")  # never reaches the uuid cast
    await run_schedules.delete_schedule(db, tenant.id, profile_id, system_id)
    await db.commit()
    attention.invalidate(tenant.id)


def _connection_test_once(system_type: str, params: dict, secrets_to_mask: list[str]) -> TestConnectionResponse:
    """Connect + ping with the given params, masking any secret that leaks into an error message.

    Synchronous and blocking by nature (pyRFC gives no timeout parameter; cloud clients
    default to 120 s) — callers must run it off the event loop, see _run_connection_test.
    """
    from sap.base import SAPConnectorError

    def mask(message: str) -> str:
        for secret in secrets_to_mask:
            if secret:
                message = re.sub(re.escape(secret), "****", message)
        return message

    connector = None
    try:
        connector = connect_sap_system(system_type, params)
        connected = connector.ping()
        if connected:
            return TestConnectionResponse(connected=True, message="Connection successful")
        reason = getattr(connector, "ping_error", "")
        if system_type in RFC_SYSTEM_TYPES and reason:
            # The RFC logon itself succeeded (connect raised nothing); only the RFC_PING call
            # was refused, typically a missing S_RFC authorisation. The connection works.
            return TestConnectionResponse(
                connected=True,
                message=f"Logged on. RFC_PING was refused: {mask(reason)}",
            )
        return TestConnectionResponse(connected=False, message=f"Ping failed: {mask(reason)}" if reason else "Ping failed")
    except SAPConnectorError as e:
        if "pyrfc_not_installed" in str(e):
            return TestConnectionResponse(connected=False, message="PyRFC is not installed")
        return TestConnectionResponse(connected=False, message=f"Connection failed: {mask(str(e))}")
    except Exception:
        # A missing endpoint field raised AttributeError inside the connector constructor,
        # outside SAPConnectorError's reach: the route 500'd and every UI surface read that as
        # "Could not reach the server." — our own defect disguised as a network outage. Name it
        # as a parameter problem and log the real cause for ops; never 500 a connection test.
        logger.exception("connection test crashed on malformed params (%s)", system_type)
        return TestConnectionResponse(
            connected=False,
            message="Connection failed: the stored or entered connection parameters are incomplete.",
        )
    finally:
        if connector is not None:
            connector.close()


# A "Test connection" click must answer in seconds, not when the TCP stack gives up. pyRFC accepts
# no timeout, so the wall-clock bound is enforced here. The thread cannot be killed on timeout — the
# socket dies with pyRFC's own retries — but the event loop is released, which is the point: these
# probes used to run inline in `async def` handlers, so one filtered host froze every tenant's API.
_CONNECTION_TEST_TIMEOUT_S = 45.0


async def _run_connection_test(system_type: str, params: dict, secrets_to_mask: list[str]) -> TestConnectionResponse:
    """Run _connection_test_once on a worker thread with a hard timeout, off FastAPI's event loop."""
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(_connection_test_once, system_type, params, secrets_to_mask),
            timeout=_CONNECTION_TEST_TIMEOUT_S,
        )
    except asyncio.TimeoutError:
        return TestConnectionResponse(
            connected=False,
            message=f"Connection attempt timed out after {int(_CONNECTION_TEST_TIMEOUT_S)} seconds — the system did not answer.",
        )


def _require_endpoint_fields(system_type: str, params: dict) -> None:
    """400 when a connection cannot even be attempted: the check POST /systems applies on register,
    so the test routes — which validated nothing — could only fail as a 500 or a confusing ping error."""
    if system_type in RFC_SYSTEM_TYPES:
        if not (params.get("host") and params.get("client") and params.get("sysnr")):
            raise HTTPException(status_code=400, detail="host, client and sysnr are required for this system_type")
    elif system_type in CLOUD_SYSTEM_TYPES:
        if not params.get("base_url"):
            raise HTTPException(status_code=400, detail="base_url is required for this system_type")


_SECRET_KEYS = ("password", "client_id", "client_secret", "api_key", "private_key")


def _sf_urls(system_type: str, base_url: Optional[str], token_url: Optional[str]) -> dict:
    """A SuccessFactors base URL as ``https://<API host>`` (any /odata/v2 path dropped) and a token URL checked against
    the same host rules; 400 when either is not https, carries credentials or is not a SuccessFactors API host.
    Other system types, and fields not sent (None) or cleared (""), are returned unchanged; the other cloud types'
    base and token URLs must be https (400 otherwise, sap/egress.py)."""
    if system_type in HTTPS_ONLY_TYPES:
        for value, what in ((base_url, "base URL"), (token_url, "token URL")):
            if value and value.strip() and (msg := url_refusal(value, what)):
                raise HTTPException(status_code=400, detail=msg)
    if system_type != "successfactors":
        return {}
    from sap.successfactors import normalise_base_url

    out: dict = {}
    try:
        if base_url and base_url.strip():
            out["base_url"] = normalise_base_url(base_url)
        if token_url and token_url.strip():
            normalise_base_url(token_url)
            out["token_url"] = token_url.strip()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return out

# The fields that decide where a stored secret is sent. Changing any of them needs the secrets retyped.
# The router string is one too: a new route is a new endpoint.
_ENDPOINT_FIELDS = ("host", "client", "sysnr", "saprouter", "base_url", "token_url", "auth_type")


async def _stored_connection(db: AsyncSession, system_id: str, tenant_id: str) -> Optional[dict]:
    """This tenant's stored endpoint fields and encrypted secrets for one system, or None."""
    row = (await db.execute(
        text("""
            SELECT s.system_type, s.auth_type, s.client_id_encrypted, s.client_secret_encrypted,
                   s.api_key_encrypted, sc.encrypted_password,
                   s.host, s.client, s.sysnr, s.base_url, s.token_url,
                   s.saprouter, s.snc_mode, s.snc_partnername, s.snc_qop, s.snc_myname, s.private_key_encrypted,
                   s.interface_policy
            FROM sap_systems s
            LEFT JOIN system_credentials sc ON sc.system_id = s.id
            WHERE s.id = :sid AND s.tenant_id = :tid
        """),
        {"sid": system_id, "tid": tenant_id},
    )).fetchone()
    if not row:
        return None
    keys = ("system_type", "auth_type", "client_id", "client_secret", "api_key", "password",
            "host", "client", "sysnr", "base_url", "token_url",
            "saprouter", "snc_mode", "snc_partnername", "snc_qop", "snc_myname", "private_key", "interface_policy")
    return dict(zip(keys, row))


def _endpoint_changes(stored: dict, body: BaseModel) -> list[str]:
    """The endpoint fields the body sets to something other than the stored value (None = not sent)."""
    changed = []
    for field in _ENDPOINT_FIELDS:
        value = getattr(body, field, None)
        if value is None:
            continue
        if field == "auth_type" and (stored["system_type"] in RFC_SYSTEM_TYPES or not stored["auth_type"]):
            continue  # RFC ignores it; an unset stored auth type is the connector's default
        if value.strip() != (stored.get(field) or "").strip():
            changed.append(field)
    return changed


_needed_secrets = write_credential.needed_secrets  # the secrets a connection of this type and auth sends


def _missing_secrets(stored: dict, system_type: str, auth_type: Optional[str], credentials: dict[str, str]) -> list[str]:
    """The secrets this connection uses that are stored but were not typed again."""
    return [k for k in _needed_secrets(system_type, auth_type) if stored.get(k) and not credentials.get(k)]


def _reenter_message(changed: list[str], missing: list[str]) -> str:
    label = {"password": "password", "client_id": "client ID", "client_secret": "client secret", "api_key": "API key",
             "private_key": "private key"}
    return (f"Re-enter the {', '.join(label[k] for k in missing)} when you change the "
            f"{', '.join(f.replace('_', ' ') for f in changed)}: stored secrets are never sent to a changed endpoint.")


def _draft_params(body: RegisterSystemRequest, system_type: str, secrets: dict[str, str]) -> dict:
    """Connector params for a draft connection: the typed fields plus the given secrets."""
    import os

    return {
        "host": body.host,
        "client": body.client,
        "sysnr": body.sysnr,
        "user": body.username or os.getenv("SAP_RFC_USER", "RFC_USER"),
        "password": secrets.get("password", ""),
        "base_url": body.base_url,
        "company_id": body.company_id,
        "auth_type": body.auth_type,
        "username": (body.username or "") if system_type in CLOUD_SYSTEM_TYPES else "",
        "client_id": secrets.get("client_id", ""),
        "client_secret": secrets.get("client_secret", ""),
        "api_key": secrets.get("api_key", ""),
        "private_key": secrets.get("private_key", ""),
        "token_url": body.token_url or "",
        **rfc_route_params(body.model_dump()),
        "interface_policy": body.interface_policy or default_policy(system_type) or "",
    }


@router.post("/systems/test-connection", response_model=TestConnectionResponse)
async def test_draft_connection(
    body: RegisterSystemRequest,
    role: str = Depends(require_permission("manage_systems", scope=scope_from_path)),
):
    """Test connection parameters before the system is registered (no system_id yet).

    Used by the "Test connection" button in the Connect-system dialog, so a
    bad host/client/user can be caught before saving anything.
    """
    if body.system_type not in RFC_SYSTEM_TYPES and body.system_type not in CLOUD_SYSTEM_TYPES:
        raise HTTPException(status_code=400, detail=f"Unsupported system_type: {body.system_type}")

    body = body.model_copy(update=_sf_urls(body.system_type, body.base_url, body.token_url))
    secrets = {k: body.credentials.get(k, "") for k in _SECRET_KEYS}
    params = _draft_params(body, body.system_type, secrets)
    _require_endpoint_fields(body.system_type, params)
    return await _run_connection_test(body.system_type, params, [secrets[k] for k in _SECRET_KEYS if k != "client_id"])


@router.post("/systems/{system_id}/test-connection", response_model=TestConnectionResponse)
async def test_edited_connection(
    system_id: str,
    body: RegisterSystemRequest,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    role: str = Depends(require_permission("manage_systems", scope=scope_from_path)),
) -> TestConnectionResponse:
    """Test an existing system's edited, unsaved connection fields.

    The edit form sends the fields as they stand; a secret left empty falls back to the one
    stored for this system in this tenant, except when an endpoint field (host, client, system
    number, base URL, token URL or auth type) differs from the stored one: then every secret the
    connection uses must be typed again (422 otherwise), so a stored credential is never sent to
    a new endpoint. Nothing is saved and the system's health is not
    touched: the result describes the draft, not the stored connection.
    """
    if not _as_uuid(system_id):
        raise HTTPException(status_code=404, detail="System not found")
    await db.execute(text(f"SET app.tenant_id = '{str(tenant.id)}'"))
    stored = await _stored_connection(db, system_id, str(tenant.id))
    if stored is None:
        raise HTTPException(status_code=404, detail="System not found")
    system_type = stored["system_type"]
    auth_type = body.auth_type or stored["auth_type"]
    # A changed endpoint never receives a stored secret: it could be an attacker's host.
    changed = _endpoint_changes(stored, body)
    if changed:
        missing = _missing_secrets(stored, system_type, auth_type, body.credentials)
        if missing:
            raise HTTPException(status_code=422, detail=_reenter_message(changed, missing))

    from api.services.credential_store import decrypt_password

    secrets: dict[str, str] = {}
    for key in _SECRET_KEYS:
        typed = body.credentials.get(key, "")
        if typed or changed:
            secrets[key] = typed
            continue
        try:
            secrets[key] = decrypt_password(str(tenant.id), stored[key]) if stored.get(key) else ""
        except Exception:
            return TestConnectionResponse(connected=False, message="Failed to decrypt the stored credentials")

    # The type is the stored one (an edit cannot change it); an absent auth type keeps the stored one.
    # Router and SNC fields the form did not send keep the stored values.
    sent = body.model_fields_set
    route = {k: stored.get(k) for k in ("saprouter", "snc_mode", "snc_partnername", "snc_qop", "snc_myname",
                                        "interface_policy") if k not in sent}
    draft = body.model_copy(update={"auth_type": auth_type, **route})
    params = _draft_params(draft, system_type, secrets)
    _require_endpoint_fields(system_type, params)
    return await _run_connection_test(system_type, params, [secrets[k] for k in _SECRET_KEYS if k != "client_id"])


@router.post("/systems/{system_id}/test", response_model=TestConnectionResponse)
async def test_connection(
    system_id: str,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    role: str = Depends(require_permission("manage_systems", scope=scope_from_path)),
):
    """Test the connection to an SAP system, for any system_type. Admin and Steward only."""
    await db.execute(text(f"SET app.tenant_id = \'{str(tenant.id)}\'"))

    # LEFT JOIN — cloud systems using pure OAuth client-credentials never get a
    # system_credentials row, so an INNER JOIN here would 404 a system that exists.
    result = await db.execute(
        text("""
            SELECT s.system_type, s.host, s.client, s.sysnr, s.username, s.base_url, s.company_id,
                   s.auth_type, s.client_id_encrypted, s.client_secret_encrypted,
                   s.api_key_encrypted, sc.encrypted_password, s.token_url, s.discovery_status,
                   s.saprouter, s.snc_mode, s.snc_partnername, s.snc_qop, s.snc_myname, s.private_key_encrypted,
                   s.interface_policy
            FROM sap_systems s
            LEFT JOIN system_credentials sc ON sc.system_id = s.id
            WHERE s.id = :sid AND s.tenant_id = :tid
        """),
        {"sid": system_id, "tid": str(tenant.id)},
    )
    row = result.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="System not found")

    (system_type, host, client, sysnr, username, base_url, company_id, auth_type,
     client_id_encrypted, client_secret_encrypted, api_key_encrypted, encrypted_password,
     token_url, discovery_status) = row[:14]

    from api.services.credential_store import decrypt_password
    import os

    def safe_decrypt(value: Optional[str]) -> str:
        return decrypt_password(str(tenant.id), value) if value else ""

    try:
        password = safe_decrypt(encrypted_password)
        client_id = safe_decrypt(client_id_encrypted)
        client_secret = safe_decrypt(client_secret_encrypted)
        api_key = safe_decrypt(api_key_encrypted)
        private_key = safe_decrypt(getattr(row, "private_key_encrypted", None))
    except Exception:
        return TestConnectionResponse(connected=False, message="Failed to decrypt credentials")

    rfc_user = username or os.getenv("SAP_RFC_USER", "RFC_USER")
    params = {
        "host": host,
        "client": client,
        "sysnr": sysnr,
        "user": rfc_user,
        "password": password,
        "base_url": base_url,
        "company_id": company_id,
        "auth_type": auth_type,
        "username": (username or "") if system_type in CLOUD_SYSTEM_TYPES else "",
        "client_id": client_id,
        "client_secret": client_secret,
        "api_key": api_key,
        "private_key": private_key,
        "token_url": token_url or "",
        **rfc_route_params(row),
    }
    result = await _run_connection_test(system_type, params, [password, client_secret, api_key, private_key])
    if result.connected and not discovery_status:
        enqueue_discovery(str(tenant.id), system_id)  # first successful connect → learn the design
    if result.connected:
        await enqueue_config_load(db, str(tenant.id), system_id)  # no-op once a load exists
    return result


def enqueue_discovery(tenant_id: str, system_id: str) -> Optional[str]:
    """Queue source-design discovery; never fails the calling request."""
    try:
        from workers.tasks.run_discovery import discover_system
        return discover_system.delay(tenant_id, system_id).id
    except Exception as e:
        logger.warning(f"could not enqueue discovery for {system_id}: {e}")
        return None


@router.post("/systems/{system_id}/sync")
async def trigger_sync(
    system_id: str,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    role: str = Depends(require_permission("trigger_sync", scope=scope_from_path)),
):
    """Trigger a manual sync for all active profiles on this system."""
    await db.execute(text(f"SET app.tenant_id = \'{str(tenant.id)}\'"))

    result = await db.execute(
        text("""
            SELECT id FROM sync_profiles
            WHERE system_id = :sid AND tenant_id = :tid AND active = true
        """),
        {"sid": system_id, "tid": str(tenant.id)},
    )
    profiles = result.fetchall()

    if not profiles:
        raise HTTPException(status_code=404, detail="No active sync profiles found")

    from workers.tasks.run_sync import run_sync
    job_ids = []
    for p in profiles:
        result = run_sync.delay(str(p[0]), str(tenant.id), trigger="manual", requested_by=current_user_label())
        job_ids.append(str(result.id))

    return {"status": "enqueued", "profile_count": len(profiles), "job_ids": job_ids}


# ── Sync Profile CRUD ───────────────────────────────────────────────────────


async def _profile_response(db: AsyncSession, tenant: Tenant, profile_id: str) -> SyncProfileResponse:
    row = (await db.execute(
        text("""
            SELECT id, system_id, domain, tables, schedule_cron, active,
                   last_run_at::text, next_run_at::text, extraction_mode
            FROM sync_profiles WHERE id = :pid AND tenant_id = :tid
        """),
        {"pid": profile_id, "tid": str(tenant.id)},
    )).fetchone()
    return SyncProfileResponse(
        id=str(row[0]), system_id=str(row[1]), domain=row[2],
        tables=row[3], schedule_cron=row[4], active=row[5],
        last_run_at=row[6], next_run_at=row[7], extraction_mode=row[8] or "full",
    )


@router.post("/systems/{system_id}/profiles", response_model=SyncProfileResponse)
async def create_sync_profile(
    system_id: str,
    body: CreateSyncProfileRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    role: str = Depends(require_permission("manage_systems", scope=scope_from_path)),
):
    """Create a sync profile for an SAP system. The same service as POST /api/v1/schedules; the first run is left to
    the beat task's next pass (next_run_at stays empty). Idempotent on (system, domain): a retry, such as setup
    sending again after a partial failure, gets the existing profile back instead of a second one. An unlicensed
    domain is refused (402) here, before anything is scheduled."""
    from api.middleware.licence import enforce_licensed_modules
    enforce_licensed_modules(request, [body.domain])
    if _as_uuid(system_id):
        # ponytail: check-then-insert, two concurrent first calls can still both insert; a partial unique index on
        # (tenant_id, system_id, domain) would close it, but /schedules deliberately allows several per domain.
        existing = (await db.execute(text(
            "SELECT id FROM sync_profiles WHERE tenant_id = :tid AND system_id = :sid AND domain = :d LIMIT 1"),
            {"tid": str(tenant.id), "sid": system_id, "d": body.domain})).scalar()
        if existing:
            return await _profile_response(db, tenant, str(existing))
    row = await run_schedules.create_schedule(
        db, tenant.id, system_id=system_id, domain=body.domain, tables=body.tables, cron=body.schedule_cron,
        active=body.active, extraction_mode=body.extraction_mode, run_at_next_tick=True)
    await db.commit()
    attention.invalidate(tenant.id)
    return await _profile_response(db, tenant, str(row.id))


@router.get("/systems/{system_id}/profiles", response_model=list[SyncProfileResponse])
async def list_sync_profiles(
    system_id: str,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    role: str = Depends(require_permission("view", scope=scope_from_path)),
):
    """List sync profiles for a system."""
    await db.execute(text(f"SET app.tenant_id = \'{str(tenant.id)}\'"))

    result = await db.execute(
        text("""
            SELECT id, system_id, domain, tables, schedule_cron, active,
                   last_run_at::text, next_run_at::text, extraction_mode
            FROM sync_profiles
            WHERE system_id = :sid AND tenant_id = :tid
            ORDER BY domain
        """),
        {"sid": system_id, "tid": str(tenant.id)},
    )
    rows = result.fetchall()
    return [
        SyncProfileResponse(
            id=str(r[0]), system_id=str(r[1]), domain=r[2],
            tables=r[3], schedule_cron=r[4], active=r[5],
            last_run_at=r[6], next_run_at=r[7], extraction_mode=r[8] or "full",
        )
        for r in rows
    ]


@router.patch("/systems/{system_id}/profiles/{profile_id}", response_model=SyncProfileResponse)
async def update_sync_profile(
    system_id: str,
    profile_id: str,
    body: UpdateSyncProfileRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    role: str = Depends(require_permission("manage_systems", scope=scope_from_path)),
):
    """Change a profile's re-evaluation schedule or pause it. The next run is
    recomputed from the new cron so a change never fires an immediate sync."""
    changes: dict = {}
    if body.schedule_cron is not None:
        changes["cron"] = body.schedule_cron
    if body.active is not None:
        changes["active"] = body.active
    if body.extraction_mode is not None:
        changes["extraction_mode"] = body.extraction_mode
    if not changes:
        raise HTTPException(status_code=422, detail="Nothing to update")
    if not _as_uuid(system_id) or not _as_uuid(profile_id):
        raise HTTPException(status_code=404, detail="Sync profile not found")
    if body.active is not False:  # pausing an unlicensed profile is always allowed
        from api.middleware.licence import enforce_licensed_modules
        domain = (await db.execute(text("SELECT domain FROM sync_profiles WHERE id = :p AND tenant_id = :tid"),
                                   {"p": profile_id, "tid": str(tenant.id)})).scalar()
        if domain:
            enforce_licensed_modules(request, [domain])
    try:
        row = await run_schedules.update_schedule(db, tenant.id, profile_id, changes, system_id=system_id)
    except HTTPException as e:
        if e.status_code == 404:
            raise HTTPException(status_code=404, detail="Sync profile not found")
        raise
    await db.commit()
    attention.invalidate(tenant.id)
    return await _profile_response(db, tenant, str(row.id))


# ── Sync Runs ────────────────────────────────────────────────────────────────


@router.get("/systems/{system_id}/runs", response_model=list[SyncRunResponse])
async def list_sync_runs(
    system_id: str,
    limit: int = 20,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    role: str = Depends(require_permission("view", scope=scope_from_path)),
):
    """List sync run history for a system."""
    await db.execute(text(f"SET app.tenant_id = \'{str(tenant.id)}\'"))

    result = await db.execute(
        text("""
            SELECT sr.id, sr.profile_id, sr.started_at::text, sr.completed_at::text,
                   sr.rows_extracted, sr.findings_delta, sr.golden_records_updated,
                   sr.status, sr.error_detail, sr.ai_quality_score, sr.anomaly_flags
            FROM sync_runs sr
            JOIN sync_profiles sp ON sr.profile_id = sp.id
            WHERE sp.system_id = :sid AND sr.tenant_id = :tid
            ORDER BY sr.started_at DESC
            LIMIT :lim
        """),
        {"sid": system_id, "tid": str(tenant.id), "lim": limit},
    )
    rows = result.fetchall()
    return [
        SyncRunResponse(
            id=str(r[0]), profile_id=str(r[1]),
            started_at=r[2], completed_at=r[3],
            rows_extracted=r[4], findings_delta=r[5],
            golden_records_updated=r[6], status=r[7],
            error_detail=r[8], ai_quality_score=r[9],
            anomaly_flags=r[10],
        )
        for r in rows
    ]
