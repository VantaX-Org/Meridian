"""Record-level findings + issue lifecycle against a real Postgres (RLS enforced).

Runs with MERIDIAN_TEST_DB_URL (see tests/test_rls_integration.py); skipped otherwise.
Three runs of the same system:
  v1  vendors 1,2 fail CHK-A           → 2 issues opened
  v2  vendor 1 fixed, 3 fails, 2 absent → 1 auto-resolved, 2 untouched (not in extract), 1 new
  v3  vendor 1 fails again              → re-opened
"""

from __future__ import annotations

import json
import os
import uuid

import pandas as pd
import pytest

from checks.base import CheckResult
from checks.frames import TableFrames
from sap.ddic import get_dictionary

pytestmark = pytest.mark.skipif(not os.environ.get("MERIDIAN_TEST_DB_URL"),
                                reason="MERIDIAN_TEST_DB_URL not set")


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
        if c.execute(text("SELECT 1 FROM pg_roles WHERE rolname = 'meridian_issue_app'")).scalar():
            c.execute(text("DROP OWNED BY meridian_issue_app CASCADE"))
        c.execute(text("DROP ROLE IF EXISTS meridian_issue_app"))
        c.execute(text("CREATE ROLE meridian_issue_app LOGIN PASSWORD 'pw' NOSUPERUSER NOBYPASSRLS"))
        c.execute(text("GRANT USAGE, CREATE ON SCHEMA public TO meridian_issue_app"))
        c.execute(text("GRANT ALL ON ALL TABLES IN SCHEMA public TO meridian_issue_app"))
    u = urlparse(url)
    app = create_engine(urlunparse((u.scheme, f"meridian_issue_app:pw@{u.hostname}:{u.port or 5432}",
                                    u.path, "", u.query, "")))
    yield owner, app
    app.dispose()
    with owner.begin() as c:
        c.execute(text("DROP OWNED BY meridian_issue_app CASCADE"))
        c.execute(text("DROP ROLE meridian_issue_app"))
    owner.dispose()


def _result(check_id, keys, total=3, error=None, truncated=False):
    details = {"record_key_fields": ["LFA1.LIFNR"]}
    if truncated:
        details["failing_keys_truncated"] = True
    return CheckResult(check_id=check_id, module="accounts_payable", field="LFA1.NAME1", severity="high",
                       dimension="completeness", passed=not keys, affected_count=len(keys), total_count=total,
                       pass_rate=100.0, message="", details=details, error=error,
                       failing_record_keys=[f"LIFNR={k}" for k in keys], grain="LFA1")


def _frames(vendors):
    return TableFrames({"LFA1": pd.DataFrame({"LFA1.LIFNR": vendors, "LFA1.NAME1": ["x"] * len(vendors)})},
                       get_dictionary("ecc6"), module="accounts_payable")


def _run(app, tid, sid, results, vendors):
    from sqlalchemy import text
    from sqlalchemy.orm import Session

    from api.services.record_issues import track

    vid = str(uuid.uuid4())
    with Session(app) as s:
        s.execute(text("SET app.tenant_id = :t"), {"t": tid})
        s.execute(text("INSERT INTO analysis_versions (id, tenant_id, status, metadata) "
                       "VALUES (:v, :t, 'complete', CAST(:m AS jsonb))"),
                  {"v": vid, "t": tid, "m": json.dumps({"system_id": sid})})
        for r in results:
            s.execute(text("INSERT INTO findings (version_id, tenant_id, module, check_id, severity, dimension, "
                           "affected_count, total_count, details) VALUES (:v, :t, :m, :c, :sev, :d, :a, :n, "
                           "CAST(:det AS jsonb))"),
                      {"v": vid, "t": tid, "m": r.module, "c": r.check_id, "sev": r.severity, "d": r.dimension,
                       "a": r.affected_count, "n": r.total_count,
                       "det": json.dumps({**r.details, **({"error": r.error} if r.error else {})})})
        s.commit()
        stats = track(s, tid, vid, sid, results, _frames(vendors))  # commits per batch: never in a savepoint
        s.commit()
    return vid, stats


def _issues(app, tid):
    from sqlalchemy import text

    with app.begin() as c:
        c.execute(text("SET LOCAL app.tenant_id = :t"), {"t": tid})
        return {(r.check_id, r.record_key): r for r in c.execute(text("SELECT * FROM record_issues"))}


def test_lifecycle_and_diff(app_engine):
    from sqlalchemy import text

    from api.services.record_issues import DIFF_SQL, diff_records_sql

    owner, app = app_engine
    tid, other = str(uuid.uuid4()), str(uuid.uuid4())
    with owner.begin() as c:
        c.execute(text("INSERT INTO tenants (id, name) VALUES (:a, 'T1'), (:b, 'T2')"), {"a": tid, "b": other})
    sid = str(uuid.uuid4())

    v1, st1 = _run(app, tid, sid, [_result("CHK-A", ["1", "2"]), _result("CHK-ERR", ["1"])], ["1", "2", "3"])
    assert st1 == {"failing_records": 3, "created": 3, "reopened": 0, "auto_resolved": 0, "reconciled": 0}

    # vendor 2 is not in the second extract; CHK-ERR errored this time
    v2, st2 = _run(app, tid, sid, [_result("CHK-A", ["3"]), _result("CHK-ERR", [], error="boom")], ["1", "3"])
    assert st2["created"] == 1 and st2["auto_resolved"] == 1
    iss = _issues(app, tid)
    assert iss[("CHK-A", "LIFNR=1")].status == "resolved"
    assert iss[("CHK-A", "LIFNR=1")].resolution == "verified_fixed"
    assert iss[("CHK-A", "LIFNR=2")].status == "open"      # absent from extract → never assumed fixed
    assert iss[("CHK-ERR", "LIFNR=1")].status == "open"    # errored check → no conclusion
    assert iss[("CHK-A", "LIFNR=3")].status == "open"

    v3, st3 = _run(app, tid, sid, [_result("CHK-A", ["1", "3"])], ["1", "3"])
    assert st3["reopened"] == 1
    iss = _issues(app, tid)
    assert iss[("CHK-A", "LIFNR=1")].status == "open" and iss[("CHK-A", "LIFNR=1")].reopened_count == 1

    with app.begin() as c:
        c.execute(text("SET LOCAL app.tenant_id = :t"), {"t": tid})
        d = {r.check_id: r for r in c.execute(text(DIFF_SQL), {"v1": v1, "v2": v2})}
        assert (d["CHK-A"].new, d["CHK-A"].resolved, d["CHK-A"].persisting) == (1, 2, 0)
        assert d["CHK-ERR"].ran_v1 and not d["CHK-ERR"].ran_v2
        rows = c.execute(text(diff_records_sql("resolved")),
                         {"v1": v1, "v2": v2, "cid": "CHK-A", "q": None, "limit": 10, "offset": 0}).fetchall()
        assert [r[0] for r in rows] == ["LIFNR=1", "LIFNR=2"]
        events = c.execute(text("SELECT action FROM record_issue_events ORDER BY created_at")).scalars().all()
        assert events == ["auto_resolved", "reopened"]

    # tenant isolation: the other tenant sees nothing
    assert _issues(app, other) == {}


