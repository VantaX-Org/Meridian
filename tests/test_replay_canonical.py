"""The canonical replay artefact (docs/phase2 section 9.4): line format and order, the work list state table, the
digests, and the pieces a replay is built from. No database."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

from api.services import replay as rp


def _finding(**kw):
    return {"module": "material_master", "check_id": "MM-001", "field": "MARA.MTART", "severity": "high",
            "dimension": "completeness", "affected_count": 3, "total_count": 10, "pass_rate": 70.0,
            "rule_hash": "abc", "error": None, **kw}


def test_line_format_and_order():
    rows = [_finding(module="vendor_master", check_id="V-2"), _finding(check_id="MM-002", pass_rate=Decimal("66.6666666")),
            _finding(check_id="MM-001")]
    lines = list(rp.canonical_findings(rows))
    assert all(ln.endswith(b"\n") and b"\r" not in ln and b": " not in ln and b", " not in ln for ln in lines)
    parsed = [json.loads(ln) for ln in lines]
    assert [(p["module"], p["check_id"]) for p in parsed] == [("material_master", "MM-001"), ("material_master", "MM-002"),
                                                             ("vendor_master", "V-2")]
    first = lines[0].decode()
    assert list(json.loads(first)) == sorted(json.loads(first))          # keys in sorted order
    assert first.startswith('{"affected_count":3,"check_id":"MM-001"')
    assert parsed[0]["pass_rate"] == "70.000000" and parsed[1]["pass_rate"] == "66.666667"   # strings, six decimals
    assert parsed[0]["passed"] is False and parsed[0]["error"] is None

    recs = [{"module": "m", "check_id": "B", "grain": "", "record_key": "K=2", "input_hash": b"\x01\x02"},
            {"module": "m", "check_id": "A", "grain": "MARA", "record_key": "K=9", "input_hash": None},
            {"module": "m", "check_id": "A", "grain": "MARA", "record_key": "K=10", "input_hash": "0a"}]
    out = [json.loads(x) for x in rp.canonical_records(recs)]
    assert [(o["check_id"], o["record_key"]) for o in out] == [("A", "K=10"), ("A", "K=9"), ("B", "K=2")]
    assert out[2]["grain"] is None and out[2]["input_hash"] == "0102" and out[0]["input_hash"] == "0a"
    with pytest.raises(ValueError):
        list(rp.canonical_records(recs, presorted=True))                # a caller that promised order is held to it
    assert b"\xc3\xa9" in next(rp.canonical_records([{**recs[0], "record_key": "K=\u00e9"}]))   # UTF-8, not \u escapes


def test_worklist_state_table():
    h1, h2 = b"\x01" * 32, b"\x02" * 32
    for decision in ("reject", "waive"):
        assert rp.worklist_state(decision, h1, h1) == "accepted"
        assert rp.worklist_state(decision, h1, h2) == "open_input_changed"
        assert rp.worklist_state(decision, None, h2) == "accepted"        # not tied to values
        assert rp.worklist_state(decision, h1, None) == "accepted"
    for decision in ("accept", "fix_value"):
        assert rp.worklist_state(decision, h1, h2) == "fix_approved"
    for decision in (None, "withdraw", "reopen"):
        assert rp.worklist_state(decision, h1, h1) == "open"


def test_stored_row_and_check_result_give_the_same_line():
    """The original is read from findings (details JSON, Numeric); the replay from a CheckResult. One line each."""
    from checks.base import CheckResult
    r = CheckResult(check_id="MM-001", module="material_master", field="MARA.MTART", severity="high",
                    dimension="completeness", passed=False, affected_count=3, total_count=10, pass_rate=70.0,
                    message="m", details={"field_checked": "MARA.MTART", "rule_hash": "abc"})
    replay_row = rp.finding_row(r)
    stored_row = {"module": "material_master", "check_id": "MM-001", "field": "MARA.MTART", "severity": "high",
                  "dimension": "completeness", "affected_count": 3, "total_count": 10, "pass_rate": Decimal("70.0"),
                  "rule_hash": "abc", "error": None}
    assert list(rp.canonical_findings([replay_row])) == list(rp.canonical_findings([stored_row]))
    err = CheckResult(check_id="X", module="m", field="", severity="low", dimension="validity", passed=False,
                      affected_count=0, total_count=4, pass_rate=0.0, message="", details={}, error="boom")
    o = json.loads(next(rp.canonical_findings([rp.finding_row(err)])))
    assert o["passed"] is False and o["error"] == "boom"       # an error is never a pass


def test_worklist_line_carries_the_decision_at_the_pinned_position():
    rec = {"module": "m", "check_id": "A", "grain": "MARA", "record_key": "K=1", "input_hash": "01" * 32}
    dec = {"decision": "waive", "input_hash": bytes.fromhex("01" * 32), "ledger_seq": 7,
           "decided_at": datetime(2026, 12, 1, 8, 30, 0, 5, tzinfo=timezone.utc), "actor_label": "ana",
           "approver_label": None}
    o = rp.worklist_obj(rec, dec)
    assert o["state"] == "accepted" and o["decision"] == "waive" and o["decision_seq"] == 7
    assert o["decided_at"] == "2026-12-01T08:30:00.000005Z" and o["actor_label"] == "ana"
    assert rp.worklist_obj(rec, None)["state"] == "open" and rp.worklist_obj(rec, None)["decided_at"] is None
    changed = rp.worklist_obj({**rec, "input_hash": "02" * 32}, dec)
    assert changed["state"] == "open_input_changed"


def test_sink_hashes_what_it_writes(tmp_path):
    s = rp._Sink(tmp_path / "f.jsonl").write(rp.canonical_findings([_finding(), _finding(check_id="MM-002")]))
    digest = s.close()
    assert s.n == 2 and digest == hashlib.sha256((tmp_path / "f.jsonl").read_bytes()).hexdigest()
    assert rp.result_digest("a", "b", "c") == hashlib.sha256(b"a\nb\nc\n").hexdigest()


def test_spooled_records_sort_bytewise_and_dedupe(tmp_path):
    """Records spooled in any order come back in (check_id, record_key) byte order through DuckDB."""
    import duckdb
    sp = rp._Spool(tmp_path / "records")
    sp.add("m", "B", "T", ["K=2", "K=1"], ["aa", None])
    sp.add("m", "A", "T", ["K=\u00e9", "K=Z", "K=a"], [None, None, None])
    sp.flush()
    con = duckdb.connect()
    rows = con.execute("SELECT check_id, record_key, input_hash FROM read_parquet(?) ORDER BY check_id, record_key",
                       [str(tmp_path / "records" / "*.parquet")]).fetchall()
    assert [(r[0], r[1]) for r in rows] == [("A", "K=Z"), ("A", "K=a"), ("A", "K=\u00e9"), ("B", "K=1"), ("B", "K=2")]
    assert rows[-1][2] == "aa"
    py = sorted([(r[0], r[1]) for r in rows])
    assert py == [(r[0], r[1]) for r in rows]           # DuckDB and Python agree: the digest does not depend on who sorted


def test_merge_diff_reports_new_gone_changed():
    f = lambda m, c, n: {"module": m, "check_id": c, "affected_count": n}  # noqa: E731
    orig = iter([f("a", "1", 1), f("a", "2", 2), f("b", "1", 5)])
    new = iter([f("a", "1", 1), f("a", "2", 3), f("a", "3", 0), f("c", "9", 1)])
    got = [(ch, (o or n)["check_id"]) for ch, o, n in rp.merge_diff(orig, new, rp._FKEY)]
    assert got == [("changed", "2"), ("new", "3"), ("gone", "1"), ("new", "9")]


def test_guarantee_declares_every_reason(monkeypatch):
    monkeypatch.setattr(rp, "engine_version", lambda: "2.0")
    t0 = datetime(2026, 12, 1, tzinfo=timezone.utc)
    orig = {"engine_version": "2.0", "created_at": t0}
    row = {"rules": "as_run", "bundle_sha256": "x"}
    inputs = SimpleNamespace(shared_files={})
    quiet = {"events": [{"event": "sealed", "at": "2026-12-05T00:00:00+00:00"}]}
    assert rp._guarantee(None, "t", row, orig, inputs, quiet) == {"byte_exact": True, "reasons": []}
    g = rp._guarantee(None, "t", {**row, "rules": "current"}, orig, inputs, quiet)
    assert g == {"byte_exact": False, "reasons": ["current_rules"]}
    assert rp._guarantee(None, "t", {**row, "bundle_sha256": None}, orig, None, quiet)["reasons"] == ["inputs_reconstructed"]
    assert rp._guarantee(None, "t", row, {**orig, "engine_version": "1.9"}, inputs, quiet)["reasons"] == ["engine_version"]
    erased = {"events": [{"event": "tombstone", "at": "2026-12-02T00:00:00+00:00"}]}
    assert rp._guarantee(None, "t", row, orig, inputs, erased)["reasons"] == ["erasure_applied"]
    older = {"events": [{"event": "tombstone", "at": "2026-11-30T00:00:00+00:00"}]}   # before the original: it saw it
    assert rp._guarantee(None, "t", row, orig, inputs, older)["byte_exact"] is True


def test_rules_from_points_the_loader_at_the_run_files_and_back(tmp_path):
    from checks import runner
    before = runner.RULES_DIR
    inputs = SimpleNamespace(rule_files={"ecc/zz_replay_probe.yaml": b"module: zz_replay_probe\nrules: []\n"})
    with rp._rules_from(inputs, tmp_path):
        assert runner.RULES_DIR == tmp_path / "rules"
        assert runner._find_module_yaml("zz_replay_probe").read_bytes().startswith(b"module: zz_replay_probe")
    assert runner.RULES_DIR == before
    with pytest.raises(FileNotFoundError):
        runner._find_module_yaml("zz_replay_probe")
    evil = SimpleNamespace(rule_files={"../escape.yaml": b"x"})
    with pytest.raises(ValueError):
        with rp._rules_from(evil, tmp_path):
            pass
    assert runner.RULES_DIR == before
