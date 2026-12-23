"""Run input bundles against real Postgres (docs/phase2 section 9.2): one bundle for equal inputs, the round trip,
and the version pointing at its bundle."""
from __future__ import annotations

import os

import pytest
from sqlalchemy import text

from tests import test_replay_support as sup

pytestmark = pytest.mark.skipif(not os.getenv("MERIDIAN_TEST_DB_URL"), reason="requires MERIDIAN_TEST_DB_URL")


def inputs(**kw):
    from api.services.replay_inputs import RunInputs
    base = dict(modules=["material_master"], rule_set="rs1", rule_files={"ecc/material_master.yaml": b"rules: []\n\xff"},
                shared_files={"value_lexicon.yaml": b"x: 1\n"}, overrides={"MM1": {"enabled": False}},
                generated_rules=[{"id": "FS-1", "field": "MARA.MTART"}], reference_values={"T134.MTART": ["FERT", "ROH"]},
                config_frames={"T370T": [{"T370T.STATUS": "1"}]}, suppressed_rules=["MM9"],
                suppressed_records={"MM2": ["MATNR=1"]}, cost_model={"hourly": 40}, as_of="2026-12-01",
                sap_utc_offset_seconds=7200, engine_version="2.0")
    return RunInputs(**{**base, **kw})


def test_same_inputs_one_bundle(monkeypatch):
    from api.services import replay_inputs as ri
    eng = sup.owner_engine()
    store = sup.fake_object_store(monkeypatch)
    tid = sup.tenant(eng)
    v1, v2 = sup.version(eng, tid), sup.version(eng, tid)
    with sup.session(eng, tid) as s:
        a, b = ri.capture(s, tid, v1, inputs()), ri.capture(s, tid, v2, inputs())
        s.commit()
        n = s.execute(text("SELECT count(*) FROM run_input_bundles WHERE tenant_id = :t"), {"t": tid}).scalar()
        stamped = s.execute(text("SELECT metadata->>'input_bundle' FROM analysis_versions WHERE id IN (:a, :b)"),
                            {"a": v1, "b": v2}).scalars().all()
    assert a == b and n == 1 and store.uploads == [f"rulepacks/{tid}/{a}.json.gz"] and stamped == [a, a]


def test_bundle_round_trip(monkeypatch):
    from api.services import replay_inputs as ri
    eng = sup.owner_engine()
    sup.fake_object_store(monkeypatch)
    tid = sup.tenant(eng)
    x = inputs()
    with sup.session(eng, tid) as s:
        sha = ri.capture(s, tid, sup.version(eng, tid), x)
        s.commit()
        assert ri.load(s, tid, sha) == x
    other = sup.tenant(eng)
    with sup.session(eng, other) as s, pytest.raises(FileNotFoundError):
        ri.load(s, other, sha)                                         # another tenant has no such bundle
