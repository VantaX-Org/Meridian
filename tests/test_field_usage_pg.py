"""The field usage map, exclusion proposals and their sign-off against Postgres (MERIDIAN_TEST_DB_URL)."""
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pandas as pd
import pytest
from sqlalchemy import text

from api.services import field_lineage as fl
from api.services import field_usage as fu
from tests import w3b_support as w
from tests.w3b_support import PG, owner  # noqa: F401

pytestmark = PG

FIELDS = [("MATKL", 0), ("MEINS", 2), ("BISMT", 0), ("MTART", 0), ("SPART", 0), ("MATNR", 0), ("PRDHA", 0)]


def _lineage(module, st, dic, *a, **k):
    return {"tables": [{"table": "MARA", "fields": [{"field": f, "rule_count": n} for f, n in FIELDS]}]}


def _seed(owner, monkeypatch, *, frm="2025-01-01", day="2026-02-01", coverage=None):
    t, s = w.tenant_system(owner)
    ses = w.session_for(owner, t)
    run = w.evidence_run(ses, t, s, frm=frm, day=day, coverage=coverage)
    w.action_row(ses, t, s, run, "MARA", "MATKL", events=3, objs=2, users=2, l5="P2P-A")
    w.action_row(ses, t, s, run, "MARA", "MEINS", tcode="MM01", events=2, objs=2, users=1, l5="P2P-A")
    w.action_row(ses, t, s, run, "MARA", "KEY", action="create", tcode="MM01", events=2, objs=2, users=1)
    monkeypatch.setattr(fl, "field_lineage", _lineage)
    monkeypatch.setattr("sap.extraction_registry.SYSTEM_EXTRACTIONS", {"ecc": {"material_master": []}})
    w.no_model(monkeypatch)
    master = pd.DataFrame({"MATNR": ["1", "2", "3"], "MATKL": ["A", "B", ""], "MEINS": ["ST", "ST", "ST"], "BISMT": ["", "", ""],
                           "MTART": ["FERT", "FERT", "FERT"], "PRDHA": ["", "", ""]})  # SPART has no column
    ev = w.Evidence(monkeypatch, [], [], master={"MARA": master})
    fu.build(ev.con, ses, {"id": run, "system_id": s, "tenant_id": t, "changedoc_from": ses.execute(text("SELECT changedoc_from FROM process_evidence_runs WHERE id = CAST(:r AS uuid)"), {"r": run}).scalar(),
                           "coverage": coverage if coverage is not None else {"CDHDR": {"status": "ok"}, "CDPOS": {"status": "ok"}}})
    ses.commit()
    return t, s, run, ses


def test_states(owner, monkeypatch):
    t, s, run, ses = _seed(owner, monkeypatch)
    try:
        got = {r["field"]: r["state"] for r in fu.usage(ses, t, s, "material_master", limit=50)["items"]}
        assert got == {"MATKL": "written_not_read", "MEINS": "used", "BISMT": "unused", "MTART": "filled_never_changed",
                       "SPART": "unknown", "MATNR": "filled_never_changed", "PRDHA": "unused"}
        one = fu.field(ses, t, s, "MARA", "MATKL")
        assert one["write_events"] == 3 and one["filled_rows"] == 2 and one["total_rows"] == 3 and one["fill_rate"] == pytest.approx(0.6667, abs=1e-4)
        assert one["writers"][0]["tcode"] == "MM02" and one["actions"][0]["events"] == 3 and one["exclusion"] is None
        page = fu.usage(ses, t, s, "material_master", state="unused", limit=1)
        assert len(page["items"]) == 1 and page["next"] and page["counts"]["unused"] == 2
    finally:
        ses.close()


def test_exclusion_needs_window_and_coverage(owner, monkeypatch):
    monkeypatch.setattr(fu, "_hard_fields", lambda: frozenset({"MARA.PRDHA"}))
    t, s, run, ses = _seed(owner, monkeypatch, frm="2025-12-01")  # two months of change documents
    try:
        assert "shorter" in fu.propose_exclusions(ses, t, s)["skipped_reason"]
        ses.execute(text("UPDATE process_evidence_runs SET changedoc_from = '2025-01-01' WHERE id = CAST(:r AS uuid)"), {"r": run})
        ses.execute(text("UPDATE process_evidence_runs SET coverage = '{\"CDHDR\": {\"status\": \"ok\"}, \"CDPOS\": {\"status\": \"partial\"}}' WHERE id = CAST(:r AS uuid)"), {"r": run})
        assert "in part" in fu.propose_exclusions(ses, t, s)["skipped_reason"]
        ses.execute(text("UPDATE process_evidence_runs SET coverage = '{\"CDHDR\": {\"status\": \"ok\"}, \"CDPOS\": {\"status\": \"ok\"}}' WHERE id = CAST(:r AS uuid)"), {"r": run})
        out = fu.propose_exclusions(ses, t, s)
        assert out["proposed"] == 2 and out["skipped_reason"] is None
        got = {(r["field"], r["reason"]) for r in fu.exclusions(ses, t, s)}
        assert got == {("BISMT", "never_filled"), ("MTART", "never_changed_one_value")}  # no key field, no hard constraint
        assert fu.propose_exclusions(ses, t, s)["refreshed"] == 2
    finally:
        ses.close()


def test_exclusion_sign_off_by_owner_with_note(owner, monkeypatch):
    t, s, run, ses = _seed(owner, monkeypatch)
    try:
        fu.propose_exclusions(ses, t, s)
        ids = [r["id"] for r in fu.exclusions(ses, t, s)]
        boss, other = uuid.uuid4(), uuid.uuid4()
        ses.execute(text("UPDATE field_exclusion_proposals SET owner_user_id = CAST(:o AS uuid) WHERE tenant_id = CAST(:t AS uuid)"),
                    {"o": str(boss), "t": t})
        with pytest.raises(PermissionError):
            fu.decide_exclusion(ses, t, ids, "approve", "never used", SimpleNamespace(id=str(other), label="o@x"))
        with pytest.raises(ValueError):
            fu.decide_exclusion(ses, t, ids, "approve", "  ", SimpleNamespace(id=str(boss), label="b@x"))
        assert fu.excluded(ses, t, s) == set()
        out = fu.decide_exclusion(ses, t, ids[:1], "approve", "never used", SimpleNamespace(id=str(boss), label="b@x"))
        assert out["updated"] == 1 and len(fu.excluded(ses, t, s)) == 1
        again = fu.decide_exclusion(ses, t, ids[:1], "reject", "", SimpleNamespace(id=str(boss), label="b@x"))
        assert again["updated"] == 0 and again["skipped"][0]["id"] == ids[0]
        name = next(iter(fu.excluded(ses, t, s)))
        assert fu.usage_map(ses, t, s)[name]["excluded"] is True
    finally:
        ses.close()


def test_field_lineage_carries_usage(owner, monkeypatch):
    t, s, run, ses = _seed(owner, monkeypatch)
    try:
        um = fu.usage_map(ses, t, s)
        assert um["MARA.MEINS"]["state"] == "used" and um["MARA.MEINS"]["write_events"] == 2
        monkeypatch.undo()
        out = fl.field_lineage("material_master", "ecc", __import__("sap.ddic").ddic.dictionary_for_system("ecc"), {}, usage=um)
        meins = next(f for tb in out["tables"] for f in tb["fields"] if tb["table"] == "MARA" and f["field"] == "MEINS")
        assert meins["usage"]["state"] == "used"
        empty = fu.usage_map(ses, str(uuid.uuid4()), str(uuid.uuid4()))
        assert empty is None
    finally:
        ses.close()