def test_partial_run_does_not_take_over_the_lifecycle(app_engine):
    from sqlalchemy import text

    owner, app = app_engine
    tid, sid = str(uuid.uuid4()), str(uuid.uuid4())
    with owner.begin() as c:
        c.execute(text("INSERT INTO tenants (id, name) VALUES (:t, 'Partial')"), {"t": tid})
        # a newer run of the same system stopped at the time limit with modules missing
        c.execute(text("INSERT INTO analysis_versions (id, tenant_id, status, run_at, metadata) "
                       "VALUES (:v, :t, 'partial', now() + interval '1 hour', CAST(:m AS jsonb))"),
                  {"v": str(uuid.uuid4()), "t": tid, "m": json.dumps({"system_id": sid})})

    _, stats = _run(app, tid, sid, [_result("CHK-A", ["1"])], ["1"])
    assert "lifecycle" not in stats and stats["created"] == 1


def test_issue_and_diff_api(app_engine):
    """Routes against the same database, through asyncpg, as a non-superuser."""
    import asyncio

    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from api.deps import Tenant, get_db, get_tenant
    from api.routes.record_issues import router as issues_router
    from api.routes.versions import router as versions_router

    owner, app_eng = app_engine
    tid, sid = str(uuid.uuid4()), str(uuid.uuid4())
    with owner.begin() as c:
        c.execute(text("INSERT INTO tenants (id, name) VALUES (:a, 'T3')"), {"a": tid})
    v1, _ = _run(app_eng, tid, sid, [_result("CHK-A", ["1", "2"])], ["1", "2"])
    v2, _ = _run(app_eng, tid, sid, [_result("CHK-A", ["2"])], ["1", "2"])

    url = app_eng.url.set(drivername="postgresql+asyncpg")
    aeng = create_async_engine(url)
    factory = async_sessionmaker(aeng, expire_on_commit=False)

    async def _db():
        async with factory() as s:
            yield s

    api = FastAPI()
    api.include_router(issues_router)
    api.include_router(versions_router)
    api.dependency_overrides[get_db] = _db
    api.dependency_overrides[get_tenant] = lambda: Tenant(uuid.UUID(tid), "T3", [])

    async def scenario():
        async with AsyncClient(transport=ASGITransport(app=api), base_url="http://t") as c:
            steward, analyst = {"X-User-Role": "steward"}, {"X-User-Role": "analyst"}
            r = (await c.get("/api/v1/issues", headers=analyst)).json()
            assert r["counts"] == {"open": 1, "resolved": 1}
            open_id = next(i["id"] for i in r["items"] if i["status"] == "open")
            assert next(i for i in r["items"] if i["status"] == "open")["record_key"] == "LIFNR=2"

            # analyst may comment but not accept risk
            assert (await c.post("/api/v1/issues/bulk", headers=analyst,
                                 json={"ids": [open_id], "status": "accepted", "resolution": "accepted_risk"})).status_code == 403
            assert (await c.post(f"/api/v1/issues/{open_id}/comments", headers=analyst,
                                 json={"body": "Vendor owner contacted"})).status_code == 200
            # accepting needs a resolution
            assert (await c.post("/api/v1/issues/bulk", headers=steward,
                                 json={"ids": [open_id], "status": "accepted"})).status_code == 400
            # a data owner (approve, no assign) signs off acceptance, but may not start work or reassign
            owner_h = {"X-User-Role": "data_owner"}
            assert (await c.post("/api/v1/issues/bulk", headers=owner_h,
                                 json={"ids": [open_id], "status": "in_progress"})).status_code == 403
            assert (await c.post("/api/v1/issues/bulk", headers=owner_h,
                                 json={"ids": [open_id], "status": "accepted", "resolution": "accepted_risk",
                                       "assigned_to": ""})).status_code == 403
            ok = await c.post("/api/v1/issues/bulk", headers=owner_h,
                              json={"ids": [open_id], "status": "accepted", "resolution": "accepted_risk"})
            assert ok.status_code == 200 and ok.json() == {"updated": 1}
            reopen = await c.post("/api/v1/issues/bulk", headers=steward, json={"ids": [open_id], "status": "open"})
            assert reopen.json() == {"updated": 1}
            ok = await c.post("/api/v1/issues/bulk", headers=steward,
                              json={"ids": [open_id], "status": "accepted", "resolution": "accepted_risk",
                                    "note": "Signed off by AP lead"})
            assert ok.json() == {"updated": 1}
            d = (await c.get(f"/api/v1/issues/{open_id}", headers=analyst)).json()
            assert d["issue"]["status"] == "accepted"
            # comment, the data owner's acceptance, the steward's re-open, the steward's acceptance
            assert [e["action"] for e in d["events"]] == ["comment", "status", "status", "status"]
            with app_eng.begin() as conn:
                conn.execute(text("SET LOCAL app.tenant_id = :t"), {"t": tid})
                assert conn.execute(text("SELECT steward_verdict FROM record_issues WHERE id = :i"),
                                    {"i": open_id}).scalar() == "real"
            assert [run["failing"] for run in d["runs"]] == [True, True]

            diff = (await c.get("/api/v1/versions/compare/records", headers=analyst, params={"v2": v2})).json()
            assert diff["v1"] == v1 and diff["totals"] == {"new": 0, "resolved": 1, "persisting": 1}
            keys = (await c.get("/api/v1/versions/compare/records/CHK-A", headers=analyst,
                                params={"v2": v2, "change": "resolved"})).json()["record_keys"]
            assert keys == ["LIFNR=1"]
            pin = await c.post(f"/api/v1/versions/{v1}/baseline", headers=steward)
            assert pin.json()["baseline"] is True

    async def main():
        try:
            await scenario()
        finally:
            await aeng.dispose()

    os.environ["MERIDIAN_DEV_ROLE_HEADER"] = "1"
    try:
        asyncio.run(main())
    finally:
        os.environ.pop("MERIDIAN_DEV_ROLE_HEADER", None)


