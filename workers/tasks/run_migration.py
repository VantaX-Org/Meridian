"""Celery task: transfer-readiness gap analysis (source → target).

Deterministic, no LLM. Reads the source system's data from an analysis
version (live extraction bundle or upload) at record grain, and gap-analyses
every mapped field against the target: a connected target system's own live
DDIC and configuration, or — before the target exists — the SAP S/4HANA
standard dictionary (check-table values are then reported as unverified,
never assumed). Persists per-record gaps and a transfer verdict per module.
"""

import json
import logging
from collections import Counter
from typing import TYPE_CHECKING

from celery.exceptions import SoftTimeLimitExceeded
from sqlalchemy import text
from sqlalchemy.orm import Session

from workers.celery_app import celery_app
from workers.db import get_sync_engine

if TYPE_CHECKING:
    from api.services.migration.engine import Gap

logger = logging.getLogger("meridian.workers.migration")

_INSERT = text("""
    INSERT INTO migration_gap_findings
        (id, tenant_id, run_id, module, object_type, record_key, dest_table, field, gap_type, severity,
         detail, source_table, source_field, source_value, target_value, provenance, grounded,
         domain_provenance, transfer_ready)
    VALUES (gen_random_uuid(), :tid, :rid, :module, :object_type, :record_key, :dest_table, :field,
            :gap_type, :severity, :detail, :source_table, :source_field, :source_value, :target_value,
            :provenance, :grounded, :provenance, false)
""")


def resolve_source_version(session, source_system_id, source_version_id):
    """Explicit version, else the latest complete analysis of the source system."""
    if source_version_id:
        row = session.execute(text("SELECT id, metadata FROM analysis_versions WHERE id = :v"),
                              {"v": source_version_id}).fetchone()
    else:
        row = session.execute(
            text("SELECT id, metadata FROM analysis_versions WHERE metadata->>'system_id' = :sid "
                 "AND status LIKE '%complete%' AND metadata ? 'dataset_path' ORDER BY run_at DESC LIMIT 1"),
            {"sid": str(source_system_id)},
        ).fetchone()
    return (str(row[0]), row[1] or {}) if row else (None, {})


def load_mappings(session, module: str, target_type: str):
    from api.services.migration.engine import Mapping

    rows = session.execute(
        text("SELECT source_field, dest_table, dest_field, value_map, origin, transform_note "
             "FROM transfer_field_mappings WHERE module = :m AND dest_system_type = :t"),
        {"m": module, "t": target_type},
    ).fetchall()
    return [Mapping(r[0], f"{r[1]}.{r[2]}" if r[1] and r[2] else None, bool(r[3]), r[4] or "steward", r[5])
            for r in rows]


def save_seed(session, tenant_id, module, target_type, mappings) -> None:
    for m in mappings:
        t_table, _, t_field = (m.target or "").partition(".")
        session.execute(
            text("""
                INSERT INTO transfer_field_mappings
                    (id, tenant_id, module, source_field, dest_system_type, dest_table, dest_field,
                     value_map, origin, transform_note, is_confirmed)
                VALUES (gen_random_uuid(), :tid, :m, :sf, :t, :dt, :df, :vm, :origin, :note, false)
                ON CONFLICT DO NOTHING
            """),
            {"tid": tenant_id, "m": module, "sf": m.source, "t": target_type, "dt": t_table or None,
             "df": t_field or None, "vm": m.value_map, "origin": m.origin, "note": m.note},
        )


