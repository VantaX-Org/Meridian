"""W5 endpoints (docs/phase2/W5-scale-aletheia-spec.md section 9.5). SPINE STUB: the router is registered and empty;
lane C (feature 21) owns this file and adds the routes.
"""
from fastapi import APIRouter, Depends

from api.middleware.licence import licensed_module

router = APIRouter(prefix="/api/v1", tags=["rule-packs"], dependencies=[Depends(licensed_module())])