def test_contract_evaluation_dedupes_exception(app_engine):
    from sqlalchemy import text
    from sqlalchemy.orm import Session

    from api.services.contract_compliance import evaluate_freshness, evaluate_run

    owner, app = app_engine
    tid = str(uuid.uuid4())
    with owner.begin() as c:
        c.execute(text("INSERT INTO tenants (id, name) VALUES (:a, 'T4')"), {"a": tid})
    with Session(app) as s:
        s.execute(text("SET app.tenant_id = :t"), {"t": tid})
        s.execute(text("INSERT INTO contracts (tenant_id, name, producer, consumer, quality_contract, "
                       "volume_contract, freshness_contract, status) VALUES (:t, 'BP quality', "
                       "'SAP business_partner', 'Finance', '{\"min_dqs\": 90}', '{\"min_records\": 10}', "
                       "'{\"max_age_hours\": 24}', 'active')"), {"t": tid})
        for score in (80.0, 85.0):
            vid = str(uuid.uuid4())
            s.execute(text("INSERT INTO analysis_versions (id, tenant_id, status, metadata, dqs_summary) VALUES "
                           "(:v, :t, 'complete', CAST(:m AS jsonb), CAST(:d AS jsonb))"),
                      {"v": vid, "t": tid,
                       "m": json.dumps({"modules": ["business_partner"], "module_rows": {"business_partner": 4}}),
                       "d": json.dumps({"business_partner": {"composite_score": score, "dimension_scores": {}}})})
            res = evaluate_run(s, tid, vid)
            assert [(r["compliant"], r["violations"]) for r in res] == [(False, 2)]  # dqs + volume
        assert evaluate_freshness(s, tid)[0]["fresh"] is True
        s.commit()
        exc = s.execute(text("SELECT description FROM exceptions WHERE type = 'contract_violation'")).fetchall()
        assert len(exc) == 1 and "dqs 85.0 < 90.0" in exc[0][0]
        hist = s.execute(text("SELECT overall_compliant FROM contract_compliance_history")).scalars().all()
        assert hist == [False, False]


def test_master_record_merge(app_engine):
    import asyncio

    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    from api.services.mdm_merge import merge_master_records

    owner, app = app_engine
    tid = str(uuid.uuid4())
    with owner.begin() as c:
        c.execute(text("INSERT INTO tenants (id, name) VALUES (:a, 'T5')"), {"a": tid})
    with app.begin() as c:
        c.execute(text("SET LOCAL app.tenant_id = :t"), {"t": tid})
        for key, fields in (("100", {"NAME_ORG1": "Acme", "BU_GROUP": ""}),
                            ("200", {"NAME_ORG1": "ACME Ltd", "BU_GROUP": "BP01", "TAXNUM": "ZA1"})):
            c.execute(text("INSERT INTO master_records (tenant_id, domain, sap_object_key, golden_fields, status) "
                           "VALUES (:t, 'business_partner', :k, CAST(:f AS jsonb), 'golden')"),
                      {"t": tid, "k": key, "f": json.dumps(fields)})

    aeng = create_async_engine(app.url.set(drivername="postgresql+asyncpg"))

    async def go():
        from sqlalchemy.ext.asyncio import AsyncSession
        try:
            async with AsyncSession(aeng) as db:
                await db.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": tid})
                res = await merge_master_records(db, tid, "business_partner", "100", "200", None,
                                                 {"TAXNUM": "ZA9"})
                assert await merge_master_records(db, tid, "business_partner", "100", "999", None) is None
                await db.commit()
                return res
        finally:
            await aeng.dispose()

    res = asyncio.run(go())
    assert sorted(res["filled_fields"]) == ["BU_GROUP", "TAXNUM"]
    with app.begin() as c:
        c.execute(text("SET LOCAL app.tenant_id = :t"), {"t": tid})
        rec = {r.sap_object_key: r for r in c.execute(text("SELECT * FROM master_records"))}
        assert rec["100"].golden_fields == {"NAME_ORG1": "Acme", "BU_GROUP": "BP01", "TAXNUM": "ZA9"}
        assert rec["100"].source_contributions["TAXNUM"]["source_system"] == "steward_override"
        assert rec["200"].status == "superseded"
        kinds = sorted(c.execute(text("SELECT change_type FROM master_record_history")).scalars())
        assert kinds == ["merged", "superseded"]


def test_hq_rule_governance_round_trip(app_engine, monkeypatch):
    """Manifest sync lands in rules_hq_cache; load_overrides reads it (+ tenant toggle)."""
    from sqlalchemy import text
    from sqlalchemy.orm import Session

    import workers.db as wdb
    from api.deps import _DEV_TENANT
    from api.middleware.licence import _do_sync_manifest
    from checks.overrides import load_overrides

    owner, app = app_engine
    with owner.begin() as c:
        c.execute(text("INSERT INTO tenants (id, name) VALUES (:t, 'Dev') ON CONFLICT DO NOTHING"),
                  {"t": str(_DEV_TENANT.id)})
    monkeypatch.setattr(wdb, "_engine", app)
    _do_sync_manifest([{"id": "BP001", "enabled": False}, {"id": "BP002", "severity": "critical"}],
                      [{"module": "business_partner", "standard_field": "BUT000.BU_TYPE", "customer_field": "ZTYPE"}])
    with Session(app) as s:
        s.execute(text("SET app.tenant_id = :t"), {"t": str(_DEV_TENANT.id)})
        o = load_overrides(s)
        assert o["BP001"]["enabled"] is False and o["BP002"]["severity"] == "critical"
        assert s.execute(text("SELECT customer_field FROM field_mappings WHERE standard_field = 'BUT000.BU_TYPE'")).scalar() == "ZTYPE"


