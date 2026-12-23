"""Record contracts against real Postgres (docs/phase2/W5-scale-aletheia-spec.md section 14, lane C).

Real: contracts, delta runs, violations, breaches, the compliance history, exceptions, notifications, audit rows.
Faked (they need object storage): the sealed snapshot read, and the MARA, delta and change document tables as in-memory
Arrow under real DuckDB (tests/test_replay_support.py)."""
from __future__ import annotations

import json
import os
import uuid

import pyarrow as pa
import pytest
from sqlalchemy import text

from tests import test_replay_support as sup

pytestmark = pytest.mark.skipif(not os.getenv("MERIDIAN_TEST_DB_URL"), reason="requires MERIDIAN_TEST_DB_URL")

COLS = ("MARA.MATNR", "MARA.MATKL", "MARA.MTART", "MARA.LVORM")


@pytest.fixture
def eng():
    return sup.owner_engine()


@pytest.fixture
def tid(eng):
    return sup.tenant(eng)


def mara(rows):
    return pa.table({c: [r[i] for r in rows] for i, c in enumerate(COLS)})


def delta(*items):
    return pa.table({"MATNR": [k for k, _ in items], "record_key": [f"MATNR={k}" for k, _ in items],
                     "op": [o for _, o in items], "hash_before": ["a"] * len(items), "hash_after": ["b"] * len(items)})


def contract(eng, tid, term, *, enforce=False, status="active", name="Materials") -> str:
    cid = str(uuid.uuid4())
    with eng.begin() as c:
        sup.as_tenant(c, tid)
        c.execute(text("INSERT INTO contracts (id, tenant_id, name, producer, consumer, status, enforce, record_contract) "
                       "VALUES (:i, :t, :n, 'SAP', 'MDM', :s, :e, CAST(:r AS jsonb))"),
                  {"i": cid, "t": tid, "n": name, "s": status, "e": enforce, "r": json.dumps(term)})
    return cid


TERM = {"module": "material_master",
        "clauses": [{"id": "c2", "field": "MARA.MATKL", "mandatory": True}],
        "tolerance": {"max_violations": 0}, "on_breach": ["notify", "exception"]}


def delta_version(eng, tid, monkeypatch, rows, items, *, base=None, offset=0, changes=((100, 1, 1, 0),), cdhdr=None,
                  extra=None):
    """A delta version of system S1 over ``rows`` whose delta set is ``items``; the manifest says its baseline is ``base``.
    ``changes``: (rows_total, inserted, updated, deleted) of MARA's change log row, or () for a table never compared."""
    base = base or sup.version(eng, tid, {"system_id": None})
    vid = sup.version(eng, tid, {"sap_utc_offset_seconds": offset})
    tables = {("table", "MARA"): mara(rows)}
    if items is not None:
        tables[("delta", "MARA")] = delta(*items)
    if cdhdr:
        tables[("changedocs", "CDHDR")] = sup.cdhdr_table(*cdhdr)
    with eng.begin() as c:
        sup.as_tenant(c, tid)
        for total, ins, upd, dele in changes:
            c.execute(text("INSERT INTO extraction_changes (tenant_id, version_id, table_name, mode, rows_total, inserted, "
                           "updated, deleted) VALUES (:t, :v, 'MARA', 'full', :n, :i, :u, :d)"),
                      {"t": tid, "v": vid, "n": total, "i": ins, "u": upd, "d": dele})
    man = sup.fake_snapshot(monkeypatch, {**tables, **(extra or {})}, mode="delta", baseline=base)
    return vid, base, man


def evaluate(eng, tid, vid):
    from api.services import record_contracts

    with sup.session(eng, tid) as s:
        out = record_contracts.evaluate(s, tid, vid)
        s.commit()
    return out


def violations(eng, tid, cid, status=None):
    with eng.begin() as c:
        sup.as_tenant(c, tid)
        rows = c.execute(text("SELECT clause_id, record_key, op, field, field_values, changed_by, changed_tcode, changed_at, "
                              "status, first_version::text AS first_version, last_version::text AS last_version, "
                              "resolved_version::text AS resolved_version, resolution FROM contract_record_violations "
                              "WHERE contract_id = :c AND (CAST(:s AS text) IS NULL OR status = :s) "
                              "ORDER BY clause_id, record_key"), {"c": cid, "s": status}).mappings().all()
    return [dict(r) for r in rows]


def one(eng, tid, sql, **p):
    with eng.begin() as c:
        sup.as_tenant(c, tid)
        return c.execute(text(sql), p).mappings().all()


