"""Step-up authentication before a live write is approved, sent or opened: a fresh proof of the person behind the
session before a sensitive operation (docs/security/mfa-sessions.md maps it to the ASVS).

``require_step_up`` is a route dependency. The session must have signed in, or typed its password or authenticator
code again (POST /api/v1/auth/step-up; single sign-on users re-authenticate at their identity provider), within the
last five minutes (``api.services.local_auth.STEP_UP_SECONDS``). Otherwise the route answers 401 with the header
``X-Meridian-Step-Up: required`` before it runs: the page opens the step-up sheet and repeats the request once the
person has confirmed (frontend/lib/api/client.ts). An API key is never a person, so it cannot approve a live write.

Routes that carry it (tests/test_step_up_routes.py holds the list): every approval of a live SAP write, every send
or resume of one, and opening or closing a production system to writes.
"""
from __future__ import annotations

from fastapi import HTTPException, Request

from api.services.local_auth import stepped_up

STEP_UP_HEADER = "X-Meridian-Step-Up"
STEP_UP_DETAIL = "Confirm it is you: type your password or authenticator code again to approve a live write."
API_KEY_DETAIL = "An API key cannot approve or send a live write to SAP. A person signed in to Meridian does it."


def step_up_fresh(claims: dict | None) -> bool:
    """Whether the verified session claims carry a sign-in or step-up within the window."""
    return bool(claims) and stepped_up(claims or {})


async def require_step_up(request: Request) -> None:
    """Refuse the request unless the person re-authenticated within the last five minutes."""
    if getattr(request.state, "api_key_id", None):
        raise HTTPException(status_code=403, detail=API_KEY_DETAIL)
    if not step_up_fresh(getattr(request.state, "session_claims", None)):
        raise HTTPException(status_code=401, detail=STEP_UP_DETAIL, headers={STEP_UP_HEADER: "required"})