def load_value_maps(session: Session, module: str, source_system_id: str | None = None,
                    target_system_id: str | None = None, key_report: dict | None = None) -> dict[str, dict[str, str]]:
    """Confirmed maps of ``module`` plus the 'config' module's (a config map applies to every module).
    Global first, then (source, no target), then (source, target) — later wins; within a scope the module's own rows beat config rows.

    With both systems named, the agreed key mapping of a key forecast (``key_forecast.agreed_key_maps``) goes under
    the confirmed rows of the same field, so a decided exception wins over a rule. ``key_report``, when given, is filled
    with that mapping's report (empty when none applies)."""
    from api.services.config_pairing import SCOPE_SQL

    out: dict[str, dict[str, str]] = {}
    for tf, sv, tv in session.execute(
        text(f"""
            SELECT target_field, source_value, target_value FROM transfer_value_mappings
            WHERE module IN (:m, 'config') AND status = 'confirmed' AND {SCOPE_SQL}
              AND tenant_id = CAST(current_setting('app.tenant_id') AS uuid)
            ORDER BY (source_system_id IS NOT NULL), (target_system_id IS NOT NULL), (module = 'config') DESC
        """),
        {"m": module, "src": str(source_system_id) if source_system_id else None,
         "tgt": str(target_system_id) if target_system_id else None},
    ).fetchall():
        out.setdefault(tf, {})[sv] = tv
    if source_system_id and target_system_id:
        from api.services.key_forecast import agreed_key_maps

        tenant = session.execute(text("SELECT current_setting('app.tenant_id', true)")).scalar()
        agreed, report = agreed_key_maps(session, tenant, module, source_system_id, target_system_id) if tenant else ({}, {})
        for tf, m in agreed.items():
            out[tf] = {**m, **out.get(tf, {})}
        if key_report is not None:
            key_report.update(report)
    return out


def _add_items(out: dict[str, set[str]], obj: str, values: dict[str, object]) -> None:
    for col, val in (values or {}).items():
        if val not in (None, ""):
            out.setdefault(f"{obj}.{col}", set()).add(str(val).strip())


def load_target_config(session: Session, dest_system_id: str | None) -> tuple[dict[str, set[str]], str]:
    """(allowed values by CHECKTABLE.FIELD, basis): the destination's latest config load, else its live
    config snapshots, else the S/4 standard baseline. The basis is 'baseline' for a best-practice source."""
    from api.services.config_pairing import BASELINE_TYPE, baseline_snapshot, latest_completed_load, load_items

    out: dict[str, set[str]] = {}
    if dest_system_id:
        load = latest_completed_load(session, str(dest_system_id))
        if load:
            for it in load_items(session, load[0]):
                _add_items(out, it.object, it.values)
            return out, "baseline" if load[1] == "best_practice" else "live"
        for table, data in session.execute(
            text("SELECT config_table, config_data FROM config_snapshots WHERE system_id = :sid AND source = 'live' "
                 "AND tenant_id = CAST(current_setting('app.tenant_id') AS uuid)"),
            {"sid": str(dest_system_id)},
        ).fetchall():
            for rec in data or []:
                _add_items(out, table, rec)
        if out:
            return out, "live"
    for it in baseline_snapshot(BASELINE_TYPE).items:
        _add_items(out, it.object, it.values)
    return out, "baseline"


def module_source_tables(module: str, frames) -> list[str]:
    from sap.extraction_plan import plan_modules

    plans = plan_modules([module], frames.dictionary)
    return [t for t, p in plans.items() if p.purpose == "data" and t in frames.frames]


def _dest_dqs(session, tenant_id, version_id, module, target_type, target_values, mappings, gaps, frames,
              tables, source_dict, target_dict) -> dict | None:
    """The module's projected DQS in the target shape (dest_score.project) from the source version's findings;
    None when it cannot be computed, so the readiness run never fails on it."""
    from api.services.migration.dest_score import project
    from api.services.simulate_fix import rebuild

    try:
        findings = [dict(r) for r in session.execute(text(
            "SELECT check_id, severity, dimension, affected_count, total_count, pass_rate, details, finding_type "
            "FROM findings WHERE version_id = :v AND tenant_id = :t AND module = :m"),
            {"v": str(version_id), "t": str(tenant_id), "m": module}).mappings().all()]
        raw_cfg = session.execute(text("SELECT dqs_weights FROM tenants WHERE id = :t"),
                                  {"t": str(tenant_id)}).scalar() or {}
        return project(module, target_type=target_type, target_values=target_values, mappings=mappings, gaps=gaps,
                       source_results=rebuild(findings, module),
                       table_records={t: len(frames.frames[t]) for t in tables if t in frames.frames},
                       source_tables=tables, source_dict=source_dict, target_dict=target_dict,
                       tenant_id=str(tenant_id), raw_cfg=raw_cfg)
    except Exception:
        logger.exception("migration: projected destination DQS failed for %s", module)
        session.rollback()
        return None


