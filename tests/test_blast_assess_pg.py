"""Lane C: assessments over stored open_document_totals (real database, lane A's evidence functions faked)."""
from __future__ import annotations

import os
from datetime import date, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from api.services import blast
from tests import blast_seed as bs
from tests import workflow_seed as seed

pytestmark = pytest.mark.skipif(not os.getenv("MERIDIAN_TEST_DB_URL"), reason="requires MERIDIAN_TEST_DB_URL")


@pytest.fixture
def world(monkeypatch):
    eng = seed.engine()
    w = seed.seed_tenant(eng)
    ev = bs.evidence(eng, w)
    bs.fake_evidence(monkeypatch, ev, w["tid"])
    yield eng, w, ev
    bs.cleanup(eng, w)
    eng.dispose()


def _assess(eng, w, ev, changes, kind="fix_batch", sid="s1", sha="h1"):
    with Session(eng) as s:
        s.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": w["tid"]})
        a = blast.assess(s, w["tid"], kind, sid, [{**c, "system_id": ev["system_id"]} for c in changes], content_sha256=sha)
        s.commit()
        return a


def _merge(domain="accounts_payable"):
    return [{"module": domain, "record_key": "V1", "role": "survivor"}, {"module": domain, "record_key": "V2", "role": "merged"}]


def test_vendor_merge_with_open_payables_needs_second_approver(world):
    eng, w, ev = world
    bs.totals(eng, w, ev, "vendor", "ap_open_item", "V2", docs=3, by_currency={"ZAR": 70.0})
    a = _assess(eng, w, ev, _merge(), "merge", "m1")
    assert a["level"] == "second_approver" and [r["code"] for r in a["risks"]] == ["merge_open_documents"]
    assert a["risks"][0]["documents"] == 3 and a["risks"][0]["by_currency"] == {"ZAR": 70.0}
    assert a["kinds"]["ap_open_item"]["documents"] == 3 and a["kinds"]["ap_open_item"]["by_currency"] == {"ZAR": 70.0}
    with Session(eng) as s:
        s.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": w["tid"]})
        assert blast.latest(s, w["tid"], "merge", "m1")["id"] == a["id"]


def _bank(eng, w, ev, due, blocked=0):
    bs.totals(eng, w, ev, "vendor", "ap_open_item", "V1", next_due=due, flags={"payment_blocked": blocked})
    return _assess(eng, w, ev, [{"module": "accounts_payable", "record_key": "LIFNR=V1|BANKS=ZA|BANKL=1",
                                 "field": "LFBK.BANKN", "old_value": "1", "new_value": "2"}])


@pytest.mark.parametrize("delta,level", [(3, "second_approver"), (-5, "second_approver"), (60, "info"), (None, "info")])
def test_bank_change_before_payment(world, delta, level):
    eng, w, ev = world
    due = date.today() + timedelta(days=delta) if delta is not None else None  # None: every item payment blocked
    assert _bank(eng, w, ev, due, blocked=1 if delta is None else 0)["level"] == level


def test_block_flag_with_open_order(world):
    eng, w, ev = world
    bs.totals(eng, w, ev, "customer", "so_open_item", "C1", org="VKORG=1000", docs=2)
    ch = {"module": "sd_customer_master", "record_key": "KUNNR=C1", "field": "KNA1.AUFSD", "old_value": "", "new_value": "01"}
    assert _assess(eng, w, ev, [ch])["level"] == "second_approver"
    assert _assess(eng, w, ev, [{**ch, "new_value": ""}], sha="h2")["level"] == "info"


def test_payment_terms_is_info_only(world):
    eng, w, ev = world
    bs.totals(eng, w, ev, "vendor", "ap_open_item", "V1")
    a = _assess(eng, w, ev, [{"module": "accounts_payable", "record_key": "LIFNR=V1|BUKRS=1000", "field": "LFB1.ZTERM",
                              "old_value": "A", "new_value": "B"}])
    assert a["level"] == "info" and [r["code"] for r in a["risks"]] == ["payment_terms_open_items"]


def test_no_evidence_or_stale_is_unknown(world, monkeypatch):
    eng, w, ev = world
    ch = [{"module": "accounts_payable", "record_key": "LIFNR=V1", "field": "LFBK.BANKN", "old_value": "1", "new_value": "2"}]
    bs.fake_evidence(monkeypatch, ev, w["tid"], stale=True)
    a = _assess(eng, w, ev, ch)
    assert a["level"] == "unknown" and blast.needs_second_approver(a, "enforce") and not blast.needs_second_approver(a, "warn")
    bs.fake_evidence(monkeypatch, ev, w["tid"], present=False)
    a = _assess(eng, w, ev, _merge(), "merge", "m2")
    assert a["level"] == "unknown" and a["evidence"] is None and blast.needs_second_approver(a, "enforce")
    # a field in no rule: unknown, and no second approver even under enforce
    other = [{"module": "accounts_payable", "record_key": "LIFNR=V1", "field": "LFA1.NAME1", "old_value": "a", "new_value": "b"}]
    a = _assess(eng, w, ev, other, sha="h3")
    assert a["level"] == "unknown" and not blast.needs_second_approver(a, "enforce")
