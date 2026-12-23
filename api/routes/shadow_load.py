"""Shadow load endpoints (docs/phase2/W4-programme-spec.md section 9.1). Lane A builds the routes; the router is
registered by the spine. Every route carries ``require_permission`` (tests/test_all_routes_guarded.py)."""
from fastapi import APIRouter, Depends

from api.middleware.licence import licensed_module

router = APIRouter(prefix="/api/v1", tags=["shadow-load"], dependencies=[Depends(licensed_module())])
