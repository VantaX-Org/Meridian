"""object_monitor._drift: cached per (run, baseline) so Home does not redo the record diff on every load, and a
failed diff shows as no drift instead of failing the portfolio."""
import asyncio
from contextlib import asynccontextmanager

from api.services import object_monitor as om


class _Redis:
    def __init__(self):
        self.store = {}

    def get(self, k):
        return self.store.get(k)

    def setex(self, k, _ttl, v):
        self.store[k] = v


class _Db:
    async def execute(self, *_a, **_k):
        class _R:
            def fetchone(self):
                return None
        return _R()

    @asynccontextmanager
    async def begin_nested(self):
        yield


def test_drift_is_computed_once_then_served_from_cache(monkeypatch):
    calls = []

    async def change(_db, _t, vid, _m, baseline_id=None):
        calls.append(vid)
        return {"previous": {"version_id": "p", "run_at": "2026-12-01T00:00:00"},
                "objects": [{"module": "material_master", "new": 3, "fixed": 1,
                             "rules": {"newly_failing": [], "recovered": [], "newly_failing_total": 0,
                                       "recovered_total": 0}}]}

    monkeypatch.setattr(om, "run_change", change)
    monkeypatch.setattr(om, "get_redis", lambda: _Redis.shared)
    _Redis.shared = _Redis()
    first = asyncio.run(om._drift(_Db(), "t1", "v1"))
    second = asyncio.run(om._drift(_Db(), "t1", "v1"))
    assert calls == ["v1"]
    assert first == second
    assert second[1]["material_master"]["new_failing"] == 3


def test_failed_drift_is_no_drift_and_not_cached(monkeypatch):
    async def boom(*_a, **_k):
        raise RuntimeError("could not resize shared memory segment")

    r = _Redis()
    monkeypatch.setattr(om, "run_change", boom)
    monkeypatch.setattr(om, "get_redis", lambda: r)
    assert asyncio.run(om._drift(_Db(), "t1", "v1")) == om._NO_BASELINE
    assert r.store == {}
