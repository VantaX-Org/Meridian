"""Process evidence endpoints (docs/phase2/W3-process-spec.md section 13.1).

Spine stub: the router is registered in api/main.py and empty; lane A adds the endpoints. Paths are written in full
under /api/v1 because the section mixes /systems/{system_id}/... and top-level paths.
"""
from fastapi import APIRouter

router = APIRouter(prefix="/api/v1", tags=["process-evidence"])
