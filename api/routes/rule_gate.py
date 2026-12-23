"""W5 endpoints (docs/phase2/W5-scale-aletheia-spec.md section 9.1). SPINE STUB: the router is registered and empty;
lane A (features 5 and 6) owns this file and adds the routes.
"""
from fastapi import APIRouter, Depends

from api.middleware.licence import licensed_module

router = APIRouter(prefix="/api/v1", tags=["rule-gate"], dependencies=[Depends(licensed_module())])
