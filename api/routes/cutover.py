"""Cutover simulation endpoints (docs/phase2/W4-programme-spec.md section 9.3). Lane C builds the routes; the
router is registered by the spine."""
from fastapi import APIRouter, Depends

from api.middleware.licence import licensed_module

router = APIRouter(prefix="/api/v1", tags=["cutover"], dependencies=[Depends(licensed_module())])
