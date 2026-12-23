"""Lane C: exposure from open documents on a real database (lane A's evidence functions faked)."""
from __future__ import annotations

import os
import uuid
from datetime import date

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from api.services import proven_cost as pc
from tests import blast_seed as bs
from tests import workflow_seed as seed
from tests.m2_client import make_client

pytestmark = pytest.mark.skipif(not os.getenv("MERIDIAN_TEST_DB_URL"), reason="requires MERIDIAN_TEST_DB_URL")


@pytest.fixture
def world(monkeypatch):
    eng = seed.engine()
    w = seed.seed_tenant(eng)
    from api.services import blast
    e = blast.entry("ecc", "vendor", "ap_open_item")  # only payables are read: the other kinds have no row
    ev = bs.evidence(eng, w, covered=tuple({*e["tables"], *e["amount_tables"]}))
    bs.fake_evidence(monkeypatch, ev, w["tid"])
    vid = str(uuid.uuid4())
    with seed.tenant_conn(eng, w["tid"]) as c:
        c.execute(text("INSERT INTO analysis_versions (id, tenant_id, status, run_at) VALUES (:v, :t, 'complete', now())"),
                  {"v": vid, "t": w["tid"]})
        for cid, key in (("AP_1", "LIFNR=V1|BUKRS=1000"), ("AP_2", "LIFNR=V1"), ("AP_1", "LIFNR=V2|BUKRS=1000"),
                         ("AP_3", "LIFNR=V9"), ("MM_1", "MATNR=M1|WERKS=1000"), ("MM_9", "row:7")):
            c.execute(text("INSERT INTO finding_records (tenant_id, version_id, check_id, module, grain, record_key) "
                           "VALUES (:t, :v, :c, 'accounts_payable', 'LFA1', :k)"), {"t": w["tid"], "v": vid, "c": cid, "k": key})
    bs.totals(eng, w, ev, "vendor", "ap_open_item", "V1", docs=3, by_currency={"ZAR": 70.0, "EUR": 5.0})
    bs.totals(eng, w, ev, "vendor", "ap_open_item", "V2", docs=2, by_currency={"ZAR": 30.0})
    bs.totals(eng, w, ev, "vendor", "ap_open_item", "V3", docs=9, by_currency={"ZAR": 900.0})  # no failing record
    yield eng, w, ev, vid
    bs.cleanup(eng, w)
    eng.dispose()


def _rows(eng, w, ev, vid):
    with Session(eng) as s:
        s.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": w["tid"]})
        return {r["metric"]: r for r in pc.exposure(s, w["tid"], vid, ev["system_id"])}


def test_exposure_sums_distinct_masters_per_currency_and_names_the_checks(world):
    eng, w, ev, vid = world
    r = _rows(eng, w, ev, vid)["exposure_open_payables"]
    assert r["documents"] == 5 and r["by_currency"] == {"ZAR": 100.0, "EUR": 5.0}
    assert r["currency"] is None and r["check_ids"] == ["AP_1", "AP_2"]  # AP_3 (V9) matched no totals row
    assert r["kind"] == "ap_open_item" and r["evidence_run_id"] == ev["run_id"]


def test_no_amount_for_count_only_kinds_or_missing_coverage(world, monkeypatch):
    eng, w, ev, vid = world
    assert set(_rows(eng, w, ev, vid)) == {"exposure_open_payables"}  # only kinds with totals and coverage have a row
    from api.services import process_evidence as pe
    monkeypatch.setattr(pe, "coverage", lambda s, t, r: {"BSIK": {"status": "not_read"}})
    assert _rows(eng, w, ev, vid) == {}


def test_a_single_currency_gives_one_amount(world):
    eng, w, ev, vid = world
    with seed.tenant_conn(eng, w["tid"]) as c:
        c.execute(text("UPDATE open_document_totals SET by_currency = '{\"ZAR\": 70.0}'::jsonb WHERE object_id = 'V1'"))
    r = _rows(eng, w, ev, vid)["exposure_open_payables"]
    assert r["currency"] == "ZAR" and r["amount"] == 100.0


@pytest.mark.anyio
async def test_purged_evidence_hides_the_amount(world, monkeypatch):
    eng, w, ev, vid = world
    with Session(eng) as s:
        s.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": w["tid"]})
        s.execute(text("INSERT INTO proven_cost_results (tenant_id, version_id, metric, amount, currency, by_currency, "
                       "documents, check_ids, items, evidence_run_id) VALUES (:t, :v, 'exposure_open_payables', 100, 'ZAR', "
                       "'{\"ZAR\": 100}', 5, '{AP_1}', '[]', :r)"), {"t": w["tid"], "v": vid, "r": ev["run_id"]})
        s.commit()
    deps, client = make_client(monkeypatch, w["tid"], w["alice"])
    await deps.engine.dispose()
    H = {"X-User-Role": "admin", "Authorization": "Bearer test-token"}
    async with client:
        ok = (await client.get(f"/api/v1/insights/exposure?version_id={vid}", headers=H)).json()
        assert ok["rows"][0]["amount"] == 100.0 and ok["rows"][0]["reason"] is None and ok["rows"][0]["kind"] == "ap_open_item"
        from api.services import blast
        monkeypatch.setattr(blast, "purged", lambda s, t, r: True)
        gone = (await client.get(f"/api/v1/insights/exposure?version_id={vid}", headers=H)).json()["rows"][0]
        assert gone["amount"] is None and gone["by_currency"] == {} and gone["reason"] == "evidence_purged"
