"""replay.execute end to end with the rules engine, database, ledger and object store faked: the three canonical
files, their digests, the comparison with the original, two replays byte for byte, and what is guaranteed.
The engine itself is run for real by tests/test_replay_pg.py. No database."""
from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import duckdb
import pytest

from api.services import columnar, ledger, replay as rp, replay_inputs, snapshot_store, storage

T, V = "t-1", "v-1"
T0 = datetime(2026, 12, 1, tzinfo=timezone.utc)

FINDINGS = [
    {"module": "material_master", "check_id": "MM-002", "field": "MARA.MTART", "severity": "high", "dimension": "validity",
     "affected_count": 2, "total_count": 5, "pass_rate": 60.0, "rule_hash": "h2", "error": None},
    {"module": "material_master", "check_id": "MM-001", "field": "MARA.MATKL", "severity": "low", "dimension": "completeness",
     "affected_count": 0, "total_count": 5, "pass_rate": 100.0, "rule_hash": "h1", "error": None},
]
RECORDS = [("MM-002", "MATNR=2", "ab" * 32), ("MM-002", "MATNR=1", "cd" * 32), ("MM-002", "MATNR=1", "cd" * 32)]  # one repeated key


def _engine(tmp_dir_factory):
    def run(session, tenant, version, meta, inputs, rules, modules, tmp, key):
        sp = rp._Spool(tmp / "records")
        for check, k, h in RECORDS:
            sp.add("material_master", check, "MARA", [k], [h])
        sp.flush()
        return list(FINDINGS), sp.dir
    return run


class Rows:
    def __init__(self, row):
        self.row = row

    def mappings(self):
        return self

    def first(self):
        return self.row

    def scalar(self):
        return {"modules": ["material_master"]}


class Session:
    def __init__(self, row):
        self.row, self.commits = row, 0

    def execute(self, stmt, p=None):
        return Rows(self.row)

    def commit(self):
        self.commits += 1

    def rollback(self):
        pass


class Store:
    def __init__(self):
        self.files = {}

    def fput_object(self, bucket, key, path, ct):
        self.files[key] = Path(path).read_bytes()


@pytest.fixture
def env(monkeypatch):
    store, sets = Store(), []
    state = {"decisions": [{"check_id": "MM-002", "record_key": "MATNR=1", "decision": "waive",
                            "input_hash": bytes.fromhex("cd" * 32), "ledger_seq": 3, "decided_at": T0,
                            "actor_label": "ana", "approver_label": None}],
             "events": [], "orig_engine": "2.0", "bundle": "b" * 64}
    row = {"id": "r-1", "version_id": V, "kind": "replay", "rules": "as_run", "bundle_sha256": state["bundle"],
           "ledger_seq": 5, "modules": ["material_master"]}
    orig_sha = {}

    def original():
        findings = rp._Sink().write(rp.canonical_findings(reversed(FINDINGS)))      # the stored run: other row order
        records = rp._Sink().write(rp.canonical_records(
            ({"module": "material_master", "check_id": c, "grain": "MARA", "record_key": k, "input_hash": h}
             for c, k, h in sorted(set(RECORDS))), presorted=True))
        work = rp._Sink().write(rp._worklist_lines(
            ({"module": "material_master", "check_id": c, "grain": "MARA", "record_key": k, "input_hash": h}
             for c, k, h in sorted(set(RECORDS))), state["decisions"]))
        f, r, w = findings.close(), records.close(), work.close()
        return {"id": "o-1", "bundle_sha256": state["bundle"], "ledger_seq": 5, "modules": ["material_master"],
                "engine_version": state["orig_engine"], "manifest_sha256": "m", "result_sha256": rp.result_digest(f, r, w),
                "rule_set": "rs", "created_at": T0}

    monkeypatch.setattr(rp, "_original", lambda s, t, v: original())
    monkeypatch.setattr(rp, "_run_engine", _engine(None))
    monkeypatch.setattr(rp, "_set", lambda s, rid, **cols: sets.append(cols))
    monkeypatch.setattr(rp, "_diff_counts", lambda s, t, v, tmp: {"findings_new": 0})
    monkeypatch.setattr(rp, "engine_version", lambda: "2.0")
    monkeypatch.setattr(storage, "get_minio_client", lambda: store)
    monkeypatch.setattr(ledger, "tenant_key", lambda s, t: b"k" * 32)
    monkeypatch.setattr(ledger, "as_of", lambda s, t, scope, seq: iter(state["decisions"]))
    monkeypatch.setattr(snapshot_store, "manifest", lambda s, t, v: {"manifest_sha256": "m", "purged": False, "events": state["events"]})
    monkeypatch.setattr(replay_inputs, "load", lambda s, t, sha: type("I", (), {"shared_files": {}})())

    @contextmanager
    def connect(**kw):
        con = duckdb.connect()
        yield con
        con.close()
    monkeypatch.setattr(columnar, "connect", connect)
    monkeypatch.setattr(columnar, "stream", lambda con, sql, params=None, batch_rows=50_000:
                        iter(con.execute(sql, params or []).fetch_record_batch(batch_rows)))
    return {"store": store, "sets": sets, "state": state, "row": row, "session": Session(row)}


