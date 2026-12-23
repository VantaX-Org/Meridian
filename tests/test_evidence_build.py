"""Process evidence service and build task without a database (docs/phase2/W3-process-spec.md sections 5.5, 14)."""
from contextlib import contextmanager
from datetime import date, timedelta

import pytest

from api.services import process_evidence as pe
from sap.ddic import get_dictionary

ECC = get_dictionary("ecc6")


def test_stale_means_no_run_or_old_evidence():
    today = date.today()
    assert pe.is_stale(None, 7)
    assert not pe.is_stale({"evidence_date": today - timedelta(days=7)}, 7)
    assert pe.is_stale({"evidence_date": today - timedelta(days=8)}, 7)
    assert pe.is_stale({"evidence_date": None}, 7)
    assert pe.age_days({"evidence_date": (today - timedelta(days=3)).isoformat()}) == 3


def test_tabkey_split_by_ddic_key_lengths():
    # EKPO keys: EBELN(10) EBELP(5), TABKEY is the client first
    assert pe.tabkey_split("EKPO", "1004500000001" + "00010", ECC) == {"EBELN": "4500000001", "EBELP": "00010"}
    assert pe.tabkey_split("EKKO", "100" + "4500000001", ECC) == {"EBELN": "4500000001"}
    # SAP drops the trailing blanks of the last field
    assert pe.tabkey_split("KNB1", "1000000100001" + "1000", ECC) == {"KUNNR": "0000100001", "BUKRS": "1000"}
    assert pe.tabkey_split("KNB1", "1000000100001", ECC) == {"KUNNR": "0000100001", "BUKRS": ""}
    assert pe.tabkey_split("EKPO", "100" + "4500000001" + "00010" + "EXTRA", ECC) is None      # longer than its keys
    assert pe.tabkey_split("NOSUCH", "100x", ECC) is None
    assert pe.tabkey_split("EKPO", "x", None) is None
    assert pe.tabkey_split("MARD", "x" * 70, ECC) is None                                        # keys over 70 characters


def test_final_status_and_coverage_fold():
    from workers.tasks.process_evidence import final_status, fold_coverage
    from sap.extraction_plan import evidence_module_names

    mods = evidence_module_names(["accounts_receivable", "mm_purchasing", "material_master"])
    entries = [
        {"table": "BSID", "status": "live", "rows": 10, "complete": True, "purpose": "data"},
        {"table": "EKKO", "status": "live", "rows": 5, "complete": True, "window": "AEDAT >= '20241223'"},
        {"table": "CDHDR", "status": "live", "rows": 7, "complete": True},
        {"table": "CDPOS", "status": "live", "rows": 20, "complete": False,
         "evidence": {"status": "partial", "reason": "cap"}},
        {"table": "MBEW", "status": "not_read", "evidence": {"status": "not_read", "reason": "too wide"}},
        {"table": "MARD", "status": "failed"},
        {"table": "CDHDR:delta", "status": "delta", "purpose": "delta"},
    ]
    cov = fold_coverage(mods, "ecc", ECC, entries)
    assert cov["BSID"]["status"] == "ok" and cov["BSID"]["rows"] == 10
    assert cov["BSIK"]["status"] == "not_licensed" and cov["AUFK"]["status"] == "not_licensed"
    assert cov["CDPOS"] == {"status": "partial", "rows": 20, "reason": "cap"}
    assert cov["MBEW"] == {"status": "not_read", "reason": "too wide", "rows": 0}
    assert cov["MARD"]["status"] == "not_read" and "could not be read" in cov["MARD"]["reason"]
    assert cov["EKKO"]["from"].startswith("AEDAT")
    assert "CDHDR:delta" not in cov
    assert final_status({"A": {"status": "ok"}, "B": {"status": "not_licensed"}}, {"s": {"status": "ok"}}) == "done"
    assert final_status({"A": {"status": "partial"}}, {}) == "partial"
    assert final_status({"A": {"status": "ok"}}, {"s": {"status": "failed"}}) == "partial"


def test_s4_open_item_refusal_is_not_read_with_no_amount_note():
    from workers.tasks.process_evidence import fold_coverage
    from sap.extraction_plan import evidence_module_names

    mods = evidence_module_names(None, "s4hana_onprem")
    cov = fold_coverage(mods, "s4hana_onprem", get_dictionary("s4hana"), [{"table": "BSIK", "status": "failed"}])
    assert cov["BSIK"]["status"] == "not_read" and "no open amount" in cov["BSIK"]["reason"]
    assert "VBUK" not in cov and "VBUP" not in cov