def sim_owners(modules: list[str], frames) -> dict[str, str]:
    """Source table -> the one module of the run that records its S/4 load findings: the first
    module that reads the table natively, else the first that reads it at all (the load-sim
    tables are added to every trigger module's plan, so without this each run module would
    record every KNA1/NAST finding again)."""
    from sap.extraction_plan import plan_modules

    plans = {m: plan_modules([m], frames.dictionary) for m in modules}
    owner: dict[str, str] = {}
    for native in (True, False):
        for m in modules:
            for t, p in plans[m].items():
                if p.purpose == "data" and t in frames.frames and (not native or m in p.modules):
                    owner.setdefault(t, m)
    return owner


@celery_app.task(bind=True, name="workers.tasks.run_migration.run_migration",
                 soft_time_limit=1800, time_limit=1860, acks_late=True, reject_on_worker_lost=True)
def run_migration(self, tenant_id, run_id, mode, source_system_id, dest_system_id, modules,
                  source_version_id=None, target_release="s4hana"):
    dry_run = mode == "s4_dry_run"
    engine = get_sync_engine()
    with Session(engine) as session:
        session.execute(text("SET app.tenant_id = :tid"), {"tid": str(tenant_id)})
        # Claim the run. A redelivered message must not revive a run the reaper failed or a run
        # already exported; re-running an analysed run stays allowed because it is idempotent.
        claimed = session.execute(text(
            "UPDATE migration_runs SET status = 'running', started_at = now() "
            "WHERE id = :rid AND status NOT IN ('failed', 'exported') RETURNING id"), {"rid": run_id}).first()
        session.commit()
        if not claimed:
            return {"run_id": run_id, "status": "skipped"}
        try:
            if mode == "source_to_source":
                return _finish(session, run_id, "analysed", None, {})

            from api.services.migration.engine import BLOCKING_SEVERITIES, analyze, seed_mappings
            from api.services.source_design import dictionary_for
            from sap.ddic import get_dictionary
            from workers.dataset import load_dataset

            version_id, meta = resolve_source_version(session, source_system_id, source_version_id)
            if not version_id or not meta.get("dataset_path"):
                return _finish(session, run_id, "failed",
                               "No analysed source dataset — run an extraction or upload for the source first.", {})
            source_dict = dictionary_for(session, source_system_id or meta.get("system_id"))
            from checks.field_status_rules import conversions_for

            extra = None
            if dry_run:
                from sap.extraction_plan import S4_LOAD_CONFIG, S4_LOAD_DATA
                # ponytail: dotted TABLE.FIELD strings, not bare table names — tables_of() in
                # checks/frames.py only recognises the dotted form, and the flat-upload load_dataset
                # path prunes columns by that set, so bare names would silently drop these tables.
                extra = {f"{t}.{f}" for d in (S4_LOAD_DATA, S4_LOAD_CONFIG) for t, fs in d.items() for f in fs}
            frames, _, _, _ = load_dataset(meta["dataset_path"], source_dict, modules, extra=extra,
                                           conversions=conversions_for(session, source_system_id or meta.get("system_id")))

            if dest_system_id and not dry_run:
                target_dict = dictionary_for(session, dest_system_id)
                target_type = session.execute(text("SELECT system_type FROM sap_systems WHERE id = :s"),
                                              {"s": dest_system_id}).scalar() or target_release
            else:
                target_dict = get_dictionary(target_release)
                target_type = target_release
            target_config, config_basis = load_target_config(session, None if dry_run else dest_system_id)
            # Cross-system field-status delta: resolve both sides' field status and pass it to
            # analyze so a field required in the target but optional/suppressed in the source is
            # flagged. Same-table segments present on both sides: vendors and customers (one group field) and
            # the material composite MTART|MBRSH (Wave 4 relies on it); the LFA1→BP target mapping is a follow-on.
            from api.services.migration.field_status import resolve_source_groups
            src_fs = resolve_source_groups(session, source_system_id or meta.get("system_id"))
            dst_fs = resolve_source_groups(session, dest_system_id) if dest_system_id and not dry_run else {}
            field_status = {t: (gf, src_grp, dst_fs[t][1]) for t, (gf, src_grp) in src_fs.items() if t in dst_fs}

            owners = sim_owners(modules, frames) if dry_run else {}
            shadow = _shadow_start(session, tenant_id, run_id, dest_system_id, dry_run, config_basis, modules,
                                   target_dict)
            summary, all_gaps, records, blocked = {}, 0, 0, 0
            verdicts, critical = [], 0
            for module in modules:
                tables = module_source_tables(module, frames)
                mappings = load_mappings(session, module, target_type)
                if not mappings:
                    seed = seed_mappings({t: list(frames.frames[t].columns) for t in tables}, source_dict, target_dict)
                    save_seed(session, tenant_id, module, target_type, seed)
                    session.commit()
                    mappings = seed
                key_report: dict = {}
                value_maps = load_value_maps(session, module, source_system_id, dest_system_id, key_report)
                if key_report:
                    from api.services.key_forecast import note_not_in_mapping
                    note_not_in_mapping(session, tenant_id, module, source_system_id, dest_system_id, frames, key_report)
                target_values: dict = {}
                gaps, res = analyze(module, frames, tables, mappings, target_dict, value_maps,
                                    target_config, None, bool(dest_system_id) and not dry_run,
                                    config_basis=config_basis, field_status=field_status, target_out=target_values,
                                    shadow=shadow and shadow["sink"])
                sim: list["Gap"] = []
                if dry_run:
                    from api.services.migration import load_sim
                    grouping = {**load_sim.standard_grouping(), **value_maps.get("BU_GROUP", {})}
                    sim = load_sim.simulate(frames, module, grouping, {t for t, m in owners.items() if m == module},
                                            sink=shadow and shadow["sink"])
                    res = load_sim.fold(res, sim)
                    gaps = gaps + sim
                if shadow:
                    _shadow_module(shadow, module, frames, target_values, res, tables, target_dict, source_dict)
                rows = [{
                    "tid": tenant_id, "rid": run_id, "module": g.module, "object_type": g.source_table,
                    "record_key": g.record_key, "dest_table": g.target_table, "field": g.target_field,
                    "gap_type": g.gap_type, "severity": g.severity, "detail": g.detail,
                    "source_table": g.source_table, "source_field": g.source_field,
                    "source_value": g.source_value, "target_value": g.target_value,
                    "provenance": g.provenance, "grounded": g.grounded,
                } for g in gaps]
                # Idempotency: a retried run_id must not duplicate this module's findings.
                session.execute(text("DELETE FROM migration_gap_findings WHERE tenant_id = :tid AND run_id = :rid "
                                     "AND module = :module"), {"tid": tenant_id, "rid": run_id, "module": module})
                for i in range(0, len(rows), 2000):
                    session.execute(_INSERT, rows[i:i + 2000])
                session.commit()
                all_gaps += len(rows)
                records += res.records
                blocked += res.blocked_records
                critical += sum(1 for g in gaps if g.severity == "critical")
                verdicts.append(res.verdict)
                summary[module] = {"records": res.records, "blocked_records": res.blocked_records,
                                   "score": res.score, "verdict": res.verdict, "gaps": res.counts,
                                   # the findings the cockpit's Blockers tab lists (cockpit.BLOCKING_GAP_WHERE)
                                   "blocking_gaps": sum(1 for g in gaps if g.severity in BLOCKING_SEVERITIES),
                                   "source_tables": tables,
                                   **({"key_mapping": key_report} if key_report else {}),
                                   "dest_dqs": _dest_dqs(session, tenant_id, version_id, module, target_type,
                                                         target_values, mappings, gaps, frames, tables,
                                                         source_dict, target_dict),
                                   **({"mode": "s4_dry_run", "s4_load": _count_rules(sim)} if dry_run else {})}

            if shadow:
                _shadow_finish(session, tenant_id, run_id, shadow, dest_system_id, records)
            verdict = "no-go" if "no-go" in verdicts else ("conditional" if "conditional" in verdicts else "go")
            score = round((records - blocked) / records * 100, 2) if records else 0.0
            session.execute(
                text("""
                    UPDATE migration_runs SET readiness_verdict = :v, readiness_score = :s, critical_count = :c,
                           records_total = :rt, records_blocked = :rb, source_version_id = :svid,
                           target_release = :tr, target_connected = :tc
                    WHERE id = :rid
                """),
                {"rid": run_id, "v": verdict, "s": score, "c": critical, "rt": records, "rb": blocked,
                 "svid": version_id, "tr": None if dest_system_id else target_release, "tc": bool(dest_system_id)},
            )
            logger.info(f"migration {run_id}: {verdict} score={score} gaps={all_gaps}")
            done = _finish(session, run_id, "analysed", None, summary)
            _after_analysis(session, tenant_id, run_id)
            return done
        except SoftTimeLimitExceeded:
            return _finish(session, run_id, "failed", "time limit reached", {})
        except Exception as e:
            logger.exception("migration analysis failed")
            session.rollback()
            return _finish(session, run_id, "failed", str(e)[:500], {})


