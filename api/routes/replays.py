"""Replays endpoints (docs/phase2/W1-foundation-spec.md section 10.5).

Spine stub: the router is registered in api/main.py and empty; lane C adds the endpoints.
"""
from fastapi import APIRouter

router = APIRouter(prefix="/api/v1/replays", tags=["replays"])