class _Session:
    @contextmanager
    def begin_nested(self):
        yield


def test_build_runs_stages_and_survives_one_failure(monkeypatch):
    import workers.tasks.process_evidence as t

    calls = []

    def ok(con, session, run):
        calls.append("ok")
        return {"rows": 3}

    def boom(con, session, run):
        raise RuntimeError("SELECT secret FROM x WHERE v = 'leak'")

    def skipped(con, session, run):
        return {"skipped": "table not read"}

    fns = {"m:ok": ok, "m:boom": boom, "m:skipped": skipped}

    @contextmanager
    def no_engine():
        yield None
    monkeypatch.setattr("api.services.columnar.connect", no_engine)
    monkeypatch.setattr(t, "resolve_stage", lambda ref: fns[ref])
    out = t.run_stages(_Session(), {"id": "r"}, (("a", "m:ok"), ("b", "m:boom"), ("c", "m:skipped"), ("d", "m:ok")))
    assert [out[k]["status"] for k in "abcd"] == ["ok", "failed", "skipped", "ok"]
    assert out["a"]["rows"] == 3 and out["c"]["reason"] == "table not read"
    assert "leak" not in str(out), "exception text is logged, never stored"
    assert calls == ["ok", "ok"]
    assert t.final_status({}, out) == "partial"


def test_tasks_return_disabled_when_the_feature_is_off(monkeypatch):
    from api.config import settings
    from workers.celery_app import celery_app

    monkeypatch.setattr(settings, "process_evidence", False)
    for name, args in (("build_evidence", ("t", "s", "r", "v", "tok")), ("abort", ("t", "s", "r", "tok")),
                       ("schedule_tick", ()), ("prune_evidence", ())):
        monkeypatch.setattr("workers.tasks.run_process_discovery.release_lock", lambda *a: None)
        assert celery_app.tasks[f"workers.tasks.process_evidence.{name}"].run(*args) == {"status": "disabled"}
    from api.services.process_evidence import EvidenceDisabled
    assert EvidenceDisabled().status == 503


def test_probe_reports_the_cdpos_ratio_and_a_refused_open_item_read():
    import pandas as pd

    from api.services.process_evidence import probe

    class Fake:
        def __init__(self):
            self.t = 0.0

        def read_table_full(self, table, fields, keys, where=None, max_rows=0):
            if table == "CDHDR":
                return pd.DataFrame({"OBJECTCLAS": ["DEBI", "DEBI"], "OBJECTID": ["1", "2"], "CHANGENR": ["a", "b"]})
            self.t += 5.0 if "VALUE_OLD" in fields else 1.0       # the two-group read costs five times as much
            return pd.DataFrame({f: ["x"] for f in fields})

        def count_rows(self, tables):
            return {"BSIK": 60_000_000, "BSID": 1000}

        def read_table(self, table, fields, where=None, max_rows=0):
            if table == "BSIK":
                raise RuntimeError("TABLE_NOT_AVAILABLE")
            return pd.DataFrame({f: ["x"] for f in fields})

    f = Fake()
    r = probe.probe_cdpos(f, ECC, "20261201", "20261202", clock=lambda: f.t)
    assert r["without_values"]["seconds"] == 1.0 and r["with_values"]["seconds"] == 5.0 and r["ratio"] == 5.0
    assert "mapped" in r["recommendation"] and r["class"] == "DEBI" and r["objects"] == 2
    o = probe.probe_open_items(f, get_dictionary("s4hana"), "s4hana_onprem")
    assert o["tables"]["BSIK"]["readable"] is False and "TABLE_NOT_AVAILABLE" in o["tables"]["BSIK"]["refused"]
    assert o["tables"]["BSIK"]["over_cell_limit"] is True and o["tables"]["BSID"]["readable"] is True
    rep = probe.plan_report(ECC, "ecc", today=date(2026, 12, 23))
    assert rep["tables"]["CDPOS"]["max_rows"] and rep["tables"]["BSIK"]["paged"] and not rep["gaps"]
    assert probe.main(["plan", "--system-type", "ecc"]) == 0