def _shadow_start(session, tenant_id, run_id, dest_system_id, dry_run, config_basis, modules, target_dict) -> dict | None:
    """The shadow load of this analysis (docs/phase2/W4-programme-spec.md section 5): a sink every failing record goes
    to, the target configuration rows the new predictors read, the learned rules and the load plan. None when the flag
    is off or the set-up failed: the analysis then runs exactly as before."""
    from api.config import settings

    if not settings.shadow_load:
        return None
    try:
        from api.services import ledger
        from api.services.migration import shadow_load as sl
        from api.services.migration import shadow_predictors as sp
        from api.services.migration.load_plan import build_plan
        from checks.runner import get_required_columns

        target = None if dry_run or not dest_system_id else str(dest_system_id)
        tables = sorted({t for p in sp.catalogue().values() for t in p.reads})
        cfg, _ = sl.config_rows(session, target, tables)
        rules = sl.learned_rules(session, tenant_id, target)

        def cols(m: str) -> set[str]:
            try:
                return get_required_columns(m)
            except Exception:  # a module without a rule pack reads nothing
                return set()

        plan = build_plan(modules, target_dict, cols)
        override = None
        try:
            override = session.execute(text(
                "SELECT value FROM tenant_settings WHERE tenant_id = CAST(:t AS uuid) "
                "AND key = 'key_forecast.range_objects'"), {"t": str(tenant_id)}).scalar()
            override = json.loads(override) if isinstance(override, str) else override
        except Exception:  # noqa: BLE001 - no override table or value: the catalogue names apply
            session.rollback()
        posting = session.execute(text(
            "SELECT p.posting_date FROM wave_stage_plan p JOIN migration_runs r ON r.wave_id = p.wave_id "
            "AND r.stage = p.stage WHERE r.id = CAST(:r AS uuid)"), {"r": str(run_id)}).scalar()
        sink = sp.ShadowSink(ledger.tenant_key(session, tenant_id), config_basis,
                             sl.floor_provisional(session, tenant_id, target))
        parents = {ev.check_table.upper() for e in plan.edges if e.kind == "required" for ev in e.evidence if ev.required}
        ref_cols: dict[str, set[str]] = {}
        for e in plan.edges:
            if e.kind == "required":
                for ev in e.evidence:
                    if ev.required and "." in ev.field:
                        t, f = ev.field.split(".", 1)
                        ref_cols.setdefault(t, set()).add(f)
        return {"sink": sink, "config": cfg, "rules": rules, "plan": plan, "override": override, "posting": posting,
                "want": sl.frame_tables(plan, rules), "parents": parents, "ref_cols": ref_cols, "ref_load": {},
                "blocked": {}, "table_modules": {}, "target": target}
    except Exception:  # noqa: BLE001 - the shadow load never decides whether an analysis runs
        logger.warning("shadow load not started for run %s", run_id, exc_info=True)
        session.rollback()
        return None


