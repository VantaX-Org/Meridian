"""W5 endpoints (docs/phase2/W5-scale-aletheia-spec.md section 9.3). SPINE STUB: the router is registered and empty;
lane B (feature 14) owns this file and adds the routes.
"""
from fastapi import APIRouter, Depends

from api.middleware.licence import licensed_module

router = APIRouter(prefix="/api/v1", tags=["attributes"], dependencies=[Depends(licensed_module())])
