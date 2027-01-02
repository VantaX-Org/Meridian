"""
GET /api/v1/licence — Returns the current cached licence manifest to a signed-in user.
GET /api/v1/licence/status — Public: only what the licence-needed page shows before sign-in.

Used by the customer frontend to:
- Show the licence status page (/settings/licence)
- Drive sidebar visibility (enabled_menu_items)
- Gate features (features object)
- Show expiry countdown
"""

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request

from api.deps import Tenant, get_db, get_tenant
from api.middleware import licence as licence_mw
from api.middleware.licence import get_cached_manifest
from api.services.api_keys import NOT_SERVICE_USER_SQL
from api.services.rbac import require_permission

router = APIRouter(prefix="/api/v1", tags=["licence"])


# The fields the signed-out licence-needed page shows. The full manifest (modules, menu items, features, LLM
# configuration, seats, rules) is for signed-in users only.
PUBLIC_STATUS_FIELDS = ("valid", "status", "expiry_date", "days_remaining", "tenant_id", "offline_grace")


@router.get("/licence/status")
async def get_licence_status() -> dict:
    """Public before sign-in (LocalAuthMiddleware): whether the licence is valid, its status and expiry, and the
    tenant id to quote to Meridian support. Nothing else from the manifest."""
    manifest = get_cached_manifest()
    return {k: manifest.get(k) for k in PUBLIC_STATUS_FIELDS}


@router.get("/licence")
async def get_licence(request: Request, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    """Return the current licence manifest as cached from the last validation.

    Includes: valid, status, tier, expiry, days_remaining, enabled_modules,
    enabled_menu_items, features, llm_config, last_validated, latest_version,
    release_notes.
    Does NOT re-validate — uses the in-memory cache refreshed every 6 hours.
    Platform-update UI should prefer GET /api/v1/system/update-status instead
    (api/routes/system_update.py) — it does the version comparison server-side.
    """
    return await _with_seats(db, tenant)


@router.post("/licence/validate", dependencies=[Depends(require_permission("manage_system"))])
async def validate_licence(db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    """Check the licence with Meridian HQ now instead of waiting for the 6-hour refresh.

    Updates the same in-memory caches the licence middleware does and returns the
    fresh manifest in the shape of GET /api/v1/licence. 503 when HQ cannot be reached.
    """
    result, outcome = await licence_mw.revalidate()
    if result is None or outcome == "cutoff":
        raise HTTPException(status_code=503, detail="Meridian HQ could not be reached. Try again shortly")
    return await _with_seats(db, tenant)


async def seats_for(db: AsyncSession, tenant: Tenant) -> tuple[int, Optional[int]]:
    """(seats in use, seat limit or None for no limit).

    In use = the tenant's active users, invited ones included (they will sign in), suspended ones not.
    Service accounts (API keys, api/services/api_keys.py) never sign in and are not seats.
    The limit is the manifest's ``seats``, else ``max_users``."""
    await db.execute(text(f"SET app.tenant_id = '{str(tenant.id)}'"))
    used = await db.execute(text(f"SELECT COUNT(*) FROM users WHERE tenant_id = :tid AND is_active AND {NOT_SERVICE_USER_SQL.format(col='email')}"), {"tid": str(tenant.id)})
    manifest = get_cached_manifest()
    limit = manifest.get("seats", manifest.get("max_users"))
    return int(used.scalar() or 0), int(limit) if isinstance(limit, (int, float)) and limit > 0 else None


async def _with_seats(db: AsyncSession, tenant: Tenant) -> dict:
    """The cached manifest with the tenant's seats in use."""
    manifest = dict(get_cached_manifest())
    manifest["seats_used"], _ = await seats_for(db, tenant)
    manifest.setdefault("seats", manifest.get("max_users"))
    return manifest