def _shadow_module(shadow, module, frames, target_values, res, tables, target_dict, source_dict) -> None:
    """Frame predictors of one module, and what SL-REF needs of it (parents' held-back keys, children's references)."""
    from api.services.migration import shadow_load as sl
    from checks.base import record_keys

    sink = shadow["sink"]
    if sink.failed:
        return
    try:
        load = sl.module_load_frames(frames, target_values, res.ready_keys, shadow["want"])
        sl.predict_module(sink, module, load, shadow["config"], target_dict, shadow["rules"], shadow["posting"],
                          shadow["override"])
        for t, fields in shadow["ref_cols"].items():
            if t in load:
                cols = [c for c in ("SOURCE_RECORD", "SOURCE_TABLE", *sorted(fields)) if c in load[t].columns]
                shadow["ref_load"].setdefault(t, []).append(load[t][cols])
        for t in tables:
            shadow["table_modules"][t] = module
            df = frames.frames.get(t)
            if t in shadow["parents"] and df is not None and not df.empty:
                keys = [f"{t}.{k}" for k in frames.dictionary.keys(t) if f"{t}.{k}" in df.columns]
                shadow["blocked"].setdefault(t, set()).update(set(record_keys(df, keys)) - set(res.ready_keys.get(t, ())))
    except Exception as e:  # noqa: BLE001
        sink.failed = f"{type(e).__name__}: {e}"[:300]
        logger.warning("shadow predictors failed for %s", module, exc_info=True)