def test_versions_and_trends_per_object(app_engine):
    """Three analysed downloads of one system: deltas, comparability flags, baseline, re-analyse gate."""
    import asyncio
    from unittest.mock import patch

    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from api.deps import Tenant, get_db, get_tenant
    from api.routes.system_objects import router as objects_router
    from api.routes.versions import router as versions_router

    owner, app_eng = app_engine
    tid, sid = str(uuid.uuid4()), str(uuid.uuid4())
    with owner.begin() as c:
        c.execute(text("INSERT INTO tenants (id, name) VALUES (:a, 'T6')"), {"a": tid})
    with app_eng.begin() as c:
        c.execute(text("SET LOCAL app.tenant_id = :t"), {"t": tid})
        c.execute(text("INSERT INTO sap_systems (id, tenant_id, name) VALUES (:s, :t, 'PRD')"), {"s": sid, "t": tid})
        vids = []
        for i, (dqs, rows, scope, rules, failing) in enumerate([
            (80.0, 100, {}, "r1", ["1", "2", "3"]),
            (86.0, 104, {}, "r1", ["2"]),
            (90.0, 60, {"company_codes": ["1000"]}, "r2", []),
        ]):
            vid = str(uuid.uuid4())
            vids.append(vid)
            meta = {"system_id": sid, "modules": ["accounts_payable"], "object_rows": {"accounts_payable": rows},
                    "scope": scope, "rule_set": rules, "dataset_path": f"staging/{vid}/",
                    **({"baseline": True} if i == 0 else {})}
            c.execute(text("INSERT INTO analysis_versions (id, tenant_id, status, run_at, metadata, dqs_summary) "
                           "VALUES (:v, :t, 'complete', now() - make_interval(days => :d), CAST(:m AS jsonb), "
                           "CAST(:q AS jsonb))"),
                      {"v": vid, "t": tid, "d": 10 - i, "m": json.dumps(meta),
                       "q": json.dumps({"accounts_payable": {"composite_score": dqs, "dimension_scores": {"completeness": dqs}}})})
            for k in failing:
                c.execute(text("INSERT INTO finding_records (tenant_id, version_id, check_id, module, record_key) "
                               "VALUES (:t, :v, 'AP001', 'accounts_payable', :k)"), {"t": tid, "v": vid, "k": f"LIFNR={k}"})

    aeng = create_async_engine(app_eng.url.set(drivername="postgresql+asyncpg"))
    factory = async_sessionmaker(aeng, expire_on_commit=False)

    async def _db():
        async with factory() as s:
            yield s

    api = FastAPI()
    api.include_router(objects_router)
    api.include_router(versions_router)
    api.dependency_overrides[get_db] = _db
    api.dependency_overrides[get_tenant] = lambda: Tenant(uuid.UUID(tid), "T6", [])

    async def scenario():
        h = {"X-User-Role": "analyst"}
        async with AsyncClient(transport=ASGITransport(app=api), base_url="http://t") as c:
            vs = (await c.get(f"/api/v1/systems/{sid}/versions", headers=h)).json()["versions"]
            assert [v["records"]["accounts_payable"] for v in vs] == [60, 104, 100]  # newest first
            t = (await c.get(f"/api/v1/systems/{sid}/trends", headers=h, params={"object": "accounts_payable"})).json()
            pts = t["series"]["accounts_payable"]
            assert [p["failing_records"] for p in pts] == [3, 1, 0]
            assert pts[1]["dqs_delta"] == 6.0 and pts[1]["failing_records_delta"] == -2 and pts[1]["comparable"]
            assert set(pts[2]["flags"]) == {"scope_changed", "rules_changed", "volume_shift"}
            s = t["summary"][0]
            assert s["vs_baseline"] == {"version_id": vids[0], "pinned": True, "dqs_delta": 10.0,
                                        "failing_records_delta": -3}
            with patch("workers.tasks.run_checks.run_checks.delay") as delay:
                delay.return_value.id = "job-1"
                r = await c.post(f"/api/v1/versions/{vids[1]}/analyse", headers={"X-User-Role": "steward"})
                assert r.status_code == 202
                assert delay.call_args.kwargs["reanalyse"] is True
                again = await c.post(f"/api/v1/versions/{vids[1]}/analyse", headers={"X-User-Role": "steward"})
                assert again.status_code == 409  # already pending

    async def main():
        try:
            await scenario()
        finally:
            await aeng.dispose()

    os.environ["MERIDIAN_DEV_ROLE_HEADER"] = "1"
    try:
        asyncio.run(main())
    finally:
        os.environ.pop("MERIDIAN_DEV_ROLE_HEADER", None)