def _run(env, **row):
    env["sets"].clear()
    env["store"].files.clear()
    out = rp.execute(Session({**env["row"], **row}), T, "r-1")
    return out, env["sets"][-1], dict(env["store"].files)


def test_replay_is_byte_identical_to_original(env):
    out, done, files = _run(env)
    assert out["status"] == "done" and done["status"] == "done"
    assert done["matches_original"] is True and done["guarantee"] == {"byte_exact": True, "reasons": []}
    assert sorted(files) == [f"replays/{T}/r-1/{n}" for n in ("findings.jsonl", "records.jsonl", "worklist.jsonl")]
    findings = [json.loads(x) for x in files[f"replays/{T}/r-1/findings.jsonl"].splitlines()]
    assert [f["check_id"] for f in findings] == ["MM-001", "MM-002"]
    records = [json.loads(x) for x in files[f"replays/{T}/r-1/records.jsonl"].splitlines()]
    assert [r["record_key"] for r in records] == ["MATNR=1", "MATNR=2"]          # sorted, repeated key once
    work = {json.loads(x)["record_key"]: json.loads(x) for x in files[f"replays/{T}/r-1/worklist.jsonl"].splitlines()}
    assert work["MATNR=1"]["state"] == "accepted" and work["MATNR=1"]["actor_label"] == "ana"
    assert work["MATNR=2"]["state"] == "open" and work["MATNR=2"]["decision"] is None
    assert done["counts"] == {"findings": 2, "failing_records": 2, "worklist": {"accepted": 1, "open": 1}}


def test_two_replays_are_byte_identical(env):
    _, a, fa = _run(env)
    _, b, fb = _run(env)
    assert [fa[k] for k in sorted(fa)] == [fb[k] for k in sorted(fb)] and a["result_sha256"] == b["result_sha256"]


def test_a_later_decision_changes_only_the_work_list(env):
    _, base, _ = _run(env)
    env["state"]["decisions"].append({"check_id": "MM-002", "record_key": "MATNR=2", "decision": "reject",
                                      "input_hash": bytes.fromhex("ab" * 32), "ledger_seq": 6, "decided_at": T0,
                                      "actor_label": "bo", "approver_label": None})
    _, later, _ = _run(env)
    assert later["findings_sha256"] == base["findings_sha256"] and later["records_sha256"] == base["records_sha256"]
    assert later["worklist_sha256"] != base["worklist_sha256"]


def test_engine_change_and_erasure_are_declared_not_claimed(env):
    env["state"]["orig_engine"] = "1.9"
    _, done, _ = _run(env)
    assert done["guarantee"] == {"byte_exact": False, "reasons": ["engine_version"]}
    env["state"]["orig_engine"] = "2.0"
    env["state"]["events"] = [{"event": "compacted", "at": "2026-12-09T00:00:00+00:00"}]
    _, done, _ = _run(env)
    assert done["guarantee"]["reasons"] == ["erasure_applied"] and done["matches_original"] is True


def test_current_rules_are_not_byte_exact_by_definition(env):
    _, done, _ = _run(env, rules="current")
    assert done["guarantee"]["reasons"] == ["current_rules"]


def test_purged_snapshot_fails_with_a_clear_message(env, monkeypatch):
    monkeypatch.setattr(snapshot_store, "manifest", lambda s, t, v: {"purged": True})
    out, done, files = _run(env)
    assert out["status"] == "failed" and "purged" in done["error"] and files == {}


def test_request_validation_maps_to_statuses(monkeypatch):
    class S:
        def __init__(self, meta):
            self.meta = meta

        def execute(self, *a, **k):
            meta = self.meta
            return type("R", (), {"scalar": lambda s: meta})()

    monkeypatch.setattr(snapshot_store, "manifest", lambda s, t, v: None)
    with pytest.raises(rp.ReplayError) as e:
        rp.request(S(None), T, V)
    assert e.value.status == 404
    with pytest.raises(rp.ReplayError) as e:
        rp.request(S({}), T, V)
    assert e.value.status == 409                                        # no sealed snapshot
    monkeypatch.setattr(snapshot_store, "manifest", lambda s, t, v: {"purged": True})
    with pytest.raises(rp.ReplayError) as e:
        rp.request(S({}), T, V)
    assert e.value.status == 410
    monkeypatch.setattr(snapshot_store, "manifest", lambda s, t, v: {"purged": False})
    monkeypatch.setattr(rp, "_original", lambda s, t, v: None)
    with pytest.raises(rp.ReplayError) as e:
        rp.request(S({}), T, V, rules="as_run")                         # no original, nothing to run "as run"
    assert e.value.status == 409