def test_only_changed_records_are_judged(eng, tid, monkeypatch):
    cid = contract(eng, tid, TERM)
    rows = [("M1", "", "FERT", ""), ("M2", "", "FERT", ""), ("M3", "G1", "FERT", "")]  # M1 and M2 fail; only M1 changed
    vid, _, _ = delta_version(eng, tid, monkeypatch, rows, [("M1", "U"), ("M3", "I")])
    out = evaluate(eng, tid, vid)
    assert out["status"] == "done" and out["contracts"][0]["violations"] == 1
    assert [v["record_key"] for v in violations(eng, tid, cid)] == ["MATNR=M1"]
    (run,) = one(eng, tid, "SELECT * FROM contract_record_runs WHERE contract_id = :c", c=cid)
    assert (run["changed_records"], run["violations"], run["stored"], run["new_violations"], run["status"]) == (2, 1, 1, 1, "done")


def test_violation_names_who_changed_it(eng, tid, monkeypatch):
    cid = contract(eng, tid, TERM)
    docs = [("MATERIAL", "M1", "0000000001", "JSMITH", "20261201", "101500", "MM02", "U"),
            ("MATERIAL", "M1", "0000000002", "ALATER", "20261202", "090000", "MM02", "U")]
    vid, _, _ = delta_version(eng, tid, monkeypatch, [("M1", "", "FERT", "")], [("M1", "U")], offset=7200, cdhdr=docs)
    evaluate(eng, tid, vid)
    (v,) = violations(eng, tid, cid)
    assert (v["changed_by"], v["changed_tcode"]) == ("ALATER", "MM02")  # the latest change document
    from datetime import timezone
    assert v["changed_at"].astimezone(timezone.utc).isoformat().startswith("2026-12-02T07:00:00")  # SAP local time less the system offset


def test_violation_resolves_when_a_later_delta_fixes_it(eng, tid, monkeypatch):
    cid = contract(eng, tid, TERM)
    v2, _, _ = delta_version(eng, tid, monkeypatch, [("M1", "", "FERT", "")], [("M1", "U")])
    evaluate(eng, tid, v2)
    assert [v["status"] for v in violations(eng, tid, cid)] == ["open"]
    v3, _, _ = delta_version(eng, tid, monkeypatch, [("M1", "G1", "FERT", "")], [("M1", "U")], base=v2)
    evaluate(eng, tid, v3)
    (v,) = violations(eng, tid, cid)
    assert (v["status"], v["resolved_version"], v["resolution"], v["first_version"]) == ("resolved", v3, "fixed", v2)
    (run,) = one(eng, tid, "SELECT resolved, violations FROM contract_record_runs WHERE contract_id = :c AND version_id = :v", c=cid, v=v3)
    assert (run["resolved"], run["violations"]) == (1, 0)


def test_deleted_record_breaks_no_delete(eng, tid, monkeypatch):
    term = {**TERM, "clauses": [*TERM["clauses"], {"id": "c5", "table": "MARA", "no_delete": True}]}
    cid = contract(eng, tid, term)
    v2, _, _ = delta_version(eng, tid, monkeypatch, [("M1", "", "FERT", ""), ("M2", "G", "FERT", "")], [("M1", "U")])
    evaluate(eng, tid, v2)
    v3, _, _ = delta_version(eng, tid, monkeypatch, [("M2", "G", "FERT", "")], [("M1", "D")], base=v2)
    evaluate(eng, tid, v3)
    got = {(v["clause_id"], v["record_key"]): v for v in violations(eng, tid, cid)}
    assert got[("c5", "MATNR=M1")]["status"] == "open" and got[("c5", "MATNR=M1")]["op"] == "D"
    assert (got[("c2", "MATNR=M1")]["status"], got[("c2", "MATNR=M1")]["resolution"]) == ("resolved", "deleted")


