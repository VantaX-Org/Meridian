"""record_hashes per system and scope (migration 234) against real Postgres: two systems running one object keep their
own hashes, a scoped delta never deletes the hashes outside its scope, the table keeps forced RLS, and the backfill
takes each row's system and scope from the version that wrote it."""
from __future__ import annotations

import json
import os
import subprocess
import uuid
from pathlib import Path

import pandas as pd
import pytest
from sqlalchemy import create_engine, text

from api.services import delta_extraction as dx

pytestmark = pytest.mark.skipif(not os.getenv("MERIDIAN_TEST_DB_URL"), reason="requires MERIDIAN_TEST_DB_URL")

ROOT = Path(__file__).resolve().parents[1]
KEYS = ["KNA1.KUNNR"]


def _alembic(url: str, *args: str) -> None:
    r = subprocess.run(["alembic", *args], cwd=ROOT, capture_output=True, text=True,
                       env={**os.environ, "DATABASE_URL_MIGRATE": url, "PYTHONPATH": str(ROOT)})
    assert r.returncode == 0, r.stderr


@pytest.fixture(scope="module")
def eng():
    url = os.environ["MERIDIAN_TEST_DB_URL"]
    _alembic(url, "upgrade", "head")
    e = create_engine(url)
    yield e
    e.dispose()


def _tenant(eng) -> str:
    t = str(uuid.uuid4())
    with eng.begin() as c:
        c.execute(text("INSERT INTO tenants (id, name) VALUES (:t, :t)"), {"t": t})
    return t


def _as(c, tid: str) -> None:
    c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tid})


def _frame(rows: dict[str, str]) -> pd.DataFrame:
    return pd.DataFrame({"KNA1.KUNNR": list(rows), "KNA1.NAME1": list(rows.values())})


def test_two_systems_keep_separate_hashes(eng):
    t = _tenant(eng)
    with eng.begin() as c:
        _as(c, t)
        dx.store_hashes(c, t, str(uuid.uuid4()), "customer", "KNA1", dx.row_hashes(_frame({"1": "a", "2": "b"}), KEYS),
                        "sys-a", "")
        dx.store_hashes(c, t, str(uuid.uuid4()), "customer", "KNA1", dx.row_hashes(_frame({"3": "c"}), KEYS),
                        "sys-b", "")
        assert sorted(dx.previous_hashes(c, t, "customer", "KNA1", "sys-a", "")) == ["KUNNR=1", "KUNNR=2"]
        assert sorted(dx.previous_hashes(c, t, "customer", "KNA1", "sys-b", "")) == ["KUNNR=3"]
        # system A's next delta compares with its own hashes only: nothing changed
        change, _ = dx.track_table(c, t, str(uuid.uuid4()), "customer", "KNA1", _frame({"1": "a", "2": "b"}), KEYS, {},
                                   True, "sys-a", "")
        assert (change.inserted, change.updated, change.deleted, change.unchanged) == (0, 0, 0, 2)
        assert sorted(dx.previous_hashes(c, t, "customer", "KNA1", "sys-b", "")) == ["KUNNR=3"]


def test_scoped_delta_keeps_out_of_scope_hashes(eng):
    t = _tenant(eng)
    every = _frame({"1": "a", "2": "b", "3": "c"})
    scoped = dx.scope_key({"company_codes": ["1000"]})
    assert scoped and dx.scope_key(None) == dx.scope_key({}) == ""
    with eng.begin() as c:
        _as(c, t)
        dx.store_hashes(c, t, str(uuid.uuid4()), "customer", "KNA1", dx.row_hashes(every, KEYS), "sys-a", "")
        change, _ = dx.track_table(c, t, str(uuid.uuid4()), "customer", "KNA1", _frame({"1": "a"}), KEYS, {}, True,
                                   "sys-a", scoped)
        assert change.inserted == 1  # the scope's first delta: no hashes of that scope yet
        assert len(dx.previous_hashes(c, t, "customer", "KNA1", "sys-a", "")) == 3
        # the next unscoped delta finds every key it left
        change, _ = dx.track_table(c, t, str(uuid.uuid4()), "customer", "KNA1", every, KEYS, {}, True, "sys-a", "")
        assert (change.inserted, change.deleted, change.unchanged) == (0, 0, 3)


