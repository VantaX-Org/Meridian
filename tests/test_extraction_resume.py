"""Resumable downloads: the per-table checkpoint, the resume skip and the reaper's retention window.
Synthetic ids only."""
from __future__ import annotations

import contextlib
import io
from unittest.mock import MagicMock

import pandas as pd

from api.services import jobs
from tests.test_jobs import redis  # noqa: F401  (fixture)
from tests.test_run_lifecycle import _aged, _Session
from workers import scheduler
from workers.tasks import run_extraction as rx


def _parquet(df: pd.DataFrame) -> bytes:
    buf = io.BytesIO()
    df.to_parquet(buf)
    return buf.getvalue()


def _harness(monkeypatch, prior: dict, skipped: list, stored: dict):
    """Run _extract with no database or SAP: a fake manager stores MARA and MAKT through the sink unless asked to
    skip them, as ConnectivityManager.extract does."""
    from api.services import connectivity_manager, source_design, storage, suppression

    session = MagicMock()
    session.execute.return_value.fetchone.return_value = None
    monkeypatch.setattr(rx, "get_sync_engine", lambda: object())
    monkeypatch.setattr(rx, "tenant_session", lambda e, t: contextlib.nullcontext(session))
    monkeypatch.setattr(rx, "wait_for_config", lambda *a, **k: "loaded")
    monkeypatch.setattr(rx, "_mark_modules", lambda *a, **k: None)
    monkeypatch.setattr(rx, "_store_profiles", lambda *a, **k: None)
    monkeypatch.setattr(rx, "_profile", lambda t, *a, **k: (t, {}, []))
    monkeypatch.setattr(rx, "_touch_system_lock", lambda *a, **k: None)
    monkeypatch.setattr("api.services.task_progress.publish_progress", lambda *a, **k: None)
    monkeypatch.setattr(storage, "upload_file", lambda b, o, d, *a, **k: stored.__setitem__(o, d))
    monkeypatch.setattr(storage, "object_size", lambda b, o: len(stored[o]) if o in stored else None)
    monkeypatch.setattr(storage, "download_file", lambda b, o: stored[o])
    monkeypatch.setattr("sap.rfc.require_memory", lambda *a, **k: None)
    monkeypatch.setattr(suppression, "filter_frame", lambda t, df: (df, 0))
    monkeypatch.setattr(suppression, "record_dropped", lambda *a, **k: None)
    monkeypatch.setattr(source_design, "dictionary_for", lambda *a, **k: None)
    record = dict(prior)
    monkeypatch.setattr(rx.jobs, "get_job", lambda *a, **k: dict(record) if record else None)
    monkeypatch.setattr(rx.jobs, "start_job", lambda *a, **k: record.update(k))
    monkeypatch.setattr(rx.jobs, "update_job", lambda *a, **k: record.update(k))
    monkeypatch.setattr(rx.jobs, "finish_job", lambda *a, **k: record.update(k, status="completed"))

    class FakeManager:
        def __init__(self, *a, **k):
            pass

        def extract(self, system_id, modules, scope=None, progress=None, sink=None, delta=None, skip=None):
            skipped.append(dict(skip or {}))
            coverage = []
            for table, rows in (("MARA", 3), ("MAKT", 2)):
                cov = {"table": table, "status": "live", "modules": ["material_master"], "purpose": "data",
                       "rows": rows}
                if skip and table in skip:
                    coverage.append({**skip[table], "table": table, "resumed": True})
                    continue
                sink(table, pd.DataFrame({f"{table}.MATNR": [str(i) for i in range(rows)]}), cov)
                coverage.append(cov)
            return {}, coverage
    monkeypatch.setattr(connectivity_manager, "ConnectivityManager", FakeManager)
    return record


def _run(version_id="ver-1"):
    return rx._extract(MagicMock(), "tenant", "sys", ["material_master"], False, "data", None, False, "lbl",
                       version_id, False, None)


def test_each_stored_table_is_checkpointed_with_rows_and_path(monkeypatch):
    stored: dict = {}
    record = _harness(monkeypatch, {}, [], stored)
    out = _run()
    assert out["status"] == "success"
    cp = record["checkpoint"]
    assert set(cp) == {"MARA", "MAKT"}
    assert cp["MARA"]["rows"] == 3 and cp["MAKT"]["rows"] == 2
    assert cp["MARA"]["path"] in stored and cp["MARA"]["path"].startswith("staging/tenant/ver-1/")
    assert cp["MARA"]["entry"]["status"] == "live"


