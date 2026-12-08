"""GET /fix-quality: per-issue coverage, steward acceptance and band calibration, tenant set first, scoped objects."""

import asyncio
import uuid
from types import SimpleNamespace

from api.routes.fix_quality import build, fix_quality


class _Res:
    def __init__(self, rows):
        self.rows = rows

    def all(self):
        return self.rows


class _DB:
    def __init__(self, results):
        self.results, self.calls = list(results), []

    async def execute(self, stmt, params=None):
        self.calls.append((str(stmt), params or {}))
        return _Res(self.results.pop(0))


TENANT = SimpleNamespace(id=uuid.uuid4())
COV = [("material_master", "MM-001", 100, 40), ("material_master", "MM-002", 50, 0), ("hcm", "HR-001", 10, 10)]
DEC = [("material_master", "MM-001", "high", 30, 27), ("material_master", "MM-001", "low", 10, 2),
       ("material_master", "MM-003", "medium", 5, 5)]


def test_coverage_is_per_open_issue_and_acceptance_per_decision():
    out = build(COV, DEC)
    mm = next(m for m in out["modules"] if m["module"] == "material_master")
    assert (mm["open"], mm["with_fix"], mm["coverage"]) == (150, 40, round(40 / 150, 4))
    assert (mm["decided"], mm["kept"], mm["acceptance"]) == (45, 34, round(34 / 45, 4))
    r1 = next(r for r in mm["rules"] if r["check_id"] == "MM-001")
    assert (r1["coverage"], r1["acceptance"]) == (0.4, round(29 / 40, 4))
    r3 = next(r for r in mm["rules"] if r["check_id"] == "MM-003")
    assert r3["coverage"] is None and r3["acceptance"] == 1.0  # no open issue left, still decided
    assert next(r for r in mm["rules"] if r["check_id"] == "MM-002")["acceptance"] is None


def test_bands_compare_the_promise_with_what_stewards_kept():
    out = build(COV, DEC)
    mm = out["modules"][0]
    bands = {b["band"]: b for b in mm["bands"]}
    assert list(bands) == ["high", "medium", "low"]
    assert bands["high"]["promised"] == 0.9 and bands["high"]["share"] == 0.9
    assert bands["low"]["share"] == 0.2 and bands["low"]["low"] < 0.2 < bands["low"]["high"]
    assert bands["medium"]["decided"] == 5
    hcm = out["modules"][1]
    assert all(b["decided"] == 0 and b["share"] is None and b["low"] is None for b in hcm["bands"])


def test_route_sets_the_tenant_first_and_keeps_only_readable_objects():
    db = _DB([[], COV, DEC])
    req = SimpleNamespace(state=SimpleNamespace(object_scope=frozenset({"material_master"})))
    out = asyncio.run(fix_quality(req, module=None, db=db, tenant=TENANT))
    assert "set_config('app.tenant_id'" in db.calls[0][0]
    assert all(c[1] == {"t": str(TENANT.id), "m": None} for c in db.calls[1:])
    assert all("tenant_id = CAST(:t AS uuid)" in c[0] for c in db.calls[1:])
    assert [m["module"] for m in out["modules"]] == ["material_master"]
