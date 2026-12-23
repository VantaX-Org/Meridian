"""Snapshots endpoints (docs/phase2/W1-foundation-spec.md section 10.1).

Spine stub: the router is registered in api/main.py and empty; lane A adds the endpoints.
"""
from fastapi import APIRouter

router = APIRouter(prefix="/api/v1/snapshots", tags=["snapshots"])
