"""verify_pack: each check fails for what it guards (docs/phase2/W4-programme-spec.md section 8.6)."""
from __future__ import annotations

from api.services import evidence
from tests.test_evidence_support import (PG, approve_fixes, build_and_seal, owner, q, s, seed_export, session,  # noqa: F401
                                         sql_as_owner, store)

pytestmark = PG


def checks(owner, s, pack_id, **kw):
    with session(owner, s["tid"]) as ses:
        out = evidence.verify_pack(ses, s["tid"], pack_id, **kw)
        ses.commit()
    return out["ok"], {c["name"]: c for c in out["checks"]}


def test_a_fresh_pack_verifies_and_the_outcome_is_recorded(s, owner):
    ex = seed_export(owner, s)
    approve_fixes(owner, s)
    pack = build_and_seal(owner, s, ex["export_id"])
    ok, c = checks(owner, s, pack["id"])
    assert ok and set(c) == {"manifest_hash", "signature", "audit_anchor", "ledger_head", "attachments", "files"}
    assert q(owner, s["tid"], "SELECT ok FROM evidence_verifications WHERE pack_id = :p", p=pack["id"]) == [(True,)]


def test_a_manifest_changed_in_the_database_fails_the_manifest_hash(s, owner):
    ex = seed_export(owner, s)
    pack = build_and_seal(owner, s, ex["export_id"])
    sql_as_owner(owner, s["tid"], "UPDATE evidence_packs SET manifest = jsonb_set(manifest, '{objects,0,records}', "
                                  "'999') WHERE id = :p", p=pack["id"])
    ok, c = checks(owner, s, pack["id"])
    assert not ok and not c["manifest_hash"]["ok"]


def test_a_changed_ledger_row_fails_the_ledger_head(s, owner):
    ex = seed_export(owner, s)
    approve_fixes(owner, s)
    pack = build_and_seal(owner, s, ex["export_id"])
    sql_as_owner(owner, s["tid"], "UPDATE decision_ledger SET note = 'rewritten' WHERE tenant_id = :t "
                                  "AND ledger_seq = 1", t=s["tid"])
    ok, c = checks(owner, s, pack["id"])
    assert not ok and not c["ledger_head"]["ok"]


def test_a_changed_attachment_fails(s, owner, store):
    ex = seed_export(owner, s)
    pack = build_and_seal(owner, s, ex["export_id"])
    key = next(k for k in store if k.endswith("rules.jsonl"))
    store[key] = b"tampered\n"
    ok, c = checks(owner, s, pack["id"])
    assert not ok and not c["attachments"]["ok"]


def test_a_pruned_copy_reports_pruned_and_stays_ok(s, owner):
    ex = seed_export(owner, s)
    pack = build_and_seal(owner, s, ex["export_id"])
    q(owner, s["tid"], "UPDATE migration_export_files SET snapshot_prefix = NULL, snapshot_sha256 = NULL "
                       "WHERE id = :e", e=ex["export_id"])
    ok, c = checks(owner, s, pack["id"])
    assert ok and c["files"] == {"name": "files", "ok": True, "detail": "pruned"}


def test_prune_writes_the_pruned_export_ids_to_the_audit_log(s, owner):
    from api.services.migration import snapshot

    exports = [seed_export(owner, s) for _ in range(snapshot.KEEP + 1)]
    run = exports[0]["run_id"]
    for e in exports[1:]:  # one run, several exports: move them onto the first run
        q(owner, s["tid"], "UPDATE migration_export_files SET run_id = :r WHERE id = :e", r=run, e=e["export_id"])
    with session(owner, s["tid"]) as ses:
        assert snapshot.prune(ses, s["tid"], run) == 1
        ses.commit()
    rows = q(owner, s["tid"], "SELECT after_json FROM audit_log WHERE tenant_id = :t AND action = 'snapshot.prune'",
             t=s["tid"])
    assert len(rows) == 1 and len(rows[0][0]["export_ids"]) == 1
