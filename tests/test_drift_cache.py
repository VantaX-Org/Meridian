import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

from api.routes import objects


def test_drift_counts_computed_once_per_run_pair():
    objects._DRIFT_CACHE.clear()
    db = MagicMock()
    db.execute = AsyncMock(return_value=MagicMock(scalar=lambda: "scope"))
    row = {"baseline": {"version_id": "b"}, "drift": {"new_failing": 3}, "last_version_id": "v"}
    counts = AsyncMock(return_value={"totals": {"new": 1}})
    with patch.object(objects.compare_sets, "earlier_runs", AsyncMock(return_value=["a"])), \
         patch.object(objects.compare_sets, "counts", counts):
        r1 = asyncio.run(objects._drift_counts(db, row))
        r2 = asyncio.run(objects._drift_counts(db, row))
    assert r1 == r2 == {"totals": {"new": 1}}
    assert counts.await_count == 1
