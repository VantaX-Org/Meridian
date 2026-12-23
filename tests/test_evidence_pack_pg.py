"""A handover evidence pack against Postgres (docs/phase2/W4-programme-spec.md section 8): counts, the ledger head,
decisions applied, rule versions, the audit anchor and write-once."""
from __future__ import annotations

import json

import pytest
from sqlalchemy.exc import DBAPIError

from api.services import audit_chain, evidence, ledger
from tests.test_evidence_support import (PG, approve_fixes, build_and_seal, owner, q, s, seed_export, session,  # noqa: F401
                                         store, waive)

pytestmark = PG


def test_handover_pack_carries_counts_decisions_rules_and_the_ledger_head(s, owner):
    ex = seed_export(owner, s)
    approve_fixes(owner, s)
    waive(owner, s)
    q(owner, s["tid"], "UPDATE findings SET rule_revision = 2, rule_hash = 'h1' WHERE version_id = :v "
                       "AND check_id = (SELECT min(check_id) FROM findings WHERE version_id = :v)", v=s["run"])
    pack = build_and_seal(owner, s, ex["export_id"])
    m = pack["manifest"]
    got = {(o["table"], o["org_unit"]): o["records"] for o in m["objects"]}
    assert got == {("KNA1", "(client)"): 3, ("KNB1", "1000"): 3, ("KNB1", "2000"): 1}
    assert pack["records"] == 7 and pack["objects"] == 3 and m["held_back"][0]["records"] == 1
    with session(owner, s["tid"]) as ses:
        head = ledger.head(ses, s["tid"])
    assert m["decisions"]["applied"] == 3 and m["decisions"]["by_decision"]["waive"] == 1
    assert m["decisions"]["ledger_through_seq"] >= 3 and len(m["decisions"]["ledger_through_hash"]) == 64
    assert m["decisions"]["ledger_through_seq"] <= head["last_seq"]
    assert m["rules"]["count"] >= 1 and m["rules"]["unversioned"] < m["rules"]["count"] + 1
    assert m["source"]["version_id"] == s["run"] and m["files"]["snapshot_sha256"]
    assert {a["name"] for a in pack["attachments"]} == {"decisions.jsonl", "rules.jsonl"}
    assert "Acme" not in json.dumps(m)  # counts, sums and hashes only


def test_the_manifest_is_stable_across_builds_apart_from_pack_id_and_built_at(s, owner):
    ex = seed_export(owner, s)
    with session(owner, s["tid"]) as ses:
        a, _ = evidence.build_handover(ses, s["tid"], ex["export_id"])
        b, _ = evidence.build_handover(ses, s["tid"], ex["export_id"])
    drop = lambda m: {k: v for k, v in m.items() if k not in ("pack_id", "built_at")}  # noqa: E731
    assert evidence.canonical(drop(a)) == evidence.canonical(drop(b))
    assert a["pack_id"] != b["pack_id"]


def test_the_audit_row_carries_the_hash_and_the_chain_still_verifies(s, owner):
    ex = seed_export(owner, s)
    approve_fixes(owner, s)
    pack = build_and_seal(owner, s, ex["export_id"])
    row = q(owner, s["tid"], "SELECT after_json, chain_seq FROM audit_log WHERE tenant_id = :t "
                             "AND action = 'evidence.sealed' AND entity_id = :p", t=s["tid"], p=pack["id"])
    assert len(row) == 1
    after, seq = row[0]
    assert after["manifest_sha256"] == pack["manifest_sha256"] and after["signature"] == pack["signature"]
    assert after["ledger_through_seq"] == pack["ledger_through_seq"]
    with session(owner, s["tid"]) as ses:
        assert audit_chain.verify(ses, s["tid"])["ok"]
        assert evidence.verify_pack(ses, s["tid"], pack["id"])["ok"]
    assert q(owner, s["tid"], "SELECT audit_seq FROM evidence_packs WHERE id = :p", p=pack["id"])[0][0] == seq


def test_a_pack_is_write_once_and_one_handover_per_export(s, owner):
    ex = seed_export(owner, s)
    pack = build_and_seal(owner, s, ex["export_id"])
    with pytest.raises(DBAPIError):
        q(owner, s["tid"], "UPDATE evidence_packs SET totals_agree = true WHERE id = :p", p=pack["id"])
    with pytest.raises(DBAPIError):
        build_and_seal(owner, s, ex["export_id"])


def test_no_stored_copy_means_no_pack(s, owner):
    ex = seed_export(owner, s, snapshot_copy=False)
    with session(owner, s["tid"]) as ses, pytest.raises(LookupError):
        evidence.build_handover(ses, s["tid"], ex["export_id"])


def test_a_failed_seal_takes_back_the_attachments_it_stored(s, owner, store, monkeypatch):
    ex = seed_export(owner, s)
    with session(owner, s["tid"]) as ses:
        manifest, atts = evidence.build_handover(ses, s["tid"], ex["export_id"])
    before = dict(store)
    real = evidence._put
    calls = []

    def put(key, data):
        calls.append(key)
        if len(calls) == 2:                      # the second attachment fails after the first is stored
            raise OSError("object store went away")
        real(key, data)

    monkeypatch.setattr(evidence, "_put", put)
    with session(owner, s["tid"]) as ses:
        with pytest.raises(OSError):
            evidence.seal(ses, s["tid"], manifest, atts, None)
        ses.rollback()
    assert len(calls) == 2 and dict(store) == before          # nothing is left that no row names
    assert q(owner, s["tid"], "SELECT count(*) FROM evidence_packs WHERE tenant_id = :t", t=s["tid"])[0][0] == 0
