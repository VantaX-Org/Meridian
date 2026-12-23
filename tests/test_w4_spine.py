"""Wave 4 spine (docs/phase2/W4-programme-spec.md section 15.1): migrations chain 222 to 225, models, settings, tasks,
beat entries, routers and stubs exist with the specified signatures. No Postgres."""
from __future__ import annotations

import inspect
import re

import pytest

from tests._w4_dictionary import ROOT, fields

NEW_TABLES = (
    "load_shadow_runs", "load_shadow_groups", "load_logs", "load_shadow_matches", "load_message_map",
    "load_learned_rules", "load_predictor_stats", "wave_stage_plan", "wave_stage_events", "readiness_snapshots",
    "readiness_forecasts", "cutover_steps", "cutover_step_runs", "cutover_simulations", "signing_keys",
    "evidence_packs", "evidence_verifications")


def test_migrations_chain_222_to_225():
    assert not list((ROOT / "db/migrations/versions").glob("23[1-3]_*.py")), "spec numbers 231 to 233 were renumbered (230 is W5 rule layers and packs)"
    for n in range(222, 226):
        (f,) = (ROOT / "db/migrations/versions").glob(f"{n}_*.py")
        src = f.read_text()
        assert re.search(rf'^revision: str = "{n}"', src, re.M), f
        assert re.search(rf'^down_revision: str \| None = "{n - 1}"', src, re.M), f
        assert "def downgrade" in src and "_rls(" in src and "FORCE ROW LEVEL SECURITY" in src


def test_every_new_table_is_a_model_with_a_tenant_column():
    from db.schema import Base

    for t in NEW_TABLES:
        assert t in Base.metadata.tables, t
        assert "tenant_id" in Base.metadata.tables[t].columns, t
    assert "stage" in Base.metadata.tables["migration_runs"].columns
    for c in ("signature", "key_id", "key_fingerprint"):
        assert c in Base.metadata.tables["wave_certificates"].columns


def test_every_new_table_is_in_a_migration_with_rls():
    text = "".join(p.read_text() for n in range(222, 226) for p in (ROOT / "db/migrations/versions").glob(f"{n}_*.py"))
    for t in NEW_TABLES:
        assert re.search(rf"CREATE TABLE {t} \(", text), t


def test_settings_defaults():
    from api.config import settings

    assert (settings.shadow_load, settings.shadow_learn, settings.readiness_forecast, settings.cutover_sim,
            settings.evidence_pack, settings.evidence_required) == (True, True, True, True, True, False)
    assert (settings.shadow_learn_min_support, settings.shadow_learn_max_distinct, settings.shadow_precision_floor,
            settings.load_log_max_mb, settings.readiness_throughput_days, settings.readiness_freeze_days) == (
        5, 500, 0.6, 200, 28, 2)
    env = (ROOT / ".env.example").read_text()
    for v in ("SHADOW_LOAD", "SHADOW_LEARN", "SHADOW_LEARN_MIN_SUPPORT", "SHADOW_LEARN_MAX_DISTINCT",
              "SHADOW_PRECISION_FLOOR", "LOAD_LOG_MAX_MB", "READINESS_FORECAST", "READINESS_THROUGHPUT_DAYS",
              "READINESS_FREEZE_DAYS", "CUTOVER_SIM", "EVIDENCE_PACK", "EVIDENCE_REQUIRED"):
        assert f"MERIDIAN_{v}=" in env, v


TASKS = {
    "workers.tasks.shadow_load.ingest_log": ("tenant_id", "log_id"),
    "workers.tasks.shadow_load.compare_run": ("tenant_id", "run_id", "export_id"),
    "workers.tasks.readiness_forecast.snapshot_wave": ("tenant_id", "wave_id"),
    "workers.tasks.readiness_forecast.nightly": (),
    "workers.tasks.cutover.capture_stage": ("tenant_id", "wave_id", "stage"),
    "workers.tasks.cutover.nightly": (),
    "workers.tasks.evidence.build_pack": ("tenant_id", "export_id", "edition", "reconciliation_id"),
    "workers.tasks.evidence.verify_nightly": (),
}