def test_rls_is_forced_with_tenant_isolation(eng):
    with eng.connect() as c:
        assert c.execute(text("SELECT relrowsecurity AND relforcerowsecurity FROM pg_class "
                              "WHERE oid = 'record_hashes'::regclass")).scalar()
        policies = {r[0] for r in c.execute(text("SELECT policyname FROM pg_policies WHERE tablename = 'record_hashes'"))}
    assert policies == {"tenant_isolation"}
    a, b = _tenant(eng), _tenant(eng)
    with eng.begin() as c:
        _as(c, a)
        dx.store_hashes(c, a, str(uuid.uuid4()), "customer", "KNA1", dx.row_hashes(_frame({"1": "a"}), KEYS), "s", "")
    with eng.connect() as c:
        c.execute(text("SET ROLE meridian_app"))
        try:
            for who, expect in ((b, 0), (a, 1)):
                c.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": who})
                assert c.execute(text("SELECT count(*) FROM record_hashes")).scalar() == expect
        finally:
            c.execute(text("RESET ROLE"))
            c.rollback()


def test_zz_backfill_from_the_writing_version_and_round_trip(eng):
    url = os.environ["MERIDIAN_TEST_DB_URL"]
    _alembic(url, "downgrade", "233")
    t = _tenant(eng)
    va, vb, gone = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
    sa_, sb = str(uuid.uuid4()), str(uuid.uuid4())
    scope = {"company_codes": ["1000"]}
    with eng.begin() as c:
        _as(c, t)
        for v, sid, sc in ((va, sa_, {}), (vb, sb, scope)):
            c.execute(text("INSERT INTO analysis_versions (id, tenant_id, metadata) VALUES (:v, :t, CAST(:m AS jsonb))"),
                      {"v": v, "t": t, "m": json.dumps({"system_id": sid, "scope": sc, "dataset_path": "x"})})
        for v, k in ((va, "KNA1:KUNNR=1"), (vb, "KNA1:KUNNR=2"), (gone, "KNA1:KUNNR=3")):
            c.execute(text("INSERT INTO record_hashes (tenant_id, module, record_key, row_hash, version_id) "
                           "VALUES (:t, 'customer', :k, 'h', :v)"), {"t": t, "k": k, "v": v})
    _alembic(url, "upgrade", "head")
    with eng.begin() as c:
        _as(c, t)
        got = {r[0]: (r[1], r[2]) for r in c.execute(text(
            "SELECT record_key, system_id, scope_key FROM record_hashes WHERE tenant_id = :t"), {"t": t})}
    assert got == {"KNA1:KUNNR=1": (sa_, ""), "KNA1:KUNNR=2": (sb, dx.scope_key(scope)), "KNA1:KUNNR=3": ("", "")}
    # the backfilled hashes are what the next delta of that system and scope reads
    with eng.begin() as c:
        _as(c, t)
        assert dx.previous_hashes(c, t, "customer", "KNA1", sb, dx.scope_key(scope)) == {"KUNNR=2": "h"}
        # one old key under two systems: the downgrade must keep exactly one of them
        c.execute(text("INSERT INTO record_hashes (tenant_id, system_id, scope_key, module, record_key, row_hash, "
                       "version_id) VALUES (:t, :s, '', 'customer', 'KNA1:KUNNR=1', 'h2', :v)"),
                  {"t": t, "s": sb, "v": vb})
    with eng.connect() as c:
        pk = c.execute(text("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'record_hashes_pkey'")).scalar()
    assert pk == "PRIMARY KEY (tenant_id, module, record_key, system_id, scope_key)"  # lookups by record keep the prefix
    _alembic(url, "downgrade", "233")
    with eng.begin() as c:
        _as(c, t)
        left = sorted(r[0] for r in c.execute(text("SELECT record_key FROM record_hashes WHERE tenant_id = :t"), {"t": t}))
        assert left == ["KNA1:KUNNR=1", "KNA1:KUNNR=2", "KNA1:KUNNR=3"]
        assert not c.execute(text("SELECT 1 FROM information_schema.columns WHERE table_name = 'record_hashes' "
                                  "AND column_name IN ('system_id', 'scope_key')")).first()
    _alembic(url, "upgrade", "head")
