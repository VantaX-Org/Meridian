"""Normalisation: units, the word list and description templates (docs/phase2/W2-semantic-spec.md section 11.3).
Spine stub: the router is empty and lane C adds the endpoints of section 11.3.
"""
from fastapi import APIRouter, Depends

from api.middleware.licence import licensed_module

router = APIRouter(prefix="/api/v1/normalisation", tags=["normalisation"], dependencies=[Depends(licensed_module())])
