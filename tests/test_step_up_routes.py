"""Every route that approves, sends or opens a live write to SAP asks for a step-up (api/services/step_up.py).

A route carries ``require_step_up`` as a dependency, or calls it in its body (or in the one helper of its module every
live path goes through) before anything is written. The list below is the register; a new live-write route joins it,
and the second test fails when a module reaches the live-write gate (``gate.admit``) from a route that is not on it.
The behaviour itself (401 with X-Meridian-Step-Up, the five-minute window, the real production-writes route) is
proved in tests/test_mfa_sessions_pg.py.
"""
from __future__ import annotations

import inspect
import re

import pytest
from fastapi.routing import APIRoute

from api.services.step_up import require_step_up

# (method, path, how): "dep" a dependency of the route; "body" a call in the route's own body when it approves (a
# rejection never needs one) or enables; "helper:<name>" a call in that module-level helper, which the route reaches
# before any write.
STEP_UP_ROUTES = [
    ("POST", "/api/v1/writeback/approve/{approval_id}", "dep"),
    ("POST", "/api/v1/writeback/batches/{batch_id}/send", "dep"),
    ("POST", "/api/v1/writeback/batches/{batch_id}/run/resume", "dep"),
    ("POST", "/api/v1/writeback/batches/{batch_id}/run/retry-failed", "dep"),
    ("POST", "/api/v1/remediation/batches/{batch_id}/approve", "dep"),
    ("POST", "/api/v1/master-records/{record_id}/writeback/approve", "dep"),
    ("POST", "/api/v1/change-requests/{request_id}/decide", "body"),
    ("POST", "/api/v1/change-requests/{request_id}/retry", "dep"),
    ("POST", "/api/v1/migration/runs/{run_id}/load-approval", "body"),
    ("POST", "/api/v1/migration/runs/{run_id}/s4-load/load", "dep"),
    ("POST", "/api/v1/migration/runs/{run_id}/cloud-load/load", "dep"),
    ("POST", "/api/v1/migration/runs/{run_id}/fieldglass/upload", "dep"),
    ("POST", "/api/v1/runs/{run_id}/load/{destination}/load", "dep"),
    ("POST", "/api/v1/migration/runs/{run_id}/staging/load", "helper:_guarded"),
    ("POST", "/api/v1/migration/runs/{run_id}/staging/filled/load", "helper:_guarded"),
    ("POST", "/api/v1/migration/runs/{run_id}/staging/template/cockpit-file", "dep"),
    ("POST", "/api/v1/migration/move/plans/{plan_id}/live-approval", "body"),
    ("POST", "/api/v1/migration/move/reconciliations/{recon_id}/undo-approval", "body"),
    ("POST", "/api/v1/migration/move/plans/{plan_id}/runs", "helper:_require_live_gates"),
    ("POST", "/api/v1/migration/move/plans/{plan_id}/delta", "helper:_require_live_gates"),
    ("POST", "/api/v1/migration/move/runs/{run_id}/resume", "helper:_require_live_gates"),
    ("POST", "/api/v1/migration/move/runs/{run_id}/retry-failed", "helper:_require_live_gates"),
    ("POST", "/api/v1/migration/move/reconciliations/{recon_id}/undo", "helper:_require_live_gates"),
    ("PATCH", "/api/v1/systems/{system_id}/production-writes", "body"),
    ("PUT", "/api/v1/systems/{system_id}/staging-database", "dep"),
    ("PUT", "/api/v1/systems/{system_id}/write-credential", "dep"),
    ("PUT", "/api/v1/auth/session-policy", "dep"),
    ("POST", "/api/v1/auth/mfa/reset/{user_id}", "dep"),
]


def _routes() -> dict[tuple[str, str], APIRoute]:
    from tests.test_all_routes_guarded import _routes as every_route  # descends into included routers

    out = {(m, path): r for path, r, _ in every_route() for m in r.methods}
    assert len(out) > 100, "route enumeration found almost nothing; the FastAPI router layout changed"
    return out


def _deps(dependant) -> set:  # type: ignore[no-untyped-def]
    found = {dependant.call}
    for d in dependant.dependencies:
        found |= _deps(d)
    return found


def _calls_step_up(fn) -> bool:  # type: ignore[no-untyped-def]
    return "await require_step_up(request)" in inspect.getsource(fn)


@pytest.mark.parametrize("method,path,how", STEP_UP_ROUTES, ids=[f"{m} {p}" for m, p, _ in STEP_UP_ROUTES])
def test_each_live_write_route_asks_for_a_step_up(method: str, path: str, how: str) -> None:
    route = _routes().get((method, path))
    assert route is not None, f"{method} {path} is not registered"
    if how == "dep":
        assert require_step_up in _deps(route.dependant), f"{method} {path} lacks Depends(require_step_up)"
        return
    fn = inspect.unwrap(route.endpoint)
    if how == "body":
        src = inspect.getsource(fn)
        assert _calls_step_up(fn), f"{method} {path} never calls require_step_up"
        # the call comes before the first write or commit of the route
        first = min((i for i in (src.find("db.commit"), src.find("INSERT"), src.find("UPDATE")) if i >= 0),
                    default=len(src))
        assert src.find("require_step_up") < first
        return
    helper = how.split(":", 1)[1]
    module = inspect.getmodule(fn)
    assert _calls_step_up(getattr(module, helper)), f"{module.__name__}.{helper} never calls require_step_up"
    assert re.search(rf"\b{helper}\(|\b_start\(", inspect.getsource(fn)), f"{method} {path} does not reach {helper}"


def test_every_route_that_opens_the_live_write_gate_is_registered_here() -> None:
    """A route whose own body admits a live write (``gate.admit``) must be on the list (or reach it through a helper
    on the list)."""
    listed = {(m, p) for m, p, _ in STEP_UP_ROUTES}
    missing = []
    for (m, p), r in _routes().items():
        fn = inspect.unwrap(r.endpoint)
        if "gate.admit(" in inspect.getsource(fn) and (m, p) not in listed:
            missing.append(f"{m} {p}")
    assert not missing, f"live-write routes without a step-up: {missing}"


def test_an_api_key_can_never_pass_the_step_up() -> None:
    import asyncio
    from types import SimpleNamespace

    from fastapi import HTTPException

    req = SimpleNamespace(state=SimpleNamespace(api_key_id="k1", session_claims={"su": 10**12}))
    with pytest.raises(HTTPException) as e:
        asyncio.run(require_step_up(req))  # type: ignore[arg-type]
    assert e.value.status_code == 403
