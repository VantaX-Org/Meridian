"""fix_mining.store writes proposals in chunked multi-row statements, not one INSERT per candidate (no database)."""
from __future__ import annotations

import json

from api.services import fix_mining


class _Res:
    def __init__(self, rows):
        self._rows = rows

    def fetchall(self):
        return self._rows


class _Session:
    """Records each statement; answers like Postgres would for a table that starts empty."""

    def __init__(self):
        self.calls: list[dict] = []
        self.ids: dict[tuple, str] = {}

    def execute(self, _stmt, params):
        self.calls.append(params)
        out = []
        for m, fp in zip(params["m"], params["fp"]):
            new = (m, fp) not in self.ids
            out.append((m, fp, self.ids.setdefault((m, fp), f"id{len(self.ids)}"), new))
        return _Res(out)


def _cand(i, module="MM"):
    return {"module": module, "field": f"MARA.F{i}", "kind": "null", "table_name": "MARA", "fingerprint": f"fp{i}",
            "body": {"fix_value": str(i)}, "support_rows": i + 5, "confidence": 0.9, "sample_keys": [str(i)],
            "evidence": {"count": i + 5}}


def test_rows_are_chunked_and_identical():
    cands = [_cand(i) for i in range(12)]
    s = _Session()
    old = fix_mining.STORE_CHUNK
    fix_mining.STORE_CHUNK = 5
    try:
        out = fix_mining.store(s, "t1", cands, "fixes")
    finally:
        fix_mining.STORE_CHUNK = old
    assert len(s.calls) == 3  # ceil(12 / 5), not 12
    assert (out["created"], out["refreshed"], len(out["ids"])) == (12, 0, 12)
    assert all(p["t"] == "t1" and p["src"] == "fixes" for p in s.calls)
    for col, key in (("m", "module"), ("k", "kind"), ("f", "field"), ("fp", "fingerprint"), ("n", "support_rows"),
                     ("c", "confidence")):
        assert [v for p in s.calls for v in p[col]] == [c[key] for c in cands]
    assert [json.loads(v) for p in s.calls for v in p["b"]] == [c["body"] for c in cands]
    assert [json.loads(v) for p in s.calls for v in p["ev"]] == [c["evidence"] for c in cands]
    assert out["by_fingerprint"]["fp3"] == s.ids[("MM", "fp3")]


def test_repeat_fingerprint_in_one_chunk_counts_as_refresh_and_last_wins():
    a, b = _cand(1), _cand(1)
    b["body"] = {"fix_value": "second"}
    s = _Session()
    out = fix_mining.store(s, "t1", [a, b], "fixes")
    assert len(s.calls) == 1 and [json.loads(v) for v in s.calls[0]["b"]] == [{"fix_value": "second"}]
    assert (out["created"], out["refreshed"], len(out["ids"])) == (1, 1, 2)