def test_postal_code_reference_upload_feeds_the_rules(app_engine):
    """Upload an official postal-code list → stored per system under RLS → loaded with the
    system's configuration → PX- rules generated for the countries it covers."""
    import asyncio

    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.orm import Session

    from api.deps import Tenant, get_db, get_tenant
    from api.routes.system_objects import router as objects_router
    from checks.country_rules import generate
    from checks.field_status_rules import load_config

    owner, app_eng = app_engine
    tid, sid = str(uuid.uuid4()), str(uuid.uuid4())
    with owner.begin() as c:
        c.execute(text("INSERT INTO tenants (id, name) VALUES (:a, 'T7')"), {"a": tid})
    with app_eng.begin() as c:
        c.execute(text("SET LOCAL app.tenant_id = :t"), {"t": tid})
        c.execute(text("INSERT INTO sap_systems (id, tenant_id, name) VALUES (:s, :t, 'PRD')"), {"s": sid, "t": tid})
    aeng = create_async_engine(app_eng.url.set(drivername="postgresql+asyncpg"))
    factory = async_sessionmaker(aeng, expire_on_commit=False)

    async def _db():
        async with factory() as s:
            yield s

    api = FastAPI()
    api.include_router(objects_router)
    api.dependency_overrides[get_db] = _db
    api.dependency_overrides[get_tenant] = lambda: Tenant(uuid.UUID(tid), "T7", [])

    async def scenario():
        async with AsyncClient(transport=ASGITransport(app=api), base_url="http://t") as c:
            csv = "country,postcode\nZA,2196\nza,0700\nZA,=CMD()\nGB,SW1A 1AA\n"
            r = await c.post(f"/api/v1/systems/{sid}/reference/postal-codes", content=csv.encode(),
                             headers={"X-User-Role": "analyst"})
            assert r.status_code == 403  # managing a system's reference data is an admin action
            r = await c.post(f"/api/v1/systems/{sid}/reference/postal-codes", content=csv.encode(),
                             headers={"X-User-Role": "admin"})
            assert r.status_code == 200 and {k: r.json()[k] for k in ("kind", "records", "countries")} == {
                "kind": "postal-codes", "records": 3, "countries": ["GB", "ZA"]}  # formula row rejected
            bics = "BIC\nSBZAZAJJ\nfirnzajj903\nNOT-A-BIC\n"
            r = await c.post(f"/api/v1/systems/{sid}/reference/bic", content=bics.encode(),
                             headers={"X-User-Role": "analyst"})
            assert r.status_code == 403
            r = await c.post(f"/api/v1/systems/{sid}/reference/bic", content=bics.encode(),
                             headers={"X-User-Role": "admin"})
            assert r.status_code == 200 and r.json()["records"] == 2 and r.json()["countries"] == ["ZA"]
            lists = (await c.get(f"/api/v1/systems/{sid}/reference", headers={"X-User-Role": "analyst"})).json()
            assert [(x["kind"], x["records"], x["countries"]) for x in lists] == [
                ("bic", 2, ["ZA"]), ("postal-codes", 3, ["GB", "ZA"])]
            assert [(c["country"], c["records"]) for c in lists[1]["by_country"]] == [("GB", 1), ("ZA", 2)]
            assert all(c["loaded_at"] for c in lists[1]["by_country"]) and lists[0]["loaded_at"]

    async def main():
        try:
            await scenario()
        finally:
            await aeng.dispose()

    os.environ["MERIDIAN_DEV_ROLE_HEADER"] = "1"
    try:
        asyncio.run(main())
    finally:
        os.environ.pop("MERIDIAN_DEV_ROLE_HEADER", None)
    with Session(app_eng) as s:
        s.execute(text("SET app.tenant_id = :t"), {"t": tid})
        config = load_config(s, sid)
    assert len(config["REF_POSTAL"]) == 3
    assert sorted(r["BIC"] for r in config["REF_BIC"]) == ["FIRNZAJJ903", "SBZAZAJJXXX"]
    rules = generate("accounts_payable", [{"field": "LFA1.LIFNR", "check_class": "null_check"}], config,
                     get_dictionary("ecc6"))
    px = next(r for r in rules if r["id"] == "PX-LFA1-PSTLZ")
    assert px["countries"] == ["GB", "ZA"] and "ZA|0700" in px["keys"]


def test_pilot_scorecard_precision_and_recall(app_engine):
    """Steward decisions on issues → precision per rule; uploaded known issues → recall; RLS-scoped."""
    import asyncio

    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from api.deps import Tenant, get_db, get_tenant
    from api.routes.pilot import router as pilot_router

    owner, app_eng = app_engine
    tid, other, sid = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
    with owner.begin() as c:
        c.execute(text("INSERT INTO tenants (id, name) VALUES (:a, 'T8'), (:b, 'T9')"), {"a": tid, "b": other})
    with app_eng.begin() as c:
        c.execute(text("SET LOCAL app.tenant_id = :t"), {"t": tid})
        c.execute(text("INSERT INTO sap_systems (id, tenant_id, name) VALUES (:s, :t, 'PRD')"), {"s": sid, "t": tid})
    vendors = [str(i) for i in range(1, 13)]
    vid, _ = _run(app_eng, tid, sid, [_result("CHK-A", vendors, total=12)], vendors)
    with app_eng.begin() as c:
        c.execute(text("SET LOCAL app.tenant_id = :t"), {"t": tid})
        c.execute(text("UPDATE findings SET details = jsonb_build_object('message', 'this system''s message') "
                       "WHERE version_id = :v"), {"v": vid})
        ov = str(uuid.uuid4())   # a newer run of another system that raised the same rule
        c.execute(text("INSERT INTO analysis_versions (id, tenant_id, status) VALUES (:v, :t, 'complete')"),
                  {"v": ov, "t": tid})
        c.execute(text("INSERT INTO findings (version_id, tenant_id, module, check_id, severity, dimension, "
                       "affected_count, total_count, details, created_at) VALUES (:v, :t, 'accounts_payable', "
                       "'CHK-A', 'high', 'completeness', 1, 1, '{\"message\": \"other system\"}', "
                       "now() + interval '1 day')"), {"v": ov, "t": tid})
        for k, res in [("1", "false_positive"), ("2", "false_positive")] + [(str(i), "fixed_in_source")
                                                                           for i in range(3, 12)]:
            c.execute(text("UPDATE record_issues SET status = 'resolved', resolution = :r, steward_verdict = "
                           "CASE WHEN :r = 'false_positive' THEN 'false_positive' ELSE 'real' END "
                           "WHERE record_key = :k"), {"r": res, "k": f"LIFNR={k}"})
    aeng = create_async_engine(app_eng.url.set(drivername="postgresql+asyncpg"))
    factory = async_sessionmaker(aeng, expire_on_commit=False)

    async def _db():
        async with factory() as s:
            yield s

    api = FastAPI()
    api.include_router(pilot_router)
    api.dependency_overrides[get_db] = _db
    who = {"tenant": tid}
    api.dependency_overrides[get_tenant] = lambda: Tenant(uuid.UUID(who["tenant"]), "T", [])

    async def scenario():
        async with AsyncClient(transport=ASGITransport(app=api), base_url="http://t") as c:
            csv = ("object,record,note\naccounts_payable,1,duplicate vendor\n,LIFNR=0000000005,\n"
                   "accounts_payable,99,known bad\nfi_gl,7,\n=HYPERLINK(1),x,\n")
            url = f"/api/v1/systems/{sid}/pilot"
            r = await c.post(f"{url}/known-issues", content=csv.encode(), headers={"X-User-Role": "analyst"})
            assert r.status_code == 403
            r = await c.post(f"{url}/known-issues", content=csv.encode(), headers={"X-User-Role": "admin"})
            assert r.status_code == 200 and r.json() == {"records": 4, "rejected": 1}
            card = (await c.get(f"{url}/scorecard", headers={"X-User-Role": "analyst"})).json()
            assert card["precision"]["reviewed"] == 11 and card["precision"]["false_positives"] == 2
            [rule] = card["rules"]
            assert rule["check_id"] == "CHK-A" and rule["flagged"] == 12 and rule["open"] == 1
            assert rule["message"] == "this system's message"   # not the other system's newer run
            assert rule["precision"] == round(9 / 11, 4) and rule["needs_tuning"]
            rec = card["recall"]
            assert (rec["known"], rec["caught"], rec["missed_total"]) == (4, 2, 2)
            assert {m["record_ref"] for m in rec["missed"]} == {"99", "7"} and rec["objects_not_analysed"] == ["fi_gl"]
            # the next run still finds the 'fixed' vendors: their issues re-open, the verdicts stay
            _run(app_eng, tid, sid, [_result("CHK-A", vendors, total=12)], vendors)
            again = (await c.get(f"{url}/scorecard", headers={"X-User-Role": "analyst"})).json()
            assert again["rules"][0]["open"] == 12 and again["precision"] == card["precision"]  # all 11 re-opened
            who["tenant"] = other   # another tenant sees neither the system nor its lists
            r = await c.get(f"{url}/scorecard", headers={"X-User-Role": "admin"})
            assert r.status_code == 404

    async def main():
        try:
            await scenario()
        finally:
            await aeng.dispose()

    os.environ["MERIDIAN_DEV_ROLE_HEADER"] = "1"
    try:
        asyncio.run(main())
    finally:
        os.environ.pop("MERIDIAN_DEV_ROLE_HEADER", None)