def test_resume_skips_tables_with_staged_parquet_and_counts_them(monkeypatch):
    stored: dict = {}
    mara = "staging/tenant/ver-1/MARA.parquet"
    stored[mara] = _parquet(pd.DataFrame({"MARA.MATNR": ["1", "2", "3"]}))
    prior = {"status": "queued", "version_id": "ver-1",
             "checkpoint": {"MARA": {"rows": 3, "path": mara, "entry": {"table": "MARA", "status": "live",
                                                                     "purpose": "data", "rows": 3}},
                            # its parquet is gone (purged): read again
                            "MAKT": {"rows": 2, "path": "staging/tenant/ver-1/MAKT.parquet",
                                     "entry": {"table": "MAKT", "status": "live", "purpose": "data", "rows": 2}}}}
    skipped: list = []
    record = _harness(monkeypatch, prior, skipped, stored)
    out = _run()
    assert out["status"] == "success"
    assert list(skipped[0]) == ["MARA"], "only a table whose parquet is still stored is skipped"
    assert "staging/tenant/ver-1/MAKT.parquet" in stored, "MAKT was read and stored again"
    assert record["checkpoint"]["MARA"]["rows"] == 3 and record["checkpoint"]["MAKT"]["rows"] == 2


def test_a_job_without_a_checkpoint_reads_everything(monkeypatch):
    skipped: list = []
    _harness(monkeypatch, {"status": "queued", "version_id": "ver-1"}, skipped, {})
    _run()
    assert skipped == [{}]


def test_staged_tables_reads_again_when_storage_is_unreadable(monkeypatch):
    def down(b, o):
        raise RuntimeError("storage down")
    monkeypatch.setattr("api.services.storage.object_size", down)
    cp = {"MARA": {"rows": 1, "path": "p", "entry": {"table": "MARA"}}}
    assert rx.staged_tables(cp, "bucket") == {}
    monkeypatch.setattr("api.services.storage.object_size", lambda b, o: 10)
    assert rx.staged_tables(cp, "bucket") == {"MARA": {"table": "MARA"}}
    assert rx.staged_tables({"MAKT": {"rows": 1}}, "bucket") == {}, "an entry without a path is never trusted"


# ── reaper retention ─────────────────────────────────────────────────────────

def _failed(monkeypatch, job_id, version_id, age):
    with monkeypatch.context() as m:
        _aged(m, age)
        jobs.start_job("t1", job_id, "extraction", "Download", system_id="s1", version_id=version_id)
        jobs.finish_job("t1", job_id, "failed", error="boom")


def test_reaper_purges_failed_downloads_only_after_the_retention_window(redis, monkeypatch):  # noqa: F811
    deleted = []
    monkeypatch.setattr(rx, "delete_staging", lambda *a: deleted.append(a))
    monkeypatch.setattr(rx, "_release_system_lock", lambda *a: None)
    _failed(monkeypatch, "dl-old", "v-old", scheduler.RESUME_RETENTION_SECONDS + 60)
    _failed(monkeypatch, "dl-new", "v-new", 60)
    _failed(monkeypatch, "dl-reg", "v-reg", scheduler.RESUME_RETENTION_SECONDS + 60)
    scheduler._reap_tenant(_Session(registered={"v-reg"}), "t1", set())
    assert deleted == [("t1", "v-old")], "a fresh failure keeps its parquet; a registered version is never purged"


def test_an_sf_delta_resumes_by_set_and_keeps_its_change_counts(monkeypatch):
    """An SF delta skips the sets an earlier attempt stored (their entries keep the watermark) and logs their change
    counts from the checkpoint, since their row hashes are already this version's. An ABAP delta never resumes."""
    from api.services import delta_extraction
    stored: dict = {}
    mara = "staging/tenant/ver-1/MARA.parquet"
    stored[mara] = _parquet(pd.DataFrame({"MARA.MATNR": ["1", "2", "3"]}))
    counted = {"table": "MARA", "mode": "change_date", "rows_read": 1, "rows_total": 3, "inserted": 1, "updated": 0,
               "deleted": 0, "unchanged": 2, "duration_s": None, "method": "hash"}
    prior = {"status": "queued", "version_id": "ver-1",
             "checkpoint": {"MARA": {"rows": 3, "path": mara, "change": counted,
                                     "entry": {"table": "MARA", "status": "live", "purpose": "data", "rows": 3,
                                               "watermark": "2026-01-01T00:00:00"}}}}
    logged: list = []
    monkeypatch.setattr(delta_extraction, "record_changes", lambda s, t, v, changes: logged.extend(changes))
    skipped: list = []
    record = _harness(monkeypatch, prior, skipped, stored)
    rx._extract(MagicMock(), "tenant", "sys", ["employee_central"], False, "data", None, False, "lbl", "ver-1", True,
                None)
    assert list(skipped[0]) == ["MARA"] and skipped[0]["MARA"]["watermark"] == "2026-01-01T00:00:00"
    mara_change = next(c for c in logged if c.table == "MARA")
    assert (mara_change.inserted, mara_change.unchanged) == (1, 2)
    assert record["checkpoint"]["MARA"]["change"] == counted and "change" in record["checkpoint"]["MAKT"]

    skipped.clear()
    _harness(monkeypatch, prior, skipped, stored)
    rx._extract(MagicMock(), "tenant", "sys", ["material_master"], False, "data", None, False, "lbl", "ver-1", True,
                None)
    assert skipped == [{}]
