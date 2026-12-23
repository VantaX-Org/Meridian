"""Run input bundles (docs/phase2 section 9.2) with the database and object store faked: same inputs, one bundle;
the round trip; a damaged bundle is refused; a failed store never fails the run. No database."""
from __future__ import annotations

import dataclasses

import pytest

from api.services import replay_inputs as ri
from api.services import storage


def _inputs(**kw) -> ri.RunInputs:
    base = dict(modules=["material_master"], rule_set="rs1", rule_files={"ecc/material_master.yaml": b"rules: []\n\xff"},
                shared_files={"value_lexicon.yaml": b"placeholders: []\n"}, overrides={"MM-1": {"enabled": False}},
                generated_rules=[{"id": "FS-1", "field": "MARA.MTART"}], reference_values={"T134.MTART": ["FERT", "ROH"]},
                config_frames={"T370T": [{"T370T.STATUS": "1"}]}, suppressed_rules=["MM-9"],
                suppressed_records={"MM-2": ["MATNR=1"]}, cost_model={"hourly": 40}, as_of="2026-12-01",
                sap_utc_offset_seconds=7200, engine_version="2.0")
    return ri.RunInputs(**{**base, **kw})


class Session:
    """run_input_bundles as a dict; every other statement is recorded."""

    def __init__(self):
        self.rows, self.other = {}, []

    def execute(self, stmt, p=None):
        sql, p = str(stmt), p or {}
        rows = self.rows

        class R:
            def scalar(self_):
                if "FROM run_input_bundles" in sql and "object_key" in sql:
                    return rows.get(p["s"], {}).get("key")
                if "FROM run_input_bundles" in sql:
                    return 1 if p["s"] in rows else None
        if "INSERT INTO run_input_bundles" in sql:
            rows[p["s"]] = {"key": p["k"], "bytes": p["n"]}
        elif "FROM run_input_bundles" not in sql:
            self.other.append((sql, p))
        return R()


@pytest.fixture
def store(monkeypatch):
    objects = {}
    monkeypatch.setattr(storage, "upload_file", lambda b, k, d, ct="": objects.__setitem__(k, d) or k)
    monkeypatch.setattr(storage, "download_file", lambda b, k: objects[k])
    return objects


def test_same_inputs_one_bundle(store):
    s = Session()
    a = ri.capture(s, "t1", "v1", _inputs())
    b = ri.capture(s, "t1", "v2", _inputs())
    assert a == b and len(a) == 64 and len(store) == 1 and list(store) == [f"rulepacks/t1/{a}.json.gz"]
    assert ri.capture(s, "t1", "v3", _inputs(rule_set="rs2")) != a and len(store) == 2
    stamped = [p for sql, p in s.other if "input_bundle" in sql]
    assert [x["v"] for x in stamped] == ["v1", "v2", "v3"] and stamped[0]["s"] == a        # each version points at it


def test_bundle_round_trip(store):
    s, x = Session(), _inputs()
    sha = ri.capture(s, "t1", "v1", x)
    assert ri.load(s, "t1", sha) == x                                  # bytes (incl. 0xff) and nested values intact
    assert dataclasses.asdict(ri.load(s, "t1", sha))["rule_files"]["ecc/material_master.yaml"] == b"rules: []\n\xff"


def test_gzip_is_reproducible(store):
    s = Session()
    sha = ri.capture(s, "t1", "v1", _inputs())
    first = bytes(store[f"rulepacks/t1/{sha}.json.gz"])
    store.clear(); s.rows.clear()
    ri.capture(s, "t1", "v2", _inputs())
    assert bytes(store[f"rulepacks/t1/{sha}.json.gz"]) == first         # mtime 0: no clock in the bytes


def test_damaged_or_missing_bundle_is_refused(store):
    s = Session()
    sha = ri.capture(s, "t1", "v1", _inputs())
    key = f"rulepacks/t1/{sha}.json.gz"
    import gzip
    store[key] = gzip.compress(b'{"modules":[]}', mtime=0)
    with pytest.raises(ValueError):
        ri.load(s, "t1", sha)
    with pytest.raises(FileNotFoundError):
        ri.load(s, "t1", "0" * 64)


def test_a_failed_store_never_fails_the_run(monkeypatch):
    def boom(*a, **k):
        raise OSError("store down")
    monkeypatch.setattr(storage, "upload_file", boom)
    assert ri.capture(Session(), "t1", "v1", _inputs()) is None


def test_off_means_off(monkeypatch, store):
    from api.config import settings
    monkeypatch.setattr(settings, "replay", False)
    assert ri.capture(Session(), "t1", "v1", _inputs()) is None and store == {}
