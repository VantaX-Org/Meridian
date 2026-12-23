"""Migrations 196 to 199 against real Postgres (Phase 2 wave 1 spine): the new tables are tenant-isolated, the
snapshot tables are write-once, the decision ledger is chained and append-only, and the projection follows it.

Test tenants are left behind on purpose: deleting a tenant would cascade into the append-only ledger, which refuses."""
from __future__ import annotations

import os
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

pytestmark = pytest.mark.skipif(not os.getenv("MERIDIAN_TEST_DB_URL"), reason="requires MERIDIAN_TEST_DB_URL")

NEW_TABLES = ("snapshot_manifests", "snapshot_objects", "snapshot_events", "decision_ledger", "ledger_chain_head",
              "decision_current", "decision_reviews", "carry_forward_runs", "source_guard_runs",
              "run_input_bundles", "replay_runs")
GENESIS = "0" * 64


@pytest.fixture(scope="module")
def eng():
    import subprocess

    from tests import workflow_seed as seed

    url = os.environ["MERIDIAN_TEST_DB_URL"]
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    r = subprocess.run(["alembic", "upgrade", "head"], cwd=root, capture_output=True, text=True,
                       env={**os.environ, "DATABASE_URL_MIGRATE": url, "PYTHONPATH": root})
    assert r.returncode == 0, r.stderr
    e = seed.engine()
    yield e
    e.dispose()


def _tenant(eng) -> str:
    t = str(uuid.uuid4())
    with eng.begin() as c:
        c.execute(text("INSERT INTO tenants (id, name) VALUES (:t, :t)"), {"t": t})
    return t


@pytest.fixture
def tid(eng):
    return _tenant(eng)


def _as(c, tid: str) -> None:
    c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tid})


def _manifest(eng, tid: str) -> str:
    with eng.begin() as c:
        _as(c, tid)
        return str(c.execute(text(
            "INSERT INTO snapshot_manifests (tenant_id, version_id, extraction_mode, prefix, table_count, row_count, "
            "bytes, manifest_sha256, sealed_by) VALUES (:t, gen_random_uuid(), 'full', 'staging/x/', 1, 2, 3, 'ab', "
            "'extraction') RETURNING id"), {"t": tid}).scalar())


def _ledger(eng, tid: str, key: str = "K1", decision: str = "reject", origin: str = "steward", **extra) -> None:
    cols = {"scope": "sys1", "module": "customer", "check_id": "C1", "grain": "KNA1", "record_key": key,
            "decision": decision, "origin": origin, "actor_label": "tester", "source_table": "backfill",
            "note": "a note", "judged_values": '{"KNA1.NAME1": "x"}'}
    cols.update(extra)
    names = ", ".join(cols)
    marks = ", ".join(f"CAST(:{k} AS jsonb)" if k == "judged_values" else f":{k}" for k in cols)
    with eng.begin() as c:
        _as(c, tid)
        c.execute(text(f"INSERT INTO decision_ledger (tenant_id, decided_at, {names}) "
                       f"VALUES (:tid, now(), {marks})"), {"tid": tid, **cols})


def _refused(eng, tid: str, sql: str, params: dict | None = None, setting: str | None = None) -> str:
    with pytest.raises(DBAPIError) as e:
        with eng.begin() as c:
            _as(c, tid)
            if setting:
                c.execute(text(f"SET LOCAL {setting}"))
            c.execute(text(sql), params or {})
    return str(e.value)


def test_tables_have_forced_rls(eng, tid):
    other = _tenant(eng)
    m = _manifest(eng, tid)
    _ledger(eng, tid)
    with eng.begin() as c:
        _as(c, tid)
        c.execute(text("INSERT INTO replay_runs (tenant_id, version_id, kind, rules, ledger_seq, modules, status) "
                       "VALUES (:t, gen_random_uuid(), 'original', 'as_run', 0, '{customer}', 'done')"), {"t": tid})
        flags = c.execute(text("SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
                               "WHERE relname = ANY(:n) AND relnamespace = 'public'::regnamespace"),
                          {"n": list(NEW_TABLES)}).fetchall()
    assert {r[0] for r in flags} == set(NEW_TABLES)
    assert all(r[1] and r[2] for r in flags), [r for r in flags if not (r[1] and r[2])]
    with eng.connect() as c:
        c.execute(text("SET ROLE meridian_app"))
        try:
            _as_session = "SELECT set_config('app.tenant_id', :t, false)"
            c.execute(text(_as_session), {"t": other})
            for table in ("snapshot_manifests", "decision_ledger", "decision_current", "ledger_chain_head",
                          "replay_runs"):
                assert c.execute(text(f"SELECT count(*) FROM {table}")).scalar() == 0, table
            c.execute(text(_as_session), {"t": tid})
            assert c.execute(text("SELECT count(*) FROM snapshot_manifests WHERE id = :m"), {"m": m}).scalar() == 1
            assert c.execute(text("SELECT count(*) FROM decision_ledger")).scalar() == 1
        finally:
            c.execute(text("RESET ROLE"))
            c.rollback()