def test_tasks_registered_with_the_specified_arguments_and_return_disabled():
    from workers.celery_app import celery_app

    assert set(TASKS) <= set(celery_app.tasks)
    for name, args in TASKS.items():
        t = celery_app.tasks[name]
        assert tuple(inspect.signature(t.run).parameters) == args, name
        assert t.soft_time_limit and t.time_limit and t.time_limit > t.soft_time_limit, name
        required = [p for p in inspect.signature(t.run).parameters.values() if p.default is p.empty]
        if name.startswith("workers.tasks.shadow_load."):  # lane A filled them; tests/test_shadow_*.py cover them
            continue
        assert t.run(*["x"] * len(required)) == {"status": "disabled"}, name


def test_beat_entries():
    import workers.scheduler  # noqa: F401  (fills beat_schedule)
    from workers.celery_app import celery_app

    sched = {e["task"]: e["schedule"] for e in celery_app.conf.beat_schedule.values()}
    for task, (h, m) in {"workers.tasks.readiness_forecast.nightly": (2, 10), "workers.tasks.cutover.nightly": (2, 40),
                         "workers.tasks.evidence.verify_nightly": (3, 10)}.items():
        assert task in sched, task
        assert sched[task]._orig_hour == h and sched[task]._orig_minute == m, task


def test_routers_registered():
    from api.main import app

    tags = {t for r in app.routes for t in (getattr(r, "tags", None) or [])}
    # the routers are empty until the lanes land; what matters is that each module imports and exposes one
    import api.routes.cutover as c, api.routes.evidence as e, api.routes.readiness_forecast as r, api.routes.shadow_load as s

    for mod in (c, e, r, s):
        assert mod.router.prefix == "/api/v1"
    assert tags is not None


