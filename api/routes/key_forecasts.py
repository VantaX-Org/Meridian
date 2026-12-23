"""Key and number collision forecast (docs/phase2/W2-semantic-spec.md section 11.2).
Spine stub: the router is empty and lane B adds the endpoints of section 11.2.
"""
from fastapi import APIRouter, Depends

from api.middleware.licence import licensed_module

router = APIRouter(prefix="/api/v1/key-forecasts", tags=["key-forecasts"], dependencies=[Depends(licensed_module())])
