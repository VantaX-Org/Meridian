"""Fix-after-create candidates become pending learned-rule proposals (MERIDIAN_TEST_DB_URL)."""
from __future__ import annotations

import json

from sqlalchemy import text

from api.services import fix_mining
from tests import w3b_support as w
from tests.w3b_support import PG, owner  # noqa: F401

pytestmark = PG


def _pattern(ses, t, s, run, field, pattern, vk, vo, vn, records, left=None, cw=100, by_role=None):
    ses.execute(text("""
        INSERT INTO fix_after_create_patterns (tenant_id, system_id, evidence_run_id, objectclas, table_name, field, pattern,
               value_old, value_new, value_key, records, created_in_window, left_unfixed, median_days, same_user_share,
               by_role, tcode_create, tcode_change, sample_keys)
        VALUES (:t, :s, :r, 'MATERIAL', 'MARA', :f, :p, :vo, :vn, :vk, :n, :cw, :lu, 2, 0.5, CAST(:br AS jsonb), 'MM01',
                'MM02', CAST(:sk AS text[]))"""),
        {"t": t, "s": s, "r": run, "f": field, "p": pattern, "vo": vo, "vn": vn, "vk": vk, "n": records, "cw": cw,
         "lu": left, "br": json.dumps(by_role or {"BUYERS": records}), "sk": ["1", "2"]})


def test_candidates_become_pending_proposals(owner):
    t, s = w.tenant_system(owner)
    ses = w.session_for(owner, t)
    try:
        run = w.evidence_run(ses, t, s)
        _pattern(ses, t, s, run, "MATKL", "blank_then_filled", "k1", "", "FERT", 18, left=2)
        _pattern(ses, t, s, run, "MATKL", "blank_then_filled", "", None, None, 2, left=2)  # rare values, one row
        _pattern(ses, t, s, run, "BISMT", "blank_then_filled", "a", "", "A", 10)
        _pattern(ses, t, s, run, "BISMT", "blank_then_filled", "b", "", "B", 10)
        _pattern(ses, t, s, run, "MEINS", "value_corrected", "c", "ST", "EA", 12, left=3)
        _pattern(ses, t, s, run, "MTART", "value_corrected", "d", "X", "Y", 3)  # under the minimum
        out = fix_mining.mine_source(ses, t, s, 5)
        ses.commit()
        assert (out["source"], out["patterns"], out["proposed"], out["refreshed"]) == ("source_fixes", 6, 3, 0)
        rows = {r["field"]: r for r in ses.execute(text(
            "SELECT field, kind, source, status, confidence, support_rows, body, evidence FROM learned_rule_proposals "
            "WHERE tenant_id = CAST(:t AS uuid)"), {"t": t}).mappings().all()}
        assert set(rows) == {"MARA.MATKL", "MARA.BISMT", "MARA.MEINS"}
        assert all(r["source"] == "source_fixes" and r["status"] == "pending" for r in rows.values())
        m = rows["MARA.MATKL"]
        assert m["kind"] == "null" and m["body"]["fix_value"] == "FERT" and m["support_rows"] == 20
        assert float(m["confidence"]) == round(20 / 22, 4)
        b = rows["MARA.BISMT"]
        assert b["kind"] == "null" and "fix_value" not in b["body"] and "filled afterwards" in b["body"]["message"]
        e = rows["MARA.MEINS"]
        assert e["kind"] == "invalid_value" and e["body"]["fix_value"] == "EA" and e["body"]["check_class"] == "regex_check"
        assert {"records", "created_in_window", "left_unfixed", "median_days", "days_window", "by_role", "same_user_share",
                "tcode_create", "tcode_change", "sample_keys", "evidence_run_id", "snapshot_version_id"} <= set(e["evidence"])
        assert e["evidence"]["left_unfixed"] == 3 and e["evidence"]["days_window"] == 14
        linked = ses.execute(text("SELECT count(*) FROM fix_after_create_patterns WHERE tenant_id = CAST(:t AS uuid) "
                                  "AND proposal_id IS NOT NULL"), {"t": t}).scalar()
        assert linked == 5  # every pattern row behind a candidate
        ses.execute(text("UPDATE learned_rule_proposals SET status = 'approved' WHERE tenant_id = CAST(:t AS uuid) AND field = 'MARA.MEINS'"), {"t": t})
        again = fix_mining.mine_source(ses, t, s, 5)
        assert (again["proposed"], again["refreshed"]) == (0, 2)  # the decided one is left alone
        assert ses.execute(text("SELECT status FROM learned_rule_proposals WHERE tenant_id = CAST(:t AS uuid) "
                                "AND field = 'MARA.MEINS'"), {"t": t}).scalar() == "approved"
        old = fix_mining.mine(ses, t)
        assert old["source"] == "fixes" and old["proposed"] == 0 and old["proposal_ids"] == []
    finally:
        ses.close()


def test_no_run_proposes_nothing(owner):
    t, s = w.tenant_system(owner)
    ses = w.session_for(owner, t)
    try:
        out = fix_mining.mine_source(ses, t, s)
        assert out["proposed"] == 0 and out["skipped_reason"]
    finally:
        ses.close()


def test_build_patterns_writes_to_postgres(owner, monkeypatch):
    t, s = w.tenant_system(owner)
    ses = w.session_for(owner, t)
    try:
        run = w.evidence_run(ses, t, s)
        w.settings(monkeypatch, rule_mining={"min_records": 1}, blast={"min_users": 1})
        hdr = [w.hdr("MATERIAL", "1", "C1", "ALICE", "20251101", "MM01", "I"), w.hdr("MATERIAL", "1", "F1", "BOB", "20251103", "MM02", "U")]
        pos = [w.pos("MATERIAL", "1", "C1", "MARA", "KEY", "I"), w.pos("MATERIAL", "1", "F1", "MARA", "MATKL", "U", "", "FERT")]
        ev = w.Evidence(monkeypatch, hdr, pos, [{"BNAME": "BOB", "USTYP": "A", "CLASS": "PLANNERS"}])
        for _ in range(2):  # rebuilding replaces the run's rows
            out = fix_mining.build_patterns(ev.con, ses, {"id": run, "system_id": s, "tenant_id": t, "values_mode": "masked"})
            assert out["rows"] == 1
        r = ses.execute(text("SELECT pattern, value_new, records, by_role, sample_keys, left_unfixed FROM fix_after_create_patterns "
                             "WHERE tenant_id = CAST(:t AS uuid)"), {"t": t}).mappings().one()
        assert (r["pattern"], r["value_new"], r["records"], r["by_role"], r["sample_keys"], r["left_unfixed"]) == \
            ("blank_then_filled", "FERT", 1, {"PLANNERS": 1}, ["1"], None)
    finally:
        ses.close()