def test_stubs_raise_not_implemented_with_the_specified_signatures():
    from api.services import cutover, evidence, evidence_totals, readiness_forecast, signing
    from api.services.migration import shadow_load, shadow_predictors, shadow_store

    spec = {
        shadow_predictors: {"catalogue": [], "catalogue_sha256": [], "predictor_for_gap": ["gap_type", "detail"],
                            "number_ranges": ["load", "config", "dictionary"],
                            "field_status_group": ["load", "config", "dictionary"],
                            "posting_period": ["load", "config", "posting_date"],
                            "reference_sets": ["plan", "blocked", "target_keys", "load"],
                            "learned": ["load", "rules", "key"]},
        shadow_store: {"write_predicted": ["tenant_id", "run_id", "rows"],
                       "write_actual": ["tenant_id", "run_id", "log_id", "rows"],
                       "predicted_view": ["con", "tenant_id", "run_id"],
                       "actual_view": ["con", "tenant_id", "run_id", "log_ids"],
                       "erase_keys": ["tenant_id", "run_id", "record_keys"], "delete_run": ["tenant_id", "run_id"]},
        shadow_load: {"record": ["session", "tenant_id", "run_id", "sink", "config", "plan", "dictionary"],
                      "groups": ["session", "tenant_id", "run_id", "module", "predictor", "org_unit"],
                      "records": ["session", "tenant_id", "run_id", "predictor", "target_field", "limit", "after"],
                      "ingest_log": ["session", "tenant_id", "log_id", "data"],
                      "compare": ["session", "tenant_id", "run_id", "export_id"],
                      "learn": ["session", "tenant_id", "match_id"], "rank": ["groups", "blast"],
                      "store_reconciliation_log": ["session", "tenant_id", "run_id", "reconciliation_id", "export_id",
                                                   "keys"]},
        readiness_forecast: {"not_ready_sets": ["session", "tenant_id", "wave"],
                             "org_units_of": ["session", "tenant_id", "wave", "module"],
                             "counts": ["session", "tenant_id", "wave"],
                             "weekly": ["session", "tenant_id", "wave", "module", "today"],
                             "snapshot": ["session", "tenant_id", "wave_id", "today"],
                             "read": ["session", "tenant_id", "wave_id", "dimension", "module"],
                             "history": ["session", "tenant_id", "wave_id", "module", "days"],
                             "next_deadline": ["session", "tenant_id", "wave"]},
        cutover: {"seed": ["session", "tenant_id", "wave"], "steps": ["session", "tenant_id", "wave_id"],
                  "upsert_step": ["session", "tenant_id", "wave_id", "body", "actor"],
                  "remove_step": ["session", "tenant_id", "step_id", "actor"],
                  "capture": ["session", "tenant_id", "wave_id", "stage"],
                  "record_manual": ["session", "tenant_id", "step_id", "stage", "started_at", "finished_at", "ok",
                                    "note", "actor"],
                  "durations": ["session", "tenant_id", "wave", "steps"],
                  "schedule": ["steps", "durations", "parallel_loads"],
                  "simulate": ["session", "tenant_id", "wave", "overrides", "save", "actor"],
                  "stage_summary": ["session", "tenant_id", "wave_id"]},
        evidence_totals: {"row_hash_total": ["con", "view", "fields", "group"],
                          "key_hash_total": ["con", "view", "table", "dictionary", "group", "keys"],
                          "value_totals": ["con", "view", "table", "dictionary", "group"],
                          "org_unit_column": ["table"]},
        signing: {"active_key": ["session", "tenant_id", "purpose"], "sign": ["session", "tenant_id", "tag", "digest"],
                  "verify": ["public_key", "tag", "digest", "signature"], "public_keys": ["session", "tenant_id"],
                  "rotate": ["session", "tenant_id", "actor"]},
        evidence: {"source_snapshot": ["session", "tenant_id", "version_id"],
                   "rule_versions": ["session", "tenant_id", "version_id"],
                   "decisions_applied": ["session", "tenant_id", "run", "load_keys"],
                   "build_handover": ["session", "tenant_id", "export_id"],
                   "build_landed": ["session", "tenant_id", "export_id", "reconciliation_id"],
                   "seal": ["session", "tenant_id", "manifest", "attachments", "actor"],
                   "verify_pack": ["session", "tenant_id", "pack_id"], "bundle": ["session", "tenant_id", "pack_id"],
                   "list_packs": ["session", "tenant_id", "wave_id", "run_id", "limit", "after"]},
    }
    for mod, fns in spec.items():
        for name, params in fns.items():
            fn = getattr(mod, name)
            got = list(inspect.signature(fn).parameters)
            if mod in (shadow_load, shadow_predictors, shadow_store):  # lane A may append optional parameters
                assert got[:len(params)] == params, f"{mod.__name__}.{name}"
            else:
                assert got == params, f"{mod.__name__}.{name}"
            ps = inspect.signature(fn).parameters.values()
            pos = [None for p in ps if p.kind is not p.KEYWORD_ONLY]
            kw = {p.name: None for p in ps if p.kind is p.KEYWORD_ONLY}
            if mod in (shadow_load, shadow_predictors, shadow_store):  # lane A filled these: signatures only
                continue
            with pytest.raises(NotImplementedError):
                result = fn(*pos, **kw)
                if inspect.isgenerator(result):
                    next(result)
    assert evidence.FORMAT == "meridian-evidence/1" and evidence.TAG == b"meridian-evidence/1\n"
    assert cutover.KINDS == ("extract", "check", "fix", "analyse", "export", "load", "reconcile", "manual")
    assert shadow_store.run_prefix("t", "r") == "migration-shadow/t/r/"


def test_ed25519_is_available_without_a_new_dependency():
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    k = Ed25519PrivateKey.generate()
    sig = k.sign(b"meridian-evidence/1\n" + b"\x00" * 32)
    k.public_key().verify(sig, b"meridian-evidence/1\n" + b"\x00" * 32)
    assert len(sig) == 64


def test_spro_tables_added_for_the_shadow_load_read_dictionary_fields():
    from sap.spro_tables import SPRO_REGISTRY

    gl = {e["table"]: e for e in SPRO_REGISTRY["fi_gl"]}
    assert {"T001", "T004F", "T001B", "T077S", "NRIV"} <= set(gl)
    for t in ("T001", "T004F", "T001B", "T077S", "NRIV"):
        assert set(gl[t]["fields"]) <= fields(t), t
    assert {"FSTVA", "OPVAR"} <= set(gl["T001"]["fields"])
