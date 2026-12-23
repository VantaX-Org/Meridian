"""Wave 3 spine (docs/phase2/W3-process-spec.md section 19.1): STAGES resolve to callables with the build signature,
the tasks and beat entries are registered, the migrations chain 215 to 221, the settings validate. No Postgres."""
from __future__ import annotations

import importlib
import inspect
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
STAGE_NAMES = ["field_actions", "field_usage", "open_documents", "fix_after_create", "dormant", "value_behaviour"]


def test_stages_resolve_to_build_signature():
    from api.services.process_evidence import STAGES

    assert [n for n, _ in STAGES] == STAGE_NAMES
    for _, ref in STAGES:
        mod, fn = ref.split(":")
        sig = inspect.signature(getattr(importlib.import_module(mod), fn))
        assert list(sig.parameters) == ["con", "session", "run"], ref


def test_tasks_registered_and_disabled(monkeypatch):
    from api.config import settings
    from workers.celery_app import celery_app

    monkeypatch.setattr(settings, "process_evidence", False)  # the flag is checked before any database is opened

    names = {"workers.tasks.process_evidence.build_evidence", "workers.tasks.process_evidence.abort",
             "workers.tasks.process_evidence.schedule_tick", "workers.tasks.process_evidence.prune_evidence",
             "workers.tasks.blast.assess", "workers.tasks.blast.expire_merge_requests"}
    assert names <= set(celery_app.tasks)
    assert celery_app.tasks["workers.tasks.blast.expire_merge_requests"].run() == {"status": "disabled"}


def test_beat_entries():
    from workers.celery_app import celery_app
    import workers.scheduler  # noqa: F401  (fills beat_schedule)

    tasks = {e["task"] for e in celery_app.conf.beat_schedule.values()}
    assert {"workers.tasks.process_evidence.schedule_tick", "workers.tasks.process_evidence.prune_evidence",
            "workers.tasks.blast.expire_merge_requests"} <= tasks


def test_migrations_chain_215_to_221():
    for n in range(215, 222):
        (f,) = (ROOT / "db/migrations/versions").glob(f"{n}_*.py")
        src = f.read_text()
        assert re.search(rf'^revision: str = "{n}"', src, re.M), f
        assert re.search(rf'^down_revision: str \| None = "{n - 1}"', src, re.M), f
        assert "def downgrade" in src and (n == 221 or "_rls(" in src)


def test_models_match_migrations():
    from db.schema import Base

    for t in ("process_evidence_runs", "field_actions", "field_usage", "field_exclusion_proposals",
              "open_document_totals", "blast_assessments", "merge_requests", "dormant_candidates",
              "value_behaviour_profiles", "fix_after_create_patterns"):
        assert t in Base.metadata.tables, t
        assert not [c for c in Base.metadata.tables[t].columns if "username" in c.name or "user_name" in c.name]


def test_settings_validate_and_defaults():
    from api.config import Settings
    from api.services import automation_settings

    assert Settings(MERIDIAN_BLAST_GATE="Enforce").blast_gate == "enforce"
    with pytest.raises(ValueError):
        Settings(MERIDIAN_BLAST_GATE="maybe")
    with pytest.raises(ValueError):
        Settings(MERIDIAN_EVIDENCE_VALUES="all")
    with pytest.raises(ValueError):
        Settings(MERIDIAN_EVIDENCE_CDPOS_SCOPE="some")
    d = automation_settings.merged(None)
    assert d["process_evidence"]["schedule"] == "off" and d["blast"]["payment_window_days"] == 14
    assert automation_settings.merged({"blast": {"min_users": 5, "junk": 1}})["blast"] == {"payment_window_days": 14, "min_users": 5}


def test_extract_honours_evidence_caps():
    """The pre-read wide-table refusal and the per-table CDPOS cap are wired into the extraction loop."""
    from api.services.connectivity_manager import ConnectivityManager

    src = inspect.getsource(ConnectivityManager.extract)
    assert "refuse_wide(plans, counts)" in src and "plan.max_rows or base_max_rows" in src
    assert '"evidence": {"status": "not_read"' in src