def _shadow_finish(session, tenant_id, run_id, shadow, dest_system_id, records) -> None:
    import pandas as pd

    from api.services.migration import shadow_load as sl

    sink = shadow["sink"]
    try:
        if sink.failed:
            raise RuntimeError(sink.failed)
        load = {t: pd.concat(p, ignore_index=True) for t, p in shadow["ref_load"].items()}
        sl.record(session, tenant_id, run_id, sink, shadow["config"], shadow["plan"], None,
                  target_system_id=shadow["target"], records=records, blocked=shadow["blocked"], load=load,
                  table_modules=shadow["table_modules"])
        session.commit()
    except Exception:  # noqa: BLE001 - no shadow run is stored; the readiness analysis stands
        logger.warning("shadow load not recorded for run %s", run_id, exc_info=True)
        session.rollback()
        sink.cleanup()


def _after_analysis(session, tenant_id, run_id) -> None:
    """Wave 4: the readiness snapshot of the run's wave is taken by name (never imported)."""
    from api.config import settings

    if not settings.readiness_forecast:
        return
    try:
        wave = session.execute(text("SELECT wave_id FROM migration_runs WHERE id = CAST(:r AS uuid)"),
                               {"r": str(run_id)}).scalar()
        if wave:
            celery_app.send_task("workers.tasks.readiness_forecast.snapshot_wave", args=[str(tenant_id), str(wave)])
    except Exception:  # noqa: BLE001
        logger.warning("readiness snapshot not queued for run %s", run_id, exc_info=True)


def _count_rules(gaps: list["Gap"]) -> dict[str, int]:
    return dict(Counter(g.detail.split(" ", 1)[0] for g in gaps))


def _finish(session, run_id, status, error, summary) -> dict:
    row = session.execute(
        text("UPDATE migration_runs SET status = :st, error_detail = :err, gap_summary = CAST(:gs AS jsonb), "
             "completed_at = now() WHERE id = :rid RETURNING tenant_id, requested_by"),
        {"rid": run_id, "st": status, "err": error, "gs": json.dumps(summary)},
    ).first()
    session.commit()
    if row:
        from api.services import app_links
        from api.services.notifications import notify_run_finished
        notify_run_finished(str(row[0]), row[1], "Migration", f"run {str(run_id)[:8]}", status == "failed",
                            app_links.RUNS, error)
    return {"run_id": run_id, "status": status, "error": error}
