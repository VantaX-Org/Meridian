"""Move findings become record issues against a real Postgres (RLS enforced, non-superuser role).

Runs with MERIDIAN_TEST_DB_URL; skipped otherwise. Two dry runs of the same material move on one analysis run:
  1st  view_without_material fails for M1, M2   -> findings row, 2 finding records, 2 open issues
  2nd  only M2 fails                            -> M1 verified_fixed, M2 still open, one finding row kept
Then the readiness forecast's open-issue read (the path rule issues take) sees the blocking move issue.
"""

from __future__ import annotations

import json
import os
import uuid
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.skipif(not os.environ.get("MERIDIAN_TEST_DB_URL"), reason="MERIDIAN_TEST_DB_URL not set")


@pytest.fixture(scope="module")
def app_engine():
    import subprocess
    from urllib.parse import urlparse, urlunparse

    from sqlalchemy import create_engine, text

    url = os.environ["MERIDIAN_TEST_DB_URL"]
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    r = subprocess.run(["alembic", "upgrade", "head"], cwd=root, capture_output=True, text=True,
                       env={**os.environ, "DATABASE_URL_MIGRATE": url, "PYTHONPATH": root})
    assert r.returncode == 0, r.stderr
    owner = create_engine(url)
    with owner.begin() as c:
        if c.execute(text("SELECT 1 FROM pg_roles WHERE rolname = 'meridian_move_app'")).scalar():
            c.execute(text("DROP OWNED BY meridian_move_app CASCADE"))
        c.execute(text("DROP ROLE IF EXISTS meridian_move_app"))
        c.execute(text("CREATE ROLE meridian_move_app LOGIN PASSWORD 'pw' NOSUPERUSER NOBYPASSRLS"))
        c.execute(text("GRANT USAGE, CREATE ON SCHEMA public TO meridian_move_app"))
        c.execute(text("GRANT ALL ON ALL TABLES IN SCHEMA public TO meridian_move_app"))
    u = urlparse(url)
    app = create_engine(urlunparse((u.scheme, f"meridian_move_app:pw@{u.hostname}:{u.port or 5432}",
                                    u.path, "", u.query, "")))
    yield owner, app
    app.dispose()
    with owner.begin() as c:
        c.execute(text("DROP OWNED BY meridian_move_app CASCADE"))
        c.execute(text("DROP ROLE meridian_move_app"))
    owner.dispose()


def _cons(keys):
    from api.services.migration import move_checks as mc

    e = mc.entry("material", "view_without_material")
    return {"evaluated": [{"id": "view_without_material", "table": "material_plant", "checked": 4, "failed": len(keys)}],
            "findings": [{"id": "view_without_material", "table": "material_plant", "level": "error",
                          "message": "a plant view of a material with no basic data", "failed": len(keys), "checked": 4,
                          "pass_rate": round(100.0 * (4 - len(keys)) / 4, 2), "keys": keys,
                          **{k: e[k] for k in mc.FIELDS}, "module": mc.module_of("material", "material_plant")}]
            if keys else []}


def test_move_findings_are_record_issues(app_engine):
    from sqlalchemy import text
    from sqlalchemy.orm import Session

    from api.services.migration import move_issues
    from api.services.readiness_forecast import _issue_keys

    owner, app = app_engine
    tid, other, sid, vid = (str(uuid.uuid4()) for _ in range(4))
    with owner.begin() as c:
        c.execute(text("INSERT INTO tenants (id, name) VALUES (:a, 'Move'), (:b, 'Other')"), {"a": tid, "b": other})

    def dry_run(keys):
        with Session(app) as s:
            s.execute(text("SET app.tenant_id = :t"), {"t": tid})
            out = move_issues.write(s, tid, vid, sid, "material", "sap_material", "run-1", _cons(keys))
            s.commit()
            return out

    with Session(app) as s:
        s.execute(text("SET app.tenant_id = :t"), {"t": tid})
        s.execute(text("INSERT INTO analysis_versions (id, tenant_id, status, metadata) "
                       "VALUES (:v, :t, 'complete', CAST(:m AS jsonb))"), {"v": vid, "t": tid,
                                                                           "m": json.dumps({"system_id": sid})})
        s.commit()

    first = dry_run(["M1", "M2"])
    assert (first["created"], first["failing_records"], first["resolved"]) == (2, 2, 0)
    cid = "move:material:view_without_material:material_plant"
    with app.begin() as c:
        c.execute(text("SET LOCAL app.tenant_id = :t"), {"t": tid})
        f = c.execute(text("SELECT * FROM findings WHERE version_id = :v"), {"v": vid}).mappings().one()
        assert (f["check_id"], f["finding_type"], f["severity"], f["module"]) == (cid, "move", "high", "material_master")
        assert (f["affected_count"], f["total_count"], float(f["pass_rate"])) == (2, 4, 50.0)
        assert f["rule_context"]["why_it_matters"] and f["remediation_text"]
        issues = {r.record_key: r.status for r in c.execute(text("SELECT record_key, status FROM record_issues"))}
        assert issues == {"M1": "open", "M2": "open"}

    second = dry_run(["M2"])
    assert (second["created"], second["resolved"]) == (0, 1)
    with app.begin() as c:
        c.execute(text("SET LOCAL app.tenant_id = :t"), {"t": tid})
        rows = {r.record_key: (r.status, r.resolution) for r in
                c.execute(text("SELECT record_key, status, resolution FROM record_issues"))}
        assert rows == {"M1": ("resolved", "verified_fixed"), "M2": ("open", None)}
        assert c.execute(text("SELECT count(*) FROM findings WHERE version_id = :v"), {"v": vid}).scalar() == 1
        assert c.execute(text("SELECT count(*) FROM finding_records WHERE version_id = :v"), {"v": vid}).scalar() == 1

    with Session(app) as s:  # the readiness forecast reads it as it reads a rule's open issue
        s.execute(text("SET app.tenant_id = :t"), {"t": tid})
        keys = _issue_keys(s, tid, SimpleNamespace(source_system_id=sid), "material_master", vid, ())
        assert keys == {"M2"}

    with app.begin() as c:  # tenant isolation
        c.execute(text("SET LOCAL app.tenant_id = :t"), {"t": other})
        assert c.execute(text("SELECT count(*) FROM record_issues")).scalar() == 0
