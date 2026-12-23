"""The replay engine run for real (rules, frames, dataset reader, DDIC pass, DuckDB sort) without a database: the
bundle supplies every input, the object store is a dict. Two runs agree, and the bundle's rule files win over the
files on disk. tests/test_replay_pg.py runs the same engine against Postgres."""
from __future__ import annotations

import io
from pathlib import Path
from types import SimpleNamespace

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from api.services import replay as rp
from api.services.replay_inputs import RunInputs
from tests.test_replay_support import FakeStore
from workers import dataset

RULES = """module: material_master
rules:
- id: MM001
  field: MARA.MATNR
  check_class: null_check
  severity: critical
  dimension: completeness
  message: Material number is mandatory
- id: MM002
  field: MARA.MATNR
  check_class: regex_check
  pattern: '^[A-Z0-9-]+$'
  severity: critical
  dimension: validity
  message: Material number must be upper case
"""


class Session:
    """The engine reads the database only for a system's own configuration; with no system it reads nothing."""

    def commit(self):
        pass

    def get_bind(self):
        return None


@pytest.fixture
def world(monkeypatch, tmp_path):
    from api.services import suppression
    from checks import runner
    st = FakeStore()
    buf = io.BytesIO()
    pq.write_table(pa.table({"MARA.MATNR": pa.array(["MAT-1", "mat-2", "mat-3", "MAT-4"], pa.string())}), buf)
    st.objects["staging/t/v/MARA.parquet"] = buf.getvalue()
    monkeypatch.setattr(dataset, "_client", lambda: st)
    monkeypatch.setattr(suppression, "filter_parquet", lambda n, d: (d, {}, None))
    rules = tmp_path / "disk"
    (rules / "ecc").mkdir(parents=True)
    (rules / "ecc" / "material_master.yaml").write_text(RULES.replace("[A-Z0-9-]", "[A-Za-z0-9-]"))  # disk differs from the run
    monkeypatch.setattr(runner, "RULES_DIR", rules)
    runner.generated_rule_ids.cache_clear()
    runner.is_overlay.cache_clear()
    inputs = RunInputs(modules=["material_master"], rule_set="rs", rule_files={"ecc/material_master.yaml": RULES.encode()},
                       shared_files={}, overrides={}, generated_rules=[], reference_values={}, config_frames={},
                       suppressed_rules=[], suppressed_records={}, cost_model={}, as_of=None,
                       sap_utc_offset_seconds=None, engine_version=None)
    return SimpleNamespace(inputs=inputs, tmp=tmp_path)


def _run(w, name, rules="as_run"):
    meta = {"dataset_path": "staging/t/v/", "modules": ["material_master"]}
    findings, records = rp._run_engine(Session(), "t", "v", meta, w.inputs, rules, ["material_master"],
                                       w.tmp / name, b"k" * 32)
    return findings, pq.read_table(records).to_pylist() if list(Path(records).glob("*.parquet")) else []


def test_engine_runs_the_bundles_rules_not_the_files_on_disk(world):
    findings, records = _run(world, "a")
    by = {f["check_id"]: f for f in findings}
    assert by["MM002"]["affected_count"] == 2 and by["MM002"]["total_count"] == 4 and by["MM002"]["rule_hash"]
    assert by["MM001"]["affected_count"] == 0 and by["MM002"]["field"] == "MARA.MATNR"
    assert sorted(r["record_key"] for r in records) == ["MATNR=mat-2", "MATNR=mat-3"]
    assert all(r["check_id"] == "MM002" and r["grain"] == "MARA" for r in records)
    from checks import runner
    assert str(runner.RULES_DIR).endswith("disk")                       # restored after the run


def test_two_engine_runs_give_the_same_canonical_bytes(world):
    def canon(name):
        f, r = _run(world, name)
        return (b"".join(rp.canonical_findings(f)), b"".join(rp.canonical_records(r)))

    assert canon("a") == canon("b")


def test_current_rules_see_the_edited_file(world, monkeypatch):
    from checks import overrides
    monkeypatch.setattr(overrides, "load_overrides", lambda session: {})         # today's governance: none
    findings, records = _run(world, "c", rules="current")
    assert {f["check_id"]: f["affected_count"] for f in findings}["MM002"] == 0
    assert records and all(r["check_id"].startswith("DDIC") for r in records)   # the dictionary pass now reports the case