def test_tolerance_decides_the_breach_and_enforcement_blocks_the_baseline(eng, tid, monkeypatch):
    import asyncio

    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

    from api.services import contract_enforcement as ce

    cid = contract(eng, tid, {**TERM, "tolerance": {"max_violations": 1}}, enforce=True)
    rows = [("M1", "", "FERT", ""), ("M2", "", "FERT", "")]
    v2, _, _ = delta_version(eng, tid, monkeypatch, rows, [("M1", "U")])
    evaluate(eng, tid, v2)
    assert one(eng, tid, "SELECT 1 FROM contract_breaches WHERE contract_id = :c", c=cid) == []  # one is within tolerance
    v3, _, _ = delta_version(eng, tid, monkeypatch, rows, [("M1", "U"), ("M2", "U")], base=v2)
    evaluate(eng, tid, v3)
    (b,) = one(eng, tid, "SELECT metric, threshold, actual, enforced, module FROM contract_breaches WHERE contract_id = :c", c=cid)
    assert (b["metric"], b["threshold"], b["actual"], b["enforced"], b["module"]) == ("records:c2", 1, 2, True, "material_master")
    with eng.begin() as c:
        sup.as_tenant(c, tid)
        c.execute(text("UPDATE analysis_versions SET dqs_summary = CAST(:s AS jsonb) WHERE id = :v"),
                  {"s": json.dumps({"material_master": {"composite_score": 95}}), "v": v3})

    async def pinned():
        aeng = create_async_engine(eng.url.set(drivername="postgresql+asyncpg"))
        try:
            async with AsyncSession(aeng) as db:
                await db.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": tid})
                active = [c for c in await ce.active(db, tid) if c.get("enforce")]
                return ce.breaches_of(active, await ce.summary_of(db, tid, v3))
        finally:
            await aeng.dispose()

    got = asyncio.run(pinned())
    assert [(x["metric"], x["actual"], x["enforce"]) for x in got] == [("records:c2", 2.0, True)]  # pinning answers 409
    # the analysis of the same run rewrites its quality breaches and leaves the record breaches alone
    with sup.session(eng, tid) as s:
        ce.record_run(s, tid, v3)
        s.commit()
    assert len(one(eng, tid, "SELECT 1 FROM contract_breaches WHERE contract_id = :c AND metric LIKE 'records:%'", c=cid)) == 1


def test_schema_change_and_stream_limits(eng, tid, monkeypatch):
    from api.services import snapshot_store

    term = {**TERM, "stream": {"max_changed_pct": 5}, "schema": {"frozen": True}}
    cid = contract(eng, tid, term)
    rows = [("M1", "G", "FERT", "")]
    vid, base, _ = delta_version(eng, tid, monkeypatch, rows, [("M1", "U")], changes=((100, 10, 10, 0),))  # 20% changed
    now = {"MARA": {"schema_hash": "new"}}
    old = {"MARA": {"schema_hash": "old"}}
    monkeypatch.setattr(snapshot_store, "current_objects", lambda s, t, v, kind="table": now if v == vid else old)
    evaluate(eng, tid, vid)
    metrics = sorted(r["metric"] for r in one(eng, tid, "SELECT metric FROM contract_breaches WHERE contract_id = :c", c=cid))
    assert metrics == ["records:schema", "records:stream"]
    (run,) = one(eng, tid, "SELECT stream, schema_changes, breached FROM contract_record_runs WHERE contract_id = :c", c=cid)
    assert run["breached"] and run["stream"]["terms"][0]["term"] == "max_changed_pct"
    assert run["schema_changes"][0]["table"] == "MARA"


def test_table_without_delta_is_listed_never_passed(eng, tid, monkeypatch):
    cid = contract(eng, tid, TERM)
    vid, _, _ = delta_version(eng, tid, monkeypatch, [("M1", "", "FERT", "")], None, changes=())  # no delta set, never compared
    out = evaluate(eng, tid, vid)
    (r,) = out["contracts"]
    assert r["tables_not_compared"] == ["MARA"] and r["violations"] == 0
    from api.services import record_contracts

    with sup.session(eng, tid) as s:
        assert record_contracts.summary(s, tid, cid)["not_compared"] == ["MARA"]


def test_storage_cap_keeps_exact_counts(eng, tid, monkeypatch):
    from api.config import settings

    monkeypatch.setattr(settings, "contract_max_violations", 2)
    cid = contract(eng, tid, TERM)
    rows = [(f"M{i}", "", "FERT", "") for i in range(5)]
    vid, _, _ = delta_version(eng, tid, monkeypatch, rows, [(r[0], "U") for r in rows])
    evaluate(eng, tid, vid)
    (run,) = one(eng, tid, "SELECT violations, stored, by_clause FROM contract_record_runs WHERE contract_id = :c", c=cid)
    assert (run["violations"], run["stored"], len(violations(eng, tid, cid))) == (5, 2, 2)
    assert run["by_clause"]["c2"]["violations"] == 5
    (b,) = one(eng, tid, "SELECT actual FROM contract_breaches WHERE contract_id = :c", c=cid)
    assert b["actual"] == 5