def test_snapshot_tables_refuse_update_and_delete(eng, tid):
    m = _manifest(eng, tid)
    with eng.begin() as c:
        _as(c, tid)
        c.execute(text("INSERT INTO snapshot_objects (tenant_id, manifest_id, kind, table_name, object_key, row_count, "
                       "bytes, sha256, schema_hash) VALUES (:t, :m, 'table', 'KNA1', 'k', 1, 1, 'aa', 'bb')"),
                  {"t": tid, "m": m})
        c.execute(text("INSERT INTO snapshot_events (tenant_id, manifest_id, event) VALUES (:t, :m, 'verified')"),
                  {"t": tid, "m": m})
    for table in ("snapshot_manifests", "snapshot_objects", "snapshot_events"):
        col = "id" if table == "snapshot_manifests" else "manifest_id"
        assert "write-once" in _refused(eng, tid, f"UPDATE {table} SET tenant_id = tenant_id WHERE {col} = :m",
                                        {"m": m})
        assert "write-once" in _refused(eng, tid, f"DELETE FROM {table} WHERE {col} = :m", {"m": m})
        _refused(eng, tid, f"TRUNCATE {table}")  # refused by the guard, or earlier by a referencing foreign key
    with eng.begin() as c:
        _as(c, tid)
        c.execute(text("SET LOCAL app.snapshot_purge = 'on'"))
        for table in ("snapshot_events", "snapshot_objects"):
            c.execute(text(f"DELETE FROM {table} WHERE manifest_id = :m"), {"m": m})
        c.execute(text("DELETE FROM snapshot_manifests WHERE id = :m"), {"m": m})
        assert c.execute(text("SELECT count(*) FROM snapshot_manifests WHERE id = :m"), {"m": m}).scalar() == 0


def test_ledger_chain_and_guard(eng, tid):
    for i in range(3):
        _ledger(eng, tid, key=f"K{i}")
    with eng.begin() as c:
        _as(c, tid)
        rows = c.execute(text("SELECT ledger_seq, prev_hash, row_hash, payload_hash, key_hash, "
                              "ledger_row_hash(d) = row_hash FROM decision_ledger d WHERE tenant_id = :t "
                              "ORDER BY ledger_seq"), {"t": tid}).fetchall()
        head = c.execute(text("SELECT last_seq, last_hash FROM ledger_chain_head WHERE tenant_id = :t"),
                         {"t": tid}).one()
    assert [r[0] for r in rows] == [1, 2, 3]
    assert rows[0][1] == GENESIS and rows[1][1] == rows[0][2] and rows[2][1] == rows[1][2]
    assert all(r[5] for r in rows) and len({bytes(r[4]) for r in rows}) == 3
    assert tuple(head) == (3, rows[2][2])

    assert "append-only" in _refused(eng, tid, "UPDATE decision_ledger SET reason = 'x' WHERE tenant_id = :t",
                                     {"t": tid})
    assert "append-only" in _refused(eng, tid, "DELETE FROM decision_ledger WHERE tenant_id = :t", {"t": tid})
    _refused(eng, tid, "TRUNCATE decision_ledger")  # the guard, or earlier decision_reviews' foreign key
    # An erasure may null the key and the payload and nothing else.
    nulls = "record_key = NULL, note = NULL, value_before = NULL, value_after = NULL, judged_values = NULL"
    assert "append-only" in _refused(eng, tid, f"UPDATE decision_ledger SET {nulls}, reason = 'x' "
                                     "WHERE tenant_id = :t AND ledger_seq = 2", {"t": tid},
                                     setting="app.subject_erasure = 'on'")
    assert "append-only" in _refused(eng, tid, f"UPDATE decision_ledger SET {nulls} WHERE tenant_id = :t "
                                     "AND ledger_seq = 2", {"t": tid})
    with eng.begin() as c:
        _as(c, tid)
        c.execute(text("SET LOCAL app.subject_erasure = 'on'"))
        c.execute(text(f"UPDATE decision_ledger SET {nulls} WHERE tenant_id = :t AND ledger_seq = 2"), {"t": tid})
    with eng.begin() as c:
        _as(c, tid)
        r = c.execute(text("SELECT record_key, note, row_hash, ledger_row_hash(d) = row_hash FROM decision_ledger d "
                           "WHERE tenant_id = :t AND ledger_seq = 2"), {"t": tid}).one()
    assert r[0] is None and r[1] is None and r[3] is True and r[2] == rows[1][2]


def test_decision_current_follows_ledger(eng, tid):
    _ledger(eng, tid, key="A", decision="reject")
    _ledger(eng, tid, key="B", decision="waive")
    _ledger(eng, tid, key="A", decision="withdraw", origin="steward")

    def current(c):
        return {r[0]: r for r in c.execute(text(
            "SELECT record_key, decision, origin, ledger_seq, input_hash, snapshot_version_id FROM decision_current "
            "WHERE tenant_id = :t"), {"t": tid}).fetchall()}

    with eng.begin() as c:
        _as(c, tid)
        cur = current(c)
        sup = c.execute(text("SELECT supersedes IS NOT NULL FROM decision_ledger WHERE tenant_id = :t "
                             "AND ledger_seq = 3"), {"t": tid}).scalar()
    assert len(cur) == 2 and cur["A"][1] == "withdraw" and cur["A"][3] == 3 and cur["B"][1] == "waive"
    assert sup is True

    v = str(uuid.uuid4())
    _ledger(eng, tid, key="B", decision="waive", origin="anchor", input_hash=b"\x01" * 32, snapshot_version_id=v,
            reason="other")
    with eng.begin() as c:
        _as(c, tid)
        cur = current(c)
    b = cur["B"]
    assert (b[1], b[2], b[3]) == ("waive", "steward", 4)  # decision and origin stay; only the hash columns move
    assert bytes(b[4]) == b"\x01" * 32 and str(b[5]) == v
