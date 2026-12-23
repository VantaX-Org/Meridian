"""Replay against real Postgres (docs/phase2 section 9; lane C acceptance tests).

The rules engine, dataset reader, DuckDB, Postgres, the ledger and the decision tables are real. The object store
is a dict, the snapshot manifest read (lane A) is faked, and the rule file is a two-rule copy of material_master in a
temporary directory, so a test can edit it. "The analysis" is simulated by running the replay engine once and
writing its findings and failing records to findings and finding_records, which is what run_checks does with the
same results; the point is that the stored run read back from Postgres, and two runs of the engine, agree to the byte.
"""
from __future__ import annotations

import io
import os
from types import SimpleNamespace

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from sqlalchemy import text

from tests import test_replay_support as sup

pytestmark = pytest.mark.skipif(not os.getenv("MERIDIAN_TEST_DB_URL"), reason="requires MERIDIAN_TEST_DB_URL")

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
MATNRS = ["MAT-1", "mat-2", "mat-3", "MAT-4"]       # MM002 fails for the two lower case numbers
WRITTEN = ("findings", "finding_records", "record_issues", "work_records", "work_groups")


@pytest.fixture
def w(monkeypatch, tmp_path):
    from checks import runner
    from api.services import replay as rp
    eng = sup.owner_engine()
    st = sup.fake_object_store(monkeypatch)
    sent = sup.no_celery(monkeypatch)
    rules = tmp_path / "rules"
    (rules / "ecc").mkdir(parents=True)
    rule_file = rules / "ecc" / "material_master.yaml"
    rule_file.write_text(RULES)
    monkeypatch.setattr(runner, "RULES_DIR", rules)
    runner.generated_rule_ids.cache_clear()
    runner.is_overlay.cache_clear()
    tid = sup.tenant(eng)
    vid = sup.version(eng, tid, {"modules": ["material_master"], "dataset_path": f"staging/{tid}/",
                                 "rule_set": "rs-1"})
    # one extraction bundle: a MARA table of string columns named TABLE.FIELD
    buf = io.BytesIO()
    pq.write_table(pa.table({"MARA.MATNR": pa.array(MATNRS, pa.string())}), buf)
    st.objects[f"staging/{tid}/MARA.parquet"] = buf.getvalue()
    man = sup.fake_snapshot(monkeypatch, {})
    monkeypatch.setattr(rp, "engine_version", lambda: None)
    from workers.tasks import replay as task
    monkeypatch.setattr(task, "get_sync_engine", lambda: eng)
    return SimpleNamespace(eng=eng, st=st, sent=sent, rule_file=rule_file, tid=tid, vid=vid, man=man, tmp=tmp_path,
                           monkeypatch=monkeypatch)