def test_tenant_catalogues_seeded_and_kept_in_step(app_engine):
    """A tenant created after the migrations gets the rule catalogue and standard fields;
    a re-run adds nothing and keeps the customer's rule toggle."""
    from sqlalchemy import text

    from api.services.tenant_seed import rule_catalogue, seed_tenant, standard_fields

    owner, app_eng = app_engine
    tid = str(uuid.uuid4())
    with owner.begin() as c:
        c.execute(text("INSERT INTO tenants (id, name) VALUES (:a, 'T10')"), {"a": tid})
    with app_eng.begin() as c:
        got = seed_tenant(c, tid)
    assert got == {"rules": len(rule_catalogue()), "field_mappings": len(standard_fields()), "terms": got["terms"]}
    assert got["rules"] > 1000 and got["terms"] > 0
    with app_eng.begin() as c:
        c.execute(text("SET LOCAL app.tenant_id = :t"), {"t": tid})
        c.execute(text("UPDATE rules SET enabled = false WHERE name LIKE 'AP016:%'"))
    with app_eng.begin() as c:
        assert seed_tenant(c, tid) == {"rules": 0, "field_mappings": 0, "terms": 0}
        c.execute(text("SET LOCAL app.tenant_id = :t"), {"t": tid})
        assert c.execute(text("SELECT enabled FROM rules WHERE name LIKE 'AP016:%'")).scalar() is False


def test_baseline_monitor_drafts_regressions(app_engine, monkeypatch):
    """A run compared with the pinned post-cleanup baseline: new failures become a
    system-drafted batch once; whoever accepted its proposals cannot also approve it."""
    import asyncio

    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.orm import Session

    from api.deps import Tenant, get_db, get_tenant
    from api.routes import remediation as rem_routes
    from api.services import monitor

    owner, app = app_engine
    tid, sid = str(uuid.uuid4()), str(uuid.uuid4())
    with owner.begin() as c:
        c.execute(text("INSERT INTO tenants (id, name) VALUES (:a, 'T-mon')"), {"a": tid})

    def _check(vid):
        with Session(app) as s:
            s.execute(text("SET app.tenant_id = :t"), {"t": tid})
            out = monitor.check(s, tid, vid, sid)
            if out:
                monitor.notify(s, tid, vid, out)
            s.commit()
        return out

    v1, _ = _run(app, tid, sid, [_result("CHK-A", ["1"])], ["1", "2", "3"])
    assert _check(v1) is None  # nothing pinned yet
    with app.begin() as c:
        c.execute(text("SET LOCAL app.tenant_id = :t"), {"t": tid})
        c.execute(text("UPDATE analysis_versions SET metadata = metadata || '{\"baseline\": true}' WHERE id = :v"),
                  {"v": v1})

    v2, _ = _run(app, tid, sid, [_result("CHK-A", ["1", "3"])], ["1", "2", "3"])
    m2 = _check(v2)
    assert (m2["baseline_id"], m2["new_records"], m2["regressed_check_count"]) == (v1, 1, 1)
    assert m2["batch_items"] == 1 and m2["batch_id"]

    # same failures next day: already in the open draft, so no second batch
    v3, _ = _run(app, tid, sid, [_result("CHK-A", ["1", "3"])], ["1", "2", "3"])
    m3 = _check(v3)
    assert m3["new_records"] == 1 and m3["batch_id"] is None

    with app.begin() as c:
        c.execute(text("SET LOCAL app.tenant_id = :t"), {"t": tid})
        batch = c.execute(text("SELECT id, created_by, created_by_label FROM remediation_batches")).one()
        assert batch.created_by is None and batch.created_by_label == monitor.MONITOR_LABEL
        assert c.execute(text("SELECT record_key FROM remediation_items")).scalars().all() == ["LIFNR=3"]
        assert c.execute(text("SELECT metadata->'monitor'->>'new_records' FROM analysis_versions WHERE id = :v"),
                         {"v": v3}).scalar() == "1"
        assert c.execute(text("SELECT link FROM notifications WHERE type = 'monitor' ORDER BY created_at LIMIT 1")
                         ).scalar() == f"/work?batch={batch.id}"
        st = monitor.status(c)
        assert [(x["scope"], x["baseline"]["id"], x["latest"]["id"]) for x in st] == [(sid, v1, v3)]

    accepter, approver = str(uuid.uuid4()), str(uuid.uuid4())
    with owner.begin() as c:
        c.execute(text("INSERT INTO users (id, tenant_id, email, name, role) VALUES "
                       "(:a, :t, 'a@x', 'A', 'steward'), (:b, :t, 'b@x', 'B', 'steward')"), {"a": accepter, "b": approver, "t": tid})
        c.execute(text("INSERT INTO remediation_events (tenant_id, batch_id, user_id, user_label, action) "
                       "VALUES (:t, :b, :u, 'a@x', 'accepted')"), {"t": tid, "b": batch.id, "u": accepter})
        # the steward enters the value: a change without one is never approved (F12)
        c.execute(text("UPDATE remediation_items SET proposed_value = 'NEW' WHERE batch_id = :b"), {"b": batch.id})

    aeng = create_async_engine(app.url.set(drivername="postgresql+asyncpg"))
    factory = async_sessionmaker(aeng, expire_on_commit=False)

    async def _db():
        async with factory() as s:
            yield s

    api = FastAPI()
    api.include_router(rem_routes.router)
    api.dependency_overrides[get_db] = _db
    api.dependency_overrides[get_tenant] = lambda: Tenant(uuid.UUID(tid), "T-mon", [])
    who = {"id": accepter}
    monkeypatch.setattr(rem_routes, "current_user_id", lambda request=None: who["id"])

    async def scenario():
        try:
            async with AsyncClient(transport=ASGITransport(app=api), base_url="http://t") as c:
                h = {"X-User-Role": "steward"}
                mon = (await c.get("/api/v1/remediation/monitor", headers=h)).json()["items"]
                assert mon[0]["monitor"]["new_records"] == 1
                url = f"/api/v1/remediation/batches/{batch.id}/approve"
                assert (await c.post(url, headers=h)).status_code == 403
                who["id"] = approver
                assert (await c.post(url, headers=h)).json()["status"] == "approved"
        finally:
            await aeng.dispose()

    monkeypatch.setenv("MERIDIAN_DEV_ROLE_HEADER", "1")
    asyncio.run(scenario())