def test_alert_holds_counts_only(eng, tid, monkeypatch):
    from api.services import contract_compliance, notifications, webhooks

    uid = sup.user(eng, tid, "owner")
    with eng.begin() as c:
        sup.as_tenant(c, tid)
        c.execute(text("INSERT INTO data_owners (tenant_id, kind, ref, owner_user_id) VALUES (:t, 'object', 'material_master', :u)"),
                  {"t": tid, "u": uid})
    cid = contract(eng, tid, TERM)
    docs = [("MATERIAL", "M1", "0000000001", "JSMITH", "20261201", "101500", "MM02", "U")]
    vid, _, _ = delta_version(eng, tid, monkeypatch, [("M1", "", "FERT", "")], [("M1", "U")], cdhdr=docs)
    sent, events = [], []
    real = notifications.create_notification_sync
    monkeypatch.setattr(notifications, "create_notification_sync", lambda **kw: (sent.append(kw), real(**kw))[1])
    monkeypatch.setattr(webhooks, "emit_safe", lambda s, t, ev, data: events.append((ev, data)) or [])
    with sup.session(eng, tid) as s:
        contract_compliance.evaluate_records(s, tid, vid)
        s.commit()
    assert [e[0] for e in events] == ["contract.record_breach"] and sent and sent[0]["type"] == "contract_breach"
    blob = json.dumps([sent, events], default=str)
    for secret in ("M1", "MATNR=", "JSMITH", "MM02"):
        assert secret not in blob
    assert events[0][1]["clauses"] == [{"id": "c2", "count": 1}]
    webhooks.check_payload(events[0][1])  # passes the webhook payload guard


def test_rerun_is_idempotent(eng, tid, monkeypatch):
    from api.services import contract_compliance, notifications

    uid = sup.user(eng, tid, "owner2")
    with eng.begin() as c:
        sup.as_tenant(c, tid)
        c.execute(text("INSERT INTO data_owners (tenant_id, kind, ref, owner_user_id) VALUES (:t, 'object', 'material_master', :u)"),
                  {"t": tid, "u": uid})
    cid = contract(eng, tid, TERM)
    vid, _, _ = delta_version(eng, tid, monkeypatch, [("M1", "", "FERT", ""), ("M2", "", "FERT", "")], [("M1", "U"), ("M2", "U")])
    for _ in range(2):
        with sup.session(eng, tid) as s:
            contract_compliance.evaluate_records(s, tid, vid)
            s.commit()
    assert len(violations(eng, tid, cid)) == 2
    for table, n in (("contract_record_runs", 1), ("contract_breaches", 1), ("contract_compliance_history", 1)):
        assert len(one(eng, tid, f"SELECT 1 FROM {table} WHERE contract_id = :c", c=cid)) == n, table
    assert len(one(eng, tid, "SELECT 1 FROM notifications WHERE user_id = :u AND type = 'contract_breach'", u=uid)) == 1
    assert len(one(eng, tid, "SELECT 1 FROM exceptions WHERE type = 'contract_violation' AND source_reference = :c", c=cid)) == 1
    (run,) = one(eng, tid, "SELECT new_violations, violations FROM contract_record_runs WHERE contract_id = :c", c=cid)
    assert (run["new_violations"], run["violations"]) == (2, 2)


def test_waive_needs_a_note_and_reopen_restores(eng, tid, monkeypatch):
    from api.services import record_contracts
    from api.services.purge import Actor

    cid = contract(eng, tid, TERM)
    vid, _, _ = delta_version(eng, tid, monkeypatch, [("M1", "", "FERT", "")], [("M1", "U")])
    evaluate(eng, tid, vid)
    with sup.session(eng, tid) as s:
        page = record_contracts.list_violations(s, tid, cid)
        (item,) = page["items"]
        assert page["total"] == 1 and item["clause_reading"] == "MARA.MATKL must not be empty."
        with pytest.raises(ValueError):
            record_contracts.resolve(s, tid, [item["id"]], "waive", " ", Actor(email="a@x"))
        assert record_contracts.resolve(s, tid, [item["id"]], "waive", "known legacy item", Actor(email="a@x")) == {"updated": 1}
        s.commit()
    assert violations(eng, tid, cid)[0]["status"] == "waived"
    with sup.session(eng, tid) as s:
        assert record_contracts.summary(s, tid, cid)["open"] == 0
        assert record_contracts.resolve(s, tid, [item["id"]], "reopen", "", Actor(email="a@x")) == {"updated": 1}
        s.commit()
    assert violations(eng, tid, cid)[0]["status"] == "open"


def test_erasure_deletes_the_records_and_clears_the_user(eng, tid, monkeypatch):
    from api.services import record_contracts

    cid = contract(eng, tid, TERM)
    docs = [("MATERIAL", "M1", "0000000001", "JSMITH", "20261201", "101500", "MM02", "U")]
    vid, _, _ = delta_version(eng, tid, monkeypatch, [("M1", "", "FERT", ""), ("M2", "", "FERT", "")], [("M1", "U"), ("M2", "U")], cdhdr=docs)
    evaluate(eng, tid, vid)
    with sup.session(eng, tid) as s:
        record_contracts.erase_subject(s, tid, ["MATNR=M2"], ["JSMITH"])
        s.commit()
    (v,) = violations(eng, tid, cid)
    assert v["record_key"] == "MATNR=M1" and v["changed_by"] is None
