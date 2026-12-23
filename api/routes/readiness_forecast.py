"""Readiness forecast and stage plan endpoints (docs/phase2/W4-programme-spec.md section 9.2). Lane B builds the
routes; the router is registered by the spine."""
from fastapi import APIRouter, Depends

from api.middleware.licence import licensed_module

router = APIRouter(prefix="/api/v1", tags=["readiness-forecast"], dependencies=[Depends(licensed_module())])