def test_fully_passing_check_resolves(app_engine):
    """A check that ran but now passes for every record has no finding_records this run; it must still
    get a lifecycle batch, or its open issues never auto-resolve."""
    from sqlalchemy import text

    owner, app = app_engine
    tid, sid = str(uuid.uuid4()), str(uuid.uuid4())
    with owner.begin() as c:
        c.execute(text("INSERT INTO tenants (id, name) VALUES (:a, 'TP')"), {"a": tid})
    _run(app, tid, sid, [_result("CHK-P", ["1", "2"]), _result("CHK-Q", ["1"])], ["1", "2"])
    # second run: CHK-P now passes for every record, CHK-Q still fails
    _, st = _run(app, tid, sid, [_result("CHK-P", []), _result("CHK-Q", ["1"])], ["1", "2"])
    assert st["auto_resolved"] == 2
    iss = _issues(app, tid)
    assert iss[("CHK-P", "LIFNR=1")].status == "resolved"
    assert iss[("CHK-P", "LIFNR=2")].status == "resolved"
    assert iss[("CHK-P", "LIFNR=1")].resolution == "verified_fixed"
    assert iss[("CHK-Q", "LIFNR=1")].status == "open"


def test_truncated_check_never_auto_resolves(app_engine):
    """A check over the failing-record cap lists only some failing records. A record missing from that
    list is not proof of a fix, so its open issue must stay open; a clean check in the same batch still
    resolves."""
    from sqlalchemy import text

    owner, app = app_engine
    tid, sid = str(uuid.uuid4()), str(uuid.uuid4())
    with owner.begin() as c:
        c.execute(text("INSERT INTO tenants (id, name) VALUES (:a, 'TT')"), {"a": tid})
    _run(app, tid, sid, [_result("CHK-T", ["1", "2"]), _result("CHK-C", ["1"])], ["1", "2"])
    _, st = _run(app, tid, sid, [_result("CHK-T", ["1"], truncated=True), _result("CHK-C", [])], ["1", "2"])
    assert st["auto_resolved"] == 1
    iss = _issues(app, tid)
    assert iss[("CHK-T", "LIFNR=2")].status == "open"
    assert iss[("CHK-C", "LIFNR=1")].status == "resolved"
    _, st = _run(app, tid, sid, [_result("CHK-T", ["1"], truncated=True)], ["1", "2"])
    assert st["auto_resolved"] == 0
    assert _issues(app, tid)[("CHK-T", "LIFNR=2")].status == "open"


def test_reconcile_marks_exported_items_fixed_during_track(app_engine):
    """track reconciles exported fix batches per lifecycle batch, while that batch's tmp_present (the
    records evaluated in this run) is still populated - its commit drops it. An item whose record no
    longer fails becomes ``fixed``; one that still fails ``still_failing``."""
    from sqlalchemy import text
    from sqlalchemy.orm import Session

    from api.services.remediation import reconcile

    owner, app = app_engine
    tid, sid = str(uuid.uuid4()), str(uuid.uuid4())
    with owner.begin() as c:
        c.execute(text("INSERT INTO tenants (id, name) VALUES (:a, 'TR')"), {"a": tid})
    _run(app, tid, sid, [_result("CHK-R", ["1", "2"])], ["1", "2"])
    bid = str(uuid.uuid4())
    with app.begin() as c:
        c.execute(text("SET LOCAL app.tenant_id = :t"), {"t": tid})
        c.execute(text("INSERT INTO remediation_batches (id, tenant_id, name, status, exported_at) "
                       "VALUES (:b, :t, 'fix', 'exported', now() - interval '1 minute')"), {"b": bid, "t": tid})
        c.execute(text("INSERT INTO remediation_items (tenant_id, batch_id, scope, module, check_id, record_key, "
                       "grain, field, proposed_value) VALUES "
                       "(:t, :b, :s, 'accounts_payable', 'CHK-R', 'LIFNR=1', 'LFA1', 'LFA1.NAME1', 'A'), "
                       "(:t, :b, :s, 'accounts_payable', 'CHK-R', 'LIFNR=2', 'LFA1', 'LFA1.NAME1', 'B')"),
                  {"t": tid, "b": bid, "s": sid})

    # vendor 2 was fixed in SAP; vendor 1 still fails
    vid, st = _run(app, tid, sid, [_result("CHK-R", ["1"])], ["1", "2"])
    assert st["reconciled"] == 2
    with app.begin() as c:
        c.execute(text("SET LOCAL app.tenant_id = :t"), {"t": tid})
        rows = dict(c.execute(text("SELECT record_key, recon_status FROM remediation_items "
                                   "WHERE recon_version = :v"), {"v": vid}).all())
        assert rows == {"LIFNR=1": "still_failing", "LIFNR=2": "fixed"}
        assert c.execute(text("SELECT count(*) FROM remediation_events WHERE batch_id = :b "
                              "AND action = 'reconciled'"), {"b": bid}).scalar() == 2
        c.execute(text("UPDATE remediation_items SET recon_status = NULL, recon_version = NULL"))

    # a reconcile outside track (no tmp_present) never claims an item fixed
    with Session(app) as s:
        s.execute(text("SET app.tenant_id = :t"), {"t": tid})
        assert reconcile(s, tid, vid, sid) == 1  # only the still-failing item
        s.commit()


