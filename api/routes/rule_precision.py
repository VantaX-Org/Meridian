"""Rule precision, demotions and the review queue (docs/phase2/W2-semantic-spec.md section 11.1).
Spine stub: the router is empty and lane A adds the endpoints of section 11.1.
"""
from fastapi import APIRouter, Depends

from api.middleware.licence import licensed_module

router = APIRouter(prefix="/api/v1", tags=["rule-precision"], dependencies=[Depends(licensed_module())])