def analyse(w):
    """The stored run: a bundle, findings, failing records, and the original's recorded digests."""
    from api.services import ledger, replay as rp, replay_inputs
    root = sup.ROOT
    inputs = replay_inputs.RunInputs(
        modules=["material_master"], rule_set="rs-1", rule_files={"ecc/material_master.yaml": w.rule_file.read_bytes()},
        shared_files={"value_lexicon.yaml": (root / "checks/rules/value_lexicon.yaml").read_bytes(),
                      "populations.yaml": (root / "sap/dictionaries/populations.yaml").read_bytes()},
        overrides={}, generated_rules=[], reference_values={}, config_frames={}, suppressed_rules=[],
        suppressed_records={}, cost_model={}, as_of=None, sap_utc_offset_seconds=None, engine_version=None)
    with sup.session(w.eng, w.tid) as s:
        replay_inputs.capture(s, w.tid, w.vid, inputs)
        s.commit()
        meta = s.execute(text("SELECT metadata FROM analysis_versions WHERE id = :v"), {"v": w.vid}).scalar()
        key = ledger.tenant_key(s, w.tid)
    with sup.session(w.eng, w.tid) as s:
        findings, records = rp._run_engine(s, w.tid, w.vid, meta, inputs, "as_run", ["material_master"],
                                           w.tmp / "analysis", key)
        for f in findings:
            details = {"field_checked": f["field"], "rule_hash": f["rule_hash"], **({"error": f["error"]} if f["error"] else {})}
            s.execute(text("""
                INSERT INTO findings (id, version_id, tenant_id, module, check_id, severity, dimension, affected_count,
                                      total_count, pass_rate, details)
                VALUES (gen_random_uuid(), :v, :t, :m, :c, :sv, :d, :a, :n, :p, CAST(:j AS jsonb))"""),
                      {"v": w.vid, "t": w.tid, "m": f["module"], "c": f["check_id"], "sv": f["severity"],
                       "d": f["dimension"], "a": f["affected_count"], "n": f["total_count"], "p": f["pass_rate"],
                       "j": __import__("json").dumps(details)})
        for r in pq.read_table(records).to_pylist():
            s.execute(text("""
                INSERT INTO finding_records (tenant_id, version_id, check_id, module, grain, record_key, input_hash)
                VALUES (:t, :v, :c, :m, NULLIF(:g, ''), :k, decode(:h, 'hex')) ON CONFLICT DO NOTHING"""),
                      {"t": w.tid, "v": w.vid, "c": r["check_id"], "m": r["module"], "g": r["grain"] or "",
                       "k": r["record_key"], "h": r["input_hash"]})
        s.commit()
    with sup.session(w.eng, w.tid) as s:
        rp.record_original(s, w.tid, w.vid)
        s.commit()


def replay(w, **kw):
    from api.services import replay as rp
    with sup.session(w.eng, w.tid) as s:
        out = rp.request(s, w.tid, w.vid, **kw)
        s.commit()                                              # the job is sent after this commit
    assert w.sent[-1] == ("workers.tasks.replay.run_replay", [w.tid, out["id"]], out["job_id"])
    with sup.session(w.eng, w.tid) as s:
        rp.execute(s, w.tid, out["id"])
        s.commit()
        row = dict(s.execute(text("SELECT * FROM replay_runs WHERE id = :i"), {"i": out["id"]}).mappings().one())
    files = {p: w.st.objects[f"replays/{w.tid}/{out['id']}/{p}.jsonl"] for p in ("findings", "records", "worklist")} \
        if row["status"] == "done" else {}
    return row, files


def original(w):
    with sup.session(w.eng, w.tid) as s:
        return dict(s.execute(text("SELECT * FROM replay_runs WHERE version_id = :v AND kind = 'original'"),
                              {"v": w.vid}).mappings().one())


def test_replay_is_byte_identical_to_original(w):
    analyse(w)
    orig = original(w)
    row, files = replay(w)
    assert row["status"] == "done", row["error"]
    assert orig["counts"]["failing_records"] == 2 and orig["counts"]["findings"] >= 2
    for k in ("findings_sha256", "records_sha256", "worklist_sha256", "result_sha256"):
        assert row[k] == orig[k], k
    assert row["matches_original"] is True and row["guarantee"] == {"byte_exact": True, "reasons": []}
    assert row["original_id"] == orig["id"] and row["ledger_seq"] == orig["ledger_seq"]
    assert files["records"].count(b"\n") == 2 and b'"state":"open"' in files["worklist"]


def test_two_replays_are_byte_identical(w):
    analyse(w)
    (_, a), (_, b) = replay(w), replay(w)
    assert a and all(a[p] == b[p] for p in a)


def test_replay_after_rule_edit_as_run_still_matches(w):
    analyse(w)
    w.rule_file.write_text(RULES.replace("'^[A-Z0-9-]+$'", "'^[A-Za-z0-9-]+$'"))   # lower case is now fine
    as_run, _ = replay(w)
    assert as_run["matches_original"] is True and as_run["guarantee"]["byte_exact"] is True
    current, _ = replay(w, rules="current")
    assert current["matches_original"] is False
    assert current["guarantee"]["byte_exact"] is False and "current_rules" in current["guarantee"]["reasons"]
    assert current["diff"]["findings_changed"] >= 1 and current["diff"]["records_gone"] == 2