def test_reconcile_proves_an_item_fixed_after_a_steward_resolved_its_issue(app_engine):
    """A steward marks the issue fixed_in_source before the next run. The item has no open issue any more, but
    its key must still reach tmp_present, or the run could never prove the exported fix."""
    from sqlalchemy import text

    owner, app = app_engine
    tid, sid = str(uuid.uuid4()), str(uuid.uuid4())
    with owner.begin() as c:
        c.execute(text("INSERT INTO tenants (id, name) VALUES (:a, 'TS')"), {"a": tid})
    _run(app, tid, sid, [_result("CHK-S", ["1"])], ["1", "2"])
    bid = str(uuid.uuid4())
    with app.begin() as c:
        c.execute(text("SET LOCAL app.tenant_id = :t"), {"t": tid})
        c.execute(text("INSERT INTO remediation_batches (id, tenant_id, name, status, exported_at) "
                       "VALUES (:b, :t, 'fix', 'exported', now() - interval '1 minute')"), {"b": bid, "t": tid})
        c.execute(text("INSERT INTO remediation_items (tenant_id, batch_id, scope, module, check_id, record_key, "
                       "grain, field, proposed_value) VALUES "
                       "(:t, :b, :s, 'accounts_payable', 'CHK-S', 'LIFNR=1', 'LFA1', 'LFA1.NAME1', 'A')"),
                  {"t": tid, "b": bid, "s": sid})
        c.execute(text("UPDATE record_issues SET status = 'resolved', resolution = 'fixed_in_source', "
                       "resolved_at = now() WHERE record_key = 'LIFNR=1'"))

    vid, st = _run(app, tid, sid, [_result("CHK-S", [])], ["1", "2"])
    assert st["reconciled"] == 1
    with app.begin() as c:
        c.execute(text("SET LOCAL app.tenant_id = :t"), {"t": tid})
        assert c.execute(text("SELECT recon_status FROM remediation_items WHERE recon_version = :v"),
                         {"v": vid}).scalar() == "fixed"


def test_run_checks_lifecycle_session_resets_tenant_per_transaction(app_engine):
    """run_checks' step-9 session commits (DQS, each lifecycle batch) before the finding_records DELETE,
    reconcile and monitor steps; after a commit the pooled connection may carry another tenant (or
    none). A session-level SET issued once is lost; tenant_session sets it in every transaction."""
    import inspect

    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import Session

    from workers.db import tenant_session
    from workers.tasks import run_checks

    owner, app = app_engine
    tid, other, vid = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
    with owner.begin() as c:
        c.execute(text("INSERT INTO tenants (id, name) VALUES (:a, 'TS'), (:b, 'TO')"), {"a": tid, "b": other})
        c.execute(text("INSERT INTO analysis_versions (id, tenant_id, status) VALUES (:v, :t, 'complete')"),
                  {"v": vid, "t": tid})
    eng = create_engine(app.url.render_as_string(hide_password=False), pool_size=1, max_overflow=0)
    try:
        def visible(make_session):
            with make_session() as s:
                s.execute(text("SET app.tenant_id = :t"), {"t": tid})
                s.commit()  # the connection goes back to the pool
                with eng.connect() as c:  # another job on that same backend, for another tenant
                    c.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": other})
                    c.commit()
                return s.execute(text("SELECT count(*) FROM analysis_versions WHERE id = :v"), {"v": vid}).scalar()

        # A plain Session that issued a session-level SET now keeps its tenant too: the Session after_begin
        # hook in workers.db reapplies it transaction-local, so the other job's tenant never shows through.
        assert visible(lambda: Session(eng)) == 1
        assert visible(lambda: tenant_session(eng, tid)) == 1
    finally:
        eng.dispose()

    src = inspect.getsource(run_checks)
    step9 = src[src.index("# Step 9: findings of the post-passes"):src.index("# Step 9b")]
    assert "with tenant_session(engine, tenant_id) as session:" in step9


def test_multi_batch_lifecycle_tracks_every_batch(app_engine, monkeypatch):
    """track commits after each lifecycle batch. Run inside begin_nested, that commit closed the
    savepoint's transaction and batch 2 raised "Can't operate on closed transaction inside context
    manager", so only the first batch of a large run was tracked and the monitor never ran."""
    import inspect

    from sqlalchemy import text

    from workers.tasks import run_checks

    owner, app = app_engine
    tid, sid = str(uuid.uuid4()), str(uuid.uuid4())
    with owner.begin() as c:
        c.execute(text("INSERT INTO tenants (id, name) VALUES (:a, 'TB')"), {"a": tid})
    monkeypatch.setenv("MERIDIAN_LIFECYCLE_RECORDS", "1000")  # the floor: one check per batch here
    vendors = [str(i) for i in range(1000)]
    _run(app, tid, sid, [_result("CHK-B1", vendors, total=1000), _result("CHK-B2", vendors, total=1000)], vendors)
    iss = _issues(app, tid)
    assert sum(1 for k in iss if k[0] == "CHK-B1") == 1000
    assert sum(1 for k in iss if k[0] == "CHK-B2") == 1000

    src = inspect.getsource(run_checks)
    step9b = src[src.index("# Step 9b"):src.index("# Step 9c")]
    call = step9b.index("stats = track(")
    assert "with session.begin_nested():" not in step9b[:call]