def test_later_decision_changes_only_the_worklist(w):
    from api.services import ledger
    analyse(w)
    base, _ = replay(w)
    sup.decision(w.eng, w.tid, key="MATNR=mat-2", scope="upload", check_id="MM002", decision="reject")
    with sup.session(w.eng, w.tid) as s:
        head = int(ledger.head(s, w.tid)["last_seq"])
    pinned, _ = replay(w)                                           # null position: the one recorded with the run
    later, _ = replay(w, ledger_seq=head)
    assert pinned["matches_original"] is True and pinned["worklist_sha256"] == base["worklist_sha256"]
    assert later["findings_sha256"] == base["findings_sha256"] and later["records_sha256"] == base["records_sha256"]
    assert later["worklist_sha256"] != base["worklist_sha256"] and later["ledger_seq"] == head


def test_replay_writes_nothing_to_findings_or_issues(w):
    analyse(w)

    def fingerprint():
        with sup.session(w.eng, w.tid) as s:
            return {t: s.execute(text(f"SELECT count(*), md5(coalesce(string_agg(x::text, '|' ORDER BY x::text), '')) "
                                      f"FROM {t} x WHERE tenant_id = :t"), {"t": w.tid}).one() for t in WRITTEN}

    before = fingerprint()
    row, _ = replay(w)
    assert row["status"] == "done" and fingerprint() == before


def test_erasure_since_original_is_declared(w):
    analyse(w)
    w.man["events"].append({"event": "tombstone", "table": "MARA", "at": "2999-01-01T00:00:00+00:00"})
    row, _ = replay(w)
    assert row["guarantee"]["byte_exact"] is False and "erasure_applied" in row["guarantee"]["reasons"]


def test_engine_version_change_is_declared(w):
    from api.services import replay as rp
    analyse(w)
    w.monkeypatch.setattr(rp, "engine_version", lambda: "9.9")
    row, _ = replay(w)
    assert row["guarantee"]["byte_exact"] is False and "engine_version" in row["guarantee"]["reasons"]


def test_purged_snapshot_is_410(w):
    from api.services import replay as rp
    analyse(w)
    w.man["purged"] = True
    with sup.session(w.eng, w.tid) as s, pytest.raises(rp.ReplayError) as e:
        rp.request(s, w.tid, w.vid)
    assert e.value.status == 410


def test_run_without_a_bundle_replays_only_with_current_rules(w):
    from api.services import replay as rp
    with sup.session(w.eng, w.tid) as s, pytest.raises(rp.ReplayError) as e:
        rp.request(s, w.tid, w.vid)                                 # no original, no bundle: "as run" is not on offer
    assert e.value.status == 409


def test_replay_takes_a_checks_slot(w):
    from celery.exceptions import Retry
    from workers import dataset
    from workers.tasks import replay as task
    from workers.tasks.run_checks import _CHECKS_SLOTS, _SLOT_KEY
    analyse(w)
    from api.services import replay as rp
    with sup.session(w.eng, w.tid) as s:
        rid = rp.request(s, w.tid, w.vid)["id"]
        s.commit()
    w.monkeypatch.setattr(dataset, "load_dataset", lambda *a, **k: pytest.fail("the dataset was loaded without a slot"))
    holder = w.eng.connect()
    try:
        for i in range(_CHECKS_SLOTS):
            assert holder.execute(text("SELECT pg_try_advisory_lock(hashtext(:k))"), {"k": f"{_SLOT_KEY}{i}"}).scalar()
        with pytest.raises(Retry):
            task.run_replay.run(w.tid, rid)
    finally:
        holder.execute(text("SELECT pg_advisory_unlock_all()"))
        holder.close()
    with sup.session(w.eng, w.tid) as s:
        assert s.execute(text("SELECT status FROM replay_runs WHERE id = :i"), {"i": rid}).scalar() == "queued"
