"""Celery tasks for Move to new instance: build the plan, pre-flight it, load it, reconcile it.

The logic lives in ``api.services.migration.instance_move``; these tasks only read the source dataset, open
the target connection (one ping, never retried), and persist status, checkpoints and the cleansing log.
The source system is only ever read from its stored dataset: nothing here writes to it.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

from api.services.migration import instance_move as im
from sap.successfactors import catalogue
from workers.celery_app import celery_app
from workers.db import get_sync_engine

log = logging.getLogger(__name__)
_OPTS = dict(bind=True, soft_time_limit=1800, time_limit=1860, acks_late=True, reject_on_worker_lost=True)
_SYSTEM_COLS = "id, name, system_type, host, client, sysnr, base_url, company_id, migration_target"


def _rls(session: Session, tid: str) -> None:
    session.execute(text("SET app.tenant_id = :tid"), {"tid": str(tid)})


def _system(session: Session, sid) -> dict:
    row = session.execute(text(f"SELECT {_SYSTEM_COLS} FROM sap_systems WHERE id = :s"), {"s": str(sid)}).mappings().first()
    return dict(row) if row else {"id": str(sid)}


def _snapshot_entities(src: dict[str, list]) -> dict[str, list]:
    """Discovery stores picklists as PICKLIST ({list id: code}) and PICKLIST_OPTION (decode only); the
    target is read by SF entity name, so map PICKLIST to PickListValueV2 rows and drop the rest."""
    rows = [{"PickListV2_id": k, "externalCode": v} for d in src.get("PICKLIST", []) for k, v in d.items()]
    out = {n: v for n, v in src.items() if n not in ("PICKLIST", "PICKLIST_OPTION")}
    return {**out, "PickListValueV2": rows} if rows else out


def _plan_row(session: Session, plan_id: str) -> dict:
    row = session.execute(text("SELECT * FROM move_plans WHERE id = :p"), {"p": plan_id}).mappings().first()
    if row is None:
        raise ValueError(f"move plan {plan_id} not found")
    return dict(row)


def _steward_fixes(session: Session, tid: str) -> list[dict]:
    """Approved steward and manual values (remediation batches); absent tables mean none."""
    if not session.execute(text("SELECT to_regclass('remediation_items')")).scalar():
        return []
    return [dict(r) for r in session.execute(text("""
        SELECT i.check_id, i.field, i.record_key, i.proposed_value
          FROM remediation_batches b JOIN remediation_items i ON i.batch_id = b.id
         WHERE b.tenant_id = :t AND b.status IN ('approved', 'exported')
           AND i.proposal_source IN ('steward', 'manual')
           AND i.field IS NOT NULL AND i.proposed_value IS NOT NULL"""), {"t": tid}).mappings().all()]


FULL_HISTORY_SQL = """SELECT id FROM analysis_versions
    WHERE metadata->>'system_id' = :sid AND metadata->>'history' = 'full' AND metadata ? 'dataset_path'
      AND status <> 'failed' AND COALESCE(metadata->'modules', '[]'::jsonb) @> CAST(:mods AS jsonb)
    ORDER BY run_at DESC LIMIT 1"""


def full_history_version(session: Session, system_id, modules) -> Optional[str]:
    """The latest full-history download (run_extraction history="full") of ``system_id`` covering ``modules``."""
    vid = session.execute(text(FULL_HISTORY_SQL), {"sid": str(system_id), "mods": json.dumps(list(modules))}).scalar()
    return str(vid) if vid else None


UPLOADS_SQL = ("SELECT id, file_name, sha256, uploaded_by, uploaded_at, records FROM sf_template_uploads "
               "WHERE tenant_id = :t AND plan_id = :p ORDER BY uploaded_at, id")


def template_uploads(session: Session, tid: str, plan: dict, bound: bool) -> list[dict]:
    """The plan's accepted data-collection template uploads (slice L7), oldest first. ``bound``: only those the
    built plan merged (its mapping report names them), so a run loads what the plan, its pre-flight and its
    approval saw; a file uploaded since waits for the plan to be built again."""
    rows = [dict(r) for r in session.execute(text(UPLOADS_SQL), {"t": tid, "p": str(plan["id"])}).mappings()]
    if bound:
        seen = {u["id"] for u in (((plan.get("plan") or {}).get("mapping") or {}).get("templates") or {})
                .get("uploads", [])}
        rows = [r for r in rows if str(r["id"]) in seen]
    return [{**r, "records": json.loads(r["records"]) if isinstance(r["records"], str) else r["records"]}
            for r in rows]


def _prepare(session: Session, engine, tid: str, plan: dict, bound_uploads: bool = True) -> dict:
    """The source frames (cleansed in cleansed mode), the rules and the dictionary for one plan.

    A move never loses history: the frames come from a full-history download of the source, never from the
    latest analysis (which holds the current records only). POST /plans queues that download when none exists.
    """
    from api.services.migration import mapping_packs as mp
    from api.services.migration import move_policy
    from workers.tasks.run_simulation import _load, _run

    pack, _ = mp.load_for_plan(session, tid, plan.get("mapping_pack"))
    policy = move_policy.of_plan(plan)
    profile = _source_profile(plan)
    if profile is not None:  # a file or database read under its profiles: no extraction, no source system
        if not pack:
            raise ValueError("A move from a profiled file or database needs a mapping pack.")
        ctx = _profiled(session, tid, plan, profile)
    else:
        modules = mp.download_modules(pack, list(plan["modules"]))
        version_id = full_history_version(session, plan["source_system_id"], modules)
        if not version_id:
            raise ValueError("The source system has no full-history download of these objects yet. "
                             "Create the plan again to start one.")
        ctx = _load(session, engine, tid, version_id, modules)
        ctx["version_id"] = version_id
    ctx["dictionary"] = ctx["frames"].dictionary
    ctx["check"] = lambda f: _run(f, ctx["modules"], tid, ctx["run_kwargs"])
    ctx["cleansing"] = None
    ctx["policy"] = policy
    ctx["target_cat"] = _target_catalogue(session, tid, plan["target_system_id"]) if plan.get("target_system_id") else None
    ctx["order_edges"] = (pack or {}).get("load_order") or []  # load-order edges the mapping pack adds
    excl = plan.get("exclude_countries")
    scope = im.move_scope(ctx["frames"], ctx["dictionary"], plan.get("sample"),
                          policy["exclude_countries"] if excl is None else excl)
    # Scope first: excluded countries are never cleansed (a full-history cleanse of every country took 60+ min).
    ctx["frames"], ctx["scope"] = im.apply_scope(ctx["frames"], ctx["dictionary"], scope)
    if plan.get("mode", "cleansed") == "cleansed" and profile is None:  # a profiled source has no source rules:
        ctx["cleansing"] = im.cleanse(ctx["frames"], ctx["rules"], ctx["check"], _steward_fixes(session, tid),
                                      weights=ctx["weights"])
        ctx["frames"] = ctx["cleansing"]["frames"]
    if pack:  # mapping stage: the cleansed source through the pack into the destination's shape (L3)
        ctx["mapping"] = mp.map_frames(pack, ctx["frames"], ctx["target_cat"],
                                       template_uploads(session, tid, plan, bound_uploads))
        if profile is not None:
            ctx["mapping"]["source_profile"] = ctx["profile_reports"]
    ctx["frames"], review, ctx["scope"]["defaults"] = im.apply_defaults(ctx["frames"], ctx["dictionary"], scope,
                                                                        policy["decisions"])
    ctx["scope"]["needs_review"] += review
    return ctx


def _source_profile(plan: dict) -> Optional[dict]:
    """The plan's source profile (migration 251): {kind: file|sqlite|connection, profiles, connection_id, ...}."""
    raw = plan.get("source_profile")
    if not raw:
        return None
    return json.loads(raw) if isinstance(raw, str) else dict(raw)


def _profiled(session: Session, tid: str, plan: dict, profile: dict) -> dict:
    """The run context of a move from a profiled source (slice L11's reader): its frames under the pack's source
    table names, in a TableFrames over the destination's dictionary, so the mapping stage (mapping_packs.map_frames)
    reads them like any extract and writes the destination rows where the move's steps read them. There are no
    source rules: cleansed mode cleanses nothing here, the destination's target rules check every row at the dry
    run. The file is the one kept with the plan (move_plan_sources); a database is read through its registered
    read-only connection."""
    from api.services.migration import source_profiles as sp
    from api.services.source_design import dictionary_for
    from checks.frames import TableFrames

    profiles = list(profile.get("profiles") or [])
    if profile.get("kind") == "connection":
        from api.services.credential_store import decrypt_password
        row = session.execute(text("SELECT id, name, engine, host, port, database, username, ssl_mode, "
                                   "encrypted_password FROM external_db_connections WHERE id = CAST(:i AS uuid) "
                                   "AND tenant_id = :t"), {"i": str(profile.get("connection_id")), "t": tid}
                              ).mappings().first()
        if row is None:
            raise ValueError("The plan's database connection no longer exists.")
        conn = dict(row)
        sources, reports = sp.read_connection(conn, decrypt_password(tid, conn.pop("encrypted_password")), profiles)
    else:
        got = session.execute(text("SELECT file_name, data FROM move_plan_sources WHERE plan_id = :p"),
                              {"p": str(plan["id"])}).first()
        if got is None:
            raise ValueError("The plan's source file is not kept any more. Create the plan again.")
        name, data = got[0] or "", bytes(got[1])
        sources, reports = (sp.read_sqlite(data, profiles) if sp.is_sqlite(data)
                            else sp.read_file(data, name, profiles))
    weights = session.execute(text("SELECT dqs_weights FROM tenants WHERE id = :t"), {"t": tid}).scalar() or {}
    frames = TableFrames(dict(sources), dictionary_for(session, str(plan["target_system_id"]), "successfactors"))
    return {"frames": frames, "rows": sum(len(df) for df in sources.values()), "modules": list(plan["modules"]),
            "weights": weights, "rules": {}, "run_kwargs": {}, "profile_reports": reports}


def _target_catalogue(session: Session, tid: str, system_id) -> Optional[dict]:
    """The destination's catalogue from its cache (the pre-flight fills it); None before the first pre-flight."""
    from sap.successfactors import catalogue

    edmx = session.execute(text("SELECT edmx FROM system_catalogue_cache WHERE tenant_id = :t AND system_id = :s"),
                           {"t": tid, "s": str(system_id)}).scalar()
    return catalogue(edmx) if edmx else None


def _connect(session: Session, tid: str, system_id) -> tuple[Any, Optional[str]]:
    """(connector, None) or (None, reason). A connect failure is never retried."""
    from api.services.connectivity_manager import ConnectivityManager, connect_sap_system

    cm = ConnectivityManager(session, tid)
    row = cm._load_system(str(system_id))
    try:
        return connect_sap_system(row.system_type, cm._build_connection_params(row)), None
    except Exception:  # noqa: BLE001 - the message can carry the credential
        log.warning("instance move: target %s refused the connection", system_id)
        return None, im.UNREACHABLE


def _target_meta(session: Session, tid: str, plan: dict) -> tuple[Optional[dict], Optional[str], Optional[dict]]:
    """(the target's parsed $metadata, None, its target rules) for a dry run's destination checks, or (None, why not,
    None). One GET of $metadata through the catalogue cache (an unchanged document costs a 304) and, through the
    same cache, GETs of the destination's picklist values and FO, MDF and Position codes (sap/sf_target.py);
    nothing is written to the target. The target rules (sap/sf_target_rules.py) are generated from both, with the
    project data stored with the system's generated rules (api/services/sf_target_rules_store.py)."""
    from api.services import sf_catalogue_cache, sf_target_rules_store
    from sap import sf_target
    from sap.sf_target_rules import generate
    from sap.successfactors import catalogue

    sys_id = plan["target_system_id"]
    conn, why = _connect(session, tid, sys_id)
    if why:
        return None, why, None
    try:
        if not hasattr(conn, "metadata"):
            return None, "the target has no OData $metadata", None
        doc, h, _ = sf_catalogue_cache.metadata(session, tid, sys_id, conn)
        if not doc:
            return None, "the target returned no $metadata", None
        cat = catalogue(doc)
        try:
            values, _ = sf_catalogue_cache.target_values(session, tid, sys_id, h,
                                                         lambda: sf_target.target_values(conn, cat))
        except Exception:  # noqa: BLE001 - rules that need values report not_run; the message can carry a credential
            log.warning("instance move dry run: live values of target %s not read", sys_id)
            values = None
        _rls(session, tid)
        params = sf_target_rules_store.load(session, tid, sys_id)["params"] or {}
        from api.services.migration.move_policy import of_plan
        first = of_plan(plan)["first_record"]  # the project's policy names the allowed first values (L2, L9)
        params = {**params, **({"first_record": first} if first else {})}
        return im.parse_metadata(doc), None, {"cat": cat, "values": values, "rules": generate(cat, params)["rules"]}
    except Exception:  # noqa: BLE001 - the message can carry the credential
        log.warning("instance move dry run: $metadata of target %s not read", sys_id)
        return None, "the target's $metadata could not be read", None
    finally:
        _close(conn)
        _rls(session, tid)


def _close(conn) -> None:
    try:
        conn and conn.close()
    except Exception:  # noqa: BLE001
        pass


def _id_map(plan: dict) -> Optional[dict]:
    # ponytail: id_map_upload_id is stored but not resolved yet; identity map (same IDs) is the default
    return None


def _steps(plan: dict, ctx: dict, config: dict) -> list[dict]:
    """Plan steps with their batches of (key, payload)."""
    out = []
    for w in plan["plan"].get("waves", []):
        for s in w["steps"]:
            s = dict(s)
            if s.get("source_entity") and s["method"] == "upsert":  # a module route (L10c): ExternalTimeData
                recs, held = im.module_records(s, ctx["frames"], _id_map(plan))
                s["batches"], s["held_back"] = im.person_batches(s, recs), held
            elif s["method"] == "module_api":  # one call per record (sf_module_api); batches checkpoint
                # a raw set's call parameters are never cut to the properties the target upserts; a goal insert's
                # are cut to the properties the target creates (move_order.sent_props)
                from api.services.migration.move_order import GOAL_INSERT
                cut = ctx.get("target_cat") if s.get("function") == GOAL_INSERT else None
                recs = (im.raw_records(s, ctx["frames"], _id_map(plan), cut) if s.get("raw")
                        else im.step_records(s, ctx["frames"], ctx["dictionary"], _id_map(plan)))
                if s.get("function") == "upsertNomination":  # successors read under their position or pool (L10e)
                    from api.services.migration.sf_module_api import nomination_records
                    recs += nomination_records(ctx["frames"], _id_map(plan))
                s["batches"] = [recs[i:i + im.API_BATCH] for i in range(0, len(recs), im.API_BATCH)]
            elif s.get("raw"):
                recs = im.raw_records(s, ctx["frames"], _id_map(plan), ctx.get("target_cat"))
                if s["method"] == "upsert":
                    recs, s["held_back"] = im.route_filter(s, recs)
                s["batches"] = (im.person_batches(s, recs) if s["method"] == "upsert"
                                else [recs[i:i + 1000] for i in range(0, len(recs), 1000)])
            elif s["method"] == "upsert":
                recs = im.config_filter(s, im.step_records(s, ctx["frames"], ctx["dictionary"], _id_map(plan)), config)
                recs, s["held_back"] = im.route_filter(s, recs)
                s["batches"] = im.person_batches(s, recs)
            elif s["method"] == "config_create":
                s["batches"] = [im.config_records(s["entity"], config)] if s["entity"] in config else []
            else:
                df = ctx["frames"].plain(s["table"]) if s.get("table") else None
                keys = [] if df is None else list(df["__key__"])
                s["batches"] = [[(k, {}) for k in keys[i:i + 1000]] for i in range(0, len(keys), 1000)]
            out.append(s)
    im.link_navigations(out, ctx.get("target_cat"))  # navigation codes become links (parentPosition), p.158, p.172
    return out


class DbStore:
    """Per-record status and per-batch checkpoints in move_record_status and move_checkpoints."""

    def __init__(self, session: Session, tid: str, run_id: str) -> None:
        self.s, self.tid, self.run = session, tid, run_id

    def record(self, entity, pass_no, batch, rows):
        if rows:
            self.s.execute(text("""
                INSERT INTO move_record_status (tenant_id, run_id, entity, pass, record_key, status, http_code,
                                                message, row_hash)
                VALUES (:t, :r, :e, :p, :k, :st, :c, :m, :h)
                ON CONFLICT (run_id, entity, pass, record_key) DO UPDATE
                   SET status = EXCLUDED.status, http_code = EXCLUDED.http_code, message = EXCLUDED.message,
                       row_hash = EXCLUDED.row_hash, updated_at = now()"""),
                [{"t": self.tid, "r": self.run, "e": entity, "p": pass_no, "k": r["key"], "st": r["status"],
                  "c": r.get("http_code"), "m": (r.get("message") or "")[:2000], "h": r.get("row_hash")} for r in rows])

    def checkpoint(self, wave, entity, pass_no, batch):
        self.s.execute(text("""
            INSERT INTO move_checkpoints (tenant_id, run_id, wave, entity, pass, batch)
            VALUES (:t, :r, :w, :e, :p, :b) ON CONFLICT (run_id, entity, pass, batch) DO NOTHING"""),
            {"t": self.tid, "r": self.run, "w": wave, "e": entity, "p": pass_no, "b": batch})
        self.s.commit()
        _rls(self.s, self.tid)

    def done(self, entity, pass_no, batch):
        return self.s.execute(text("SELECT 1 FROM move_checkpoints WHERE run_id = :r AND entity = :e AND pass = :p "
                                   "AND batch = :b"), {"r": self.run, "e": entity, "p": pass_no, "b": batch}).first() is not None

    def stopped(self):
        return self.s.execute(text("SELECT status FROM move_runs WHERE id = :r"), {"r": self.run}).scalar() == "stopping"


@celery_app.task(name="workers.tasks.run_instance_move.plan_move", **_OPTS)
def plan_move(self, tenant_id: str, plan_id: str) -> str:
    with Session(get_sync_engine()) as session:
        _rls(session, tenant_id)
        plan = _plan_row(session, plan_id)
        try:
            ctx = _prepare(session, get_sync_engine(), tenant_id, {**plan, "mode": "as_is"}, bound_uploads=False)
            built = im.build_move_plan(plan["modules"], ctx["dictionary"], ctx["frames"], mode=plan["mode"],
                                       full_purge=plan.get("full_purge") or (), policy=ctx["policy"],
                                       cat=_target_catalogue(session, tenant_id, plan["target_system_id"]),
                                       order_edges=ctx["order_edges"])
            built["scope"] = ctx["scope"]
            if ctx.get("mapping"):  # what the mapping pack did: counts, provenance classes, names
                built["mapping"] = ctx["mapping"]
                placed = {s["entity"] for w in built.get("waves", []) for s in w.get("steps", [])}
                for ent in sorted(set((ctx["mapping"].get("templates") or {}).get("entities", {})) - placed):
                    built.setdefault("unplaced", []).append({"entity": ent, "reason": "collected by template; the "
                                                             "move has no load step for this set yet"})
            # the target's config is read at pre-flight (the first step that connects); until then unverified
            built["target_config"] = {"status": "unverified", "reason": "compared at pre-flight"}
        except Exception as exc:  # noqa: BLE001 - stored for the caller, no trace
            log.exception("instance move plan %s failed", plan_id)
            built = {"status": "failed", "reason": str(exc)[:500], "waves": [], "unplaced": []}
        _rls(session, tenant_id)
        session.execute(text("UPDATE move_plans SET plan = CAST(:p AS jsonb) WHERE id = :id"),
                        {"p": json.dumps(built, default=str), "id": plan_id})
        session.commit()
    return "ok"


def _preflight_progress(session: Session, tid: str, plan_id: str, i: int, n: int, step: dict, rows: int,
                        issues: list[dict]) -> None:
    """Log the step and store a running status, so a long preflight shows where it is and what it found so far."""
    p = {"status": "running", "step": i, "of": n, "wave": step.get("wave"), "entity": step.get("entity"),
         "rows": rows, "issues_so_far": len(issues),
         "errors_so_far": sum(1 for x in issues if x.get("severity") == "error"), "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    log.info("move preflight %s step %d/%d wave %s %s rows=%d issues=%d", plan_id, i, n, p["wave"], p["entity"],
             rows, len(issues))
    session.execute(text("UPDATE move_plans SET preflight = CAST(:p AS jsonb) WHERE id = :id"),
                    {"p": json.dumps(p, default=str), "id": plan_id})
    session.commit()
    _rls(session, tid)


@celery_app.task(name="workers.tasks.run_instance_move.preflight_move", **_OPTS)
def preflight_move(self, tenant_id: str, plan_id: str) -> str:
    """Ping the target once; diff config lists; check fields, required values, references and key conflicts."""
    engine = get_sync_engine()
    with Session(engine) as session:
        _rls(session, tenant_id)
        plan = _plan_row(session, plan_id)
        issues: list[dict] = []
        result: dict = {"status": "completed", "issues": issues}
        overwritten: list[dict] = []
        conn = None
        try:
            ctx = _prepare(session, engine, tenant_id, plan)
            _rls(session, tenant_id)
            conn, why = _connect(session, tenant_id, plan["target_system_id"])
            why = why or im.auth_preflight(conn)
            result["scope"] = ctx["scope"]
            if why:
                issues.append({"entity": None, "field": None, "records": [], "severity": "error", "reason": why})
                result["status"] = "failed"
                result["target_config"] = {"status": "unverified", "reason": why}
            else:
                src: dict[str, list] = {}
                for name, data in [] if not plan.get("source_system_id") else session.execute(text(
                        "SELECT config_table, config_data FROM config_snapshots WHERE system_id = :s "
                        "AND config_table <> 'ODATA_ENTITY'"), {"s": str(plan["source_system_id"])}).fetchall():
                    src.setdefault(name, []).extend(data if isinstance(data, list) else [data])
                src = _snapshot_entities(src)
                tgt = {n: conn.read_entity_set(n).to_dict("records") for n in src}
                config = im.config_diff(src, tgt, ctx["dictionary"], ctx["policy"]["source_wins_stages"])
                doc = conn.metadata()
                tcat = catalogue(doc)
                built = im.build_move_plan(plan["modules"], ctx["dictionary"], ctx["frames"], config_lists=config,
                                           mode=plan["mode"], full_purge=plan.get("full_purge") or (),
                                           policy=ctx["policy"], cat=tcat, order_edges=ctx["order_edges"])
                meta = im.parse_metadata(doc)
                steps = [s for s in _steps({**plan, "plan": built}, ctx, config)
                         if s["method"] in ("upsert", "config_create", "module_api")]
                job_codes: set[str] | None = None  # FOJobCode loads in an earlier wave than the job code mappings
                for i, s in enumerate(steps, 1):
                    recs = [kr for b in s["batches"] for kr in b]
                    _preflight_progress(session, tenant_id, plan_id, i, len(steps), s, len(recs), issues)
                    if s["method"] == "module_api":  # a function call per record: only its parameters are checked
                        from api.services.migration.sf_module_api import issues as api_issues, member_issues
                        issues += api_issues(s, recs)
                        if s["entity"] == "DynamicGroup":  # SF does not check a group's members (p.365)
                            issues += member_issues(recs, im._values(ctx["frames"], ctx["dictionary"],
                                                                     ("User.username",)))
                        continue
                    issues += im.metadata_issues(s, recs, meta)
                    from api.services.migration.sf_module_api import goal_issues  # Goal_*, DevGoal_* (L10e)
                    issues += goal_issues(s, recs, tcat)
                    issues += im.reference_issues(s, recs, ctx["dictionary"], config)
                    if s["entity"] == "FOJobCode":
                        job_codes = (job_codes or set()) | im.active_codes(recs)
                    issues += im.jpb_issues(s, recs, meta, job_codes, ctx["policy"]["jpb_labels"])
                    keys = im._key_props(ctx["dictionary"].table(s["table"]), s["entity"]) if s.get("table") and not s.get("raw") else []
                    if keys and s.get("pass", 1) == 1:
                        trows = conn.read_entity_set(s["entity"]).to_dict("records")
                        issues += im.key_conflicts(s, recs, trows, keys)
                        if im.source_wins(s["entity"], ctx["policy"]["source_wins_stages"]):  # D8: list each target value the source replaces
                            overwritten += im.key_overwrites(s, recs, trows, keys)
                result["config"] = built["config"]
                built["scope"] = ctx["scope"]
                built["target_config"] = result["target_config"] = {"status": "verified"}
                session.execute(text("UPDATE move_plans SET plan = CAST(:p AS jsonb) WHERE id = :id"),
                                {"p": json.dumps(built, default=str), "id": plan_id})
            if ctx["cleansing"]:
                result["cleansing"] = ctx["cleansing"]["summary"]
            result["config_lists"] = locals().get("config") or {}
            result["overwritten_in_target"] = im.overwrites(result["config_lists"]) + overwritten
        except Exception as exc:  # noqa: BLE001
            log.exception("instance move preflight %s failed", plan_id)
            result.update(status="failed", issues=issues + [{"entity": None, "field": None, "records": [],
                                                              "severity": "error", "reason": str(exc)[:500]}])
        finally:
            _close(conn)
        _rls(session, tenant_id)
        session.execute(text("UPDATE move_plans SET preflight = CAST(:p AS jsonb) WHERE id = :id"),
                        {"p": json.dumps(result, default=str), "id": plan_id})
        session.commit()
    return result["status"]


def _finish(session: Session, tid: str, run_id: str, status: str, reason, report: dict, cleansing=None) -> None:
    _rls(session, tid)
    session.execute(text("""UPDATE move_runs SET status = :s, reason = :r, report = CAST(:rep AS jsonb),
                            cleansing = COALESCE(CAST(:c AS jsonb), cleansing), finished_at = now() WHERE id = :id"""),
                    {"s": status, "r": reason, "rep": json.dumps(report, default=str),
                     "c": json.dumps(cleansing, default=str) if cleansing else None, "id": run_id})
    session.commit()


# run_move writes to the target SAP system. Never redeliver it: a lost worker must not replay writes
# (the queued/stopped claim below would skip a replay anyway, but the guarantee must not rest on it).
_WRITE_OPTS = {**_OPTS, "acks_late": False, "reject_on_worker_lost": False}


def _move_approval(session: Session, plan: dict, run: dict) -> tuple[Any, str]:
    """(the decision bound to this run's hash as the live-write gate reads it, that hash): the plan's current
    pre-flight for a load, the reconciliation's undo plan for an undo."""
    from api.services.live_write_gate import Approval

    h = _undo_approval_hash(session, run) if run.get("kind") == "undo" else im.plan_hash(plan)
    row = session.execute(text("SELECT decision, decided_by, bound_targets FROM move_plan_approvals "
                               "WHERE plan_id = :p AND preflight_hash = :h"),
                          {"p": str(plan["id"]), "h": h}).mappings().first()
    if row is None:
        return None, h
    return Approval(row["decision"], str(row["decided_by"]) if row["decided_by"] else None, h,
                    row["bound_targets"]), h


def _live_refusal(session: Session, tenant_id: str, plan: dict, run: dict) -> Optional[str]:
    """Send-time re-check of every live gate before any work (api/services/live_write_gate.py check: the switch, the
    sandbox, the target, the second user's approval of this plan on this target as approved). The write itself
    passes the same gate again (gate.opened in run_move and _run_undo)."""
    from api.services import live_write_gate as gate

    approval, h = _move_approval(session, plan, run)
    _rls(session, tenant_id)
    try:
        gate.check(session, "instance_move", tenant_id, target_id=plan["target_system_id"], subject=str(plan["id"]),
                   source=_system(session, plan["source_system_id"]) if plan.get("source_system_id") else {},
                   approval=approval, starter=str(run["requested_by"]) if run.get("requested_by") else None,
                   content_sha256=h)
    except gate.LiveWriteRefused as e:
        return e.detail
    return None


def _connector(session: Session, tenant_id: str, system_id: Any):  # type: ignore[no-untyped-def]
    """``connect`` for the live-write gate: the connector logged on with the write credential the gate hands over
    (never the extraction user), or a refusal with the reason (never retried)."""
    from api.services.connectivity_manager import connect_sap_system
    from api.services.live_write_gate import LiveWriteRefused

    def connect(write: dict) -> Any:
        try:
            return connect_sap_system(write["system_type"], write)
        except Exception:  # noqa: BLE001 - the message can carry the credential
            log.warning("instance move: target %s refused the connection", system_id)
            raise LiveWriteRefused(502, im.UNREACHABLE, "connect") from None
    return connect


# a refusal before anything reached the target (the run is refused); the rest are failures of the target
_REFUSED_CODES = ("off", "sandbox", "target", "credential", "approval", "busy")


@celery_app.task(name="workers.tasks.run_instance_move.run_move", **_WRITE_OPTS)
def run_move(self, tenant_id: str, run_id: str) -> str:
    """Load (or dry-run, retry or delta) one move run. Resumable: finished batches are checkpointed."""
    engine = get_sync_engine()
    with Session(engine) as session:
        _rls(session, tenant_id)
        if session.execute(text("UPDATE move_runs SET status = 'running', started_at = COALESCE(started_at, now()) "
                                "WHERE id = :r AND status IN ('queued', 'stopped') RETURNING id"),
                           {"r": run_id}).first() is None:
            session.rollback()
            return "skipped"
        session.commit()
        _rls(session, tenant_id)
        run = dict(session.execute(text("SELECT * FROM move_runs WHERE id = :r"), {"r": run_id}).mappings().one())
        plan = _plan_row(session, str(run["plan_id"]))
        why = im.check_safety(_system(session, plan["source_system_id"]) if plan.get("source_system_id") else {},
                              _system(session, plan["target_system_id"]),
                              run["dry_run"])
        if why:
            _finish(session, tenant_id, run_id, "refused", why, {})
            return "refused"
        if not run["dry_run"]:
            why = _live_refusal(session, tenant_id, plan, run)
            if why:
                _finish(session, tenant_id, run_id, "refused", why, {})
                return "refused"
        conn = None
        if run["kind"] == "undo":
            return _run_undo(session, tenant_id, run, plan)
        try:
            ctx = _prepare(session, engine, tenant_id, plan)
            _rls(session, tenant_id)
            config = ((plan.get("preflight") or {}).get("config_lists")) or {}
            steps = _steps(plan, ctx, config)
            only = None
            report_extra = dict(run.get("report") or {})
            if run["kind"] == "retry":
                only = {(e, k) for e, k in session.execute(text(
                    "SELECT entity, record_key FROM move_record_status WHERE run_id = :r AND status = 'failed'"),
                    {"r": report_extra.get("retry_of")}).fetchall()}
            elif run["kind"] == "delta":
                prev: dict[str, str] = dict(session.execute(text("""
                    SELECT DISTINCT ON (s.record_key) s.record_key, s.row_hash FROM move_record_status s
                      JOIN move_runs r ON r.id = s.run_id
                     WHERE r.plan_id = :p AND r.id <> :r AND s.status = 'ok'
                     ORDER BY s.record_key, s.updated_at DESC"""), {"p": str(plan["id"]), "r": run_id}).tuples().all())
                for s in steps:
                    mods = [p for p in {p for b in s["batches"] for _, r in b for p in r} if p.lower().startswith("lastmodified")]
                    recs = im.delta_records([kr for b in s["batches"] for kr in b], run["since"], prev, mods)
                    # whole people under a full purge: a changed slice sent alone would purge the unchanged ones
                    s["batches"] = [b for b in im.whole_people(s, s["batches"], {k for k, _ in recs}) if b]
            if run["dry_run"]:
                meta, missing, target = _target_meta(session, tenant_id, plan)
                results = ctx["cleansing"]["after_results"] if ctx["cleansing"] else ctx["check"](ctx["frames"])
                report_extra["dry_run_checks"] = im.dry_run_findings(steps, ctx["dictionary"], meta, config, results,
                                                                     missing, target)
                _rls(session, tenant_id)
                res = im.load(steps, None, DbStore(session, tenant_id, run_id), dry_run=True,
                              waves=set(run["waves"]) if run["waves"] else None, only=only)
            else:
                from api.services import live_write_gate as gate

                approval, h = _move_approval(session, plan, run)
                _rls(session, tenant_id)
                try:
                    # the live-write gate: every check again on data read now, one sender per plan, the ping
                    with gate.opened(session, "instance_move", tenant_id, target_id=plan["target_system_id"],
                                     subject=str(plan["id"]), source=_system(session, plan["source_system_id"])
                                     if plan.get("source_system_id") else {}, approval=approval,
                                     starter=str(run["requested_by"]) if run.get("requested_by") else None,
                                     content_sha256=h,
                                     connect=_connector(session, tenant_id, plan["target_system_id"])) as target:
                        _rls(session, tenant_id)
                        why = take_before_image(session, tenant_id, plan, run_id, steps, target)
                        if why:  # no before-image, no live write
                            _finish(session, tenant_id, run_id, "failed", why, {"waves": [], **report_extra})
                            return "failed"
                        res = im.load(steps, target, DbStore(session, tenant_id, run_id), dry_run=False,
                                      waves=set(run["waves"]) if run["waves"] else None, only=only)
                except gate.LiveWriteRefused as e:
                    status = "refused" if e.code in _REFUSED_CODES else "failed"
                    _finish(session, tenant_id, run_id, status, e.detail, {"waves": [], **report_extra})
                    return status
            cleansing = None
            if ctx["cleansing"]:
                c = ctx["cleansing"]
                session.execute(text("DELETE FROM move_cleansing_log WHERE run_id = :r"), {"r": run_id})
                if c["log"]:
                    session.execute(text("""
                        INSERT INTO move_cleansing_log (tenant_id, run_id, record_key, field, old_value, new_value,
                                                        rule_id, source)
                        VALUES (:t, :r, :k, :f, :o, :n, :rule, :src)"""),
                        [{"t": tenant_id, "r": run_id, "k": x["record_key"], "f": x["field"], "o": x["old"],
                          "n": x["new"], "rule": x["rule_id"], "src": x["source"]} for x in c["log"]])
                cleansing = {"summary": c["summary"], "unfixable": c["unfixable"], "passes": c["passes"]}
            status = "stopped" if res["status"] == "stopped" else \
                ("failed" if res["status"] in ("failed", "stopped_error_rate") else "completed")
            _finish(session, tenant_id, run_id, status, res["reason"], {**report_extra, **res, "scope": ctx["scope"],
                                                                  "overwritten_in_target": (plan.get("preflight") or {}).get("overwritten_in_target", [])}, cleansing)
            return status
        except Exception as exc:  # noqa: BLE001
            log.exception("instance move run %s failed", run_id)
            session.rollback()
            _finish(session, tenant_id, run_id, "failed", str(exc)[:500], {})
            return "failed"
        finally:
            _close(conn)


def import_steps(plan: dict, ctx: dict, config: dict) -> list[dict]:
    """The plan's steps for the Admin Center route (slice L13), each with ``records``: every /upsert step, and
    every step routed to an SF import (move_order.MDF_IMPORT), its rows built as an upsert step's are, so the
    files carry what the OData route sends. Steps routed elsewhere (a module API, the archive) get no file."""
    from api.services.migration.move_order import IMPORT_ROUTE

    waves = [{**w, "steps": [{**s, "method": "upsert"} if (s.get("route") or "").startswith(IMPORT_ROUTE) else s
                             for s in w["steps"]]}
             for w in plan["plan"].get("waves", [])]
    return [{**s, "records": [kr for b in s["batches"] for kr in b]}
            for s in _steps({**plan, "plan": {**plan["plan"], "waves": waves}}, ctx, config) if s["method"] == "upsert"]


def _rebase(session: Session, tid: str, cat: dict, ids: list[str]) -> tuple[dict, str]:
    """({set: (headers, labels)}, file names) from the tenant's kept target templates ``ids`` (its own downloaded
    import templates); the first template that names a set wins."""
    from api.services.migration import sf_templates as st
    from api.services.migration.workbook_formats import read_source

    out: dict = {}
    names = []
    sets = st.writable_sets(cat) + [s for s, m in cat["sets"].items() if not m.get("upsertable")]
    for i in ids:
        row = session.execute(text("SELECT filename, content FROM target_templates WHERE CAST(id AS text) = :i "
                                   "AND tenant_id = :t"), {"i": str(i).lower(), "t": tid}).first()
        if row is None:
            raise ValueError(f"Target template {i} not found.")
        src = read_source(bytes(row[1]), row[0])
        for k, v in st.rebase_headers(cat, sets, [(n, list(r)) for n, r in src.sheets]).items():
            out.setdefault(k, v)
        names.append(row[0])
    return out, ", ".join(names)


IMPORT_PREFIX = "move-import/"


@celery_app.task(name="workers.tasks.run_instance_move.import_files_move", **_OPTS)
def import_files_move(self, tenant_id: str, plan_id: str, rebase_template_ids: Optional[list[str]] = None,
                      date_format: str = "%Y-%m-%d") -> str:
    """Write the plan's SF import CSVs (export.sf_import_files) to storage and their summary to
    move_plans.import_files. Reads the stored source and the destination's cached catalogue; nothing is sent to
    either system: validating and importing the files in Admin Center is the customer's action."""
    import hashlib

    from api.config import settings
    from api.services.migration.export import sf_import_files
    from api.services import sf_target_rules_store
    from api.services.migration.move_order import IMPORT_ROUTE
    from api.services.storage import upload_file
    from sap.sf_target_rules import generate

    engine = get_sync_engine()
    with Session(engine) as session:
        _rls(session, tenant_id)
        plan = _plan_row(session, plan_id)
        try:
            cat = _target_catalogue(session, tenant_id, plan["target_system_id"])
            if cat is None:
                raise ValueError("The destination's $metadata has not been read yet. Run the pre-flight first.")
            if not (plan.get("plan") or {}).get("waves"):
                raise ValueError("The plan has not been built yet.")
            rebase, names = _rebase(session, tenant_id, cat, list(rebase_template_ids or []))
            ctx = _prepare(session, engine, tenant_id, plan)
            _rls(session, tenant_id)
            config = ((plan.get("preflight") or {}).get("config_lists")) or {}
            # the target rules check the files' rows (cached catalogue and values only: nothing is read from the target)
            cached = session.execute(sf_target_rules_store.CACHE_SQL,
                                     {"t": tenant_id, "s": str(plan["target_system_id"])}).first()
            values = sf_target_rules_store.values_of(cached[2], cached[1]) if cached else None
            params = sf_target_rules_store.load(session, tenant_id, plan["target_system_id"])["params"] or {}
            data, summary = sf_import_files(cat, import_steps(plan, ctx, config), rebase=rebase, rebase_file=names,
                                            date_format=date_format, rules=generate(cat, params)["rules"],
                                            values=values)
            sha = hashlib.sha256(data).hexdigest()
            obj = f"{IMPORT_PREFIX}{tenant_id}/{plan_id}/{sha}.zip"
            upload_file(settings.minio_bucket_uploads, obj, data, "application/zip")
            result = {"status": "completed", **summary, "sha256": sha, "object": obj, "date_format": date_format,
                      "no_file": [{"entity": s["entity"], "route": s.get("route")}
                                  for w in plan["plan"]["waves"] for s in w["steps"]
                                  if s.get("route") and not s["route"].startswith(IMPORT_ROUTE)],
                      "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        except Exception as exc:  # noqa: BLE001 - stored for the caller, no trace
            log.exception("instance move import files %s failed", plan_id)
            result = {"status": "failed", "reason": str(exc)[:500]}
        _rls(session, tenant_id)
        session.execute(text("UPDATE move_plans SET import_files = CAST(:p AS jsonb) WHERE id = :id"),
                        {"p": json.dumps(result, default=str), "id": plan_id})
        session.commit()
    return result["status"]


# ── reconciliation, before-image and undo (slice L8, api/services/migration/reconcile.py) ─────────────────


def _catalogue(session: Session, tid: str, system_id, conn) -> dict:
    """The target's catalogue through the $metadata cache (one GET, a 304 when unchanged)."""
    from api.services import sf_catalogue_cache
    from sap.successfactors import catalogue

    doc, _, _ = sf_catalogue_cache.metadata(session, tid, system_id, conn)
    _rls(session, tid)
    if not doc:
        raise ValueError("the target returned no $metadata")
    return catalogue(doc)


def _load_steps(steps: list[dict]) -> list[dict]:
    return [s for s in steps if s["method"] == "upsert" and s.get("pass", 1) == 1 and any(s.get("batches") or ())]


def take_before_image(session: Session, tid: str, plan: dict, run_id: str, steps: list[dict], conn) -> Optional[str]:
    """Read and store the target's rows the live run is about to write, for every planned record whose image is
    not stored yet (the first image of a plan wins). Returns the stop reason, or None. Reads only."""
    from api.services.migration import reconcile as rc

    try:
        cat = _catalogue(session, tid, plan["target_system_id"], conn)
        for s in _load_steps(steps):
            e = s["entity"]
            taken = {k for (k,) in session.execute(text(
                "SELECT image_key FROM move_before_images WHERE plan_id = :p AND entity = :e"),
                {"p": str(plan["id"]), "e": e}).all()}
            keys, types = rc.keys_of(cat, e), rc.types_of(cat, e)
            todo = [r for b in s["batches"] for _, r in b
                    if rc.image_key(cat, e, rc.sf_key(r, keys, types)) not in taken]
            if not todo:
                continue
            images = rc.before_image(e, cat, todo, rc.reread(conn, e, cat, rc.people_of(cat, e, todo)))
            session.execute(text("""INSERT INTO move_before_images (tenant_id, plan_id, run_id, entity, image_key, rows)
                                    VALUES (:t, :p, :r, :e, :k, CAST(:rows AS jsonb))
                                    ON CONFLICT (plan_id, entity, image_key) DO NOTHING"""),
                            [{"t": tid, "p": str(plan["id"]), "r": run_id, "e": e, "k": k,
                              "rows": json.dumps(v, default=str)} for k, v in images.items()])
            session.commit()
            _rls(session, tid)
    except Exception:  # noqa: BLE001 - the message can carry the credential
        log.exception("instance move run %s: before-image not read", run_id)
        session.rollback()
        _rls(session, tid)
        return "The target's before-image could not be read, so nothing was sent."
    return None


def _images(session: Session, plan_id: str) -> dict[str, dict[str, list[dict]]]:
    out: dict[str, dict[str, list[dict]]] = {}
    for e, k, rows in session.execute(text("SELECT entity, image_key, rows FROM move_before_images WHERE plan_id = :p"),
                                      {"p": plan_id}).all():
        out.setdefault(e, {})[k] = rows
    return out


def _undo_approval_hash(session: Session, run: dict) -> str:
    """The approval hash an undo run needs: bound to its reconciliation and that reconciliation's undo plan."""
    recon = str((run.get("report") or {}).get("undo_of"))
    res = session.execute(text("SELECT result FROM move_reconciliations WHERE id = :i"), {"i": recon}).scalar() or {}
    from api.services.migration.reconcile import undo_approval_hash

    return undo_approval_hash(recon, (res.get("undo") or {}).get("hash"))


def _run_undo(session: Session, tid: str, run: dict, plan: dict) -> str:
    """An undo run: the reconciliation's undo plan as restore and delete steps, through ``im.load`` (a live run
    pings first and was gated by check_safety and the undo's own four-eyes approval above)."""
    from api.services.migration import reconcile as rc

    run_id = str(run["id"])
    conn = None
    try:
        recon = str((run.get("report") or {}).get("undo_of"))
        res = session.execute(text("SELECT result FROM move_reconciliations WHERE id = :i AND status = 'completed'"),
                              {"i": recon}).scalar()
        plans = ((res or {}).get("undo") or {}).get("entities")
        if not plans:
            _finish(session, tid, run_id, "refused", "The reconciliation has no undo plan.", {})
            return "refused"
        if run["dry_run"]:
            conn, why = _connect(session, tid, plan["target_system_id"])
            if why:
                _finish(session, tid, run_id, "failed", why, {})
                return "failed"
            cat = _catalogue(session, tid, plan["target_system_id"], conn)
            steps = rc.undo_steps(plans, _images(session, str(plan["id"])), cat)
            out = im.load(steps, None, DbStore(session, tid, run_id), dry_run=True)
        else:
            from api.services import live_write_gate as gate

            approval, h = _move_approval(session, plan, run)
            _rls(session, tid)
            try:
                # the live-write gate, with the undo's own approval (it deletes what the load added)
                with gate.opened(session, "instance_move", tid, target_id=plan["target_system_id"],
                                 subject=str(plan["id"]), source=_system(session, plan["source_system_id"])
                                 if plan.get("source_system_id") else {}, approval=approval,
                                 starter=str(run["requested_by"]) if run.get("requested_by") else None,
                                 content_sha256=h,
                                 connect=_connector(session, tid, plan["target_system_id"])) as target:
                    _rls(session, tid)
                    cat = _catalogue(session, tid, plan["target_system_id"], target)
                    steps = rc.undo_steps(plans, _images(session, str(plan["id"])), cat)
                    out = im.load(steps, target, DbStore(session, tid, run_id), dry_run=False)
            except gate.LiveWriteRefused as e:
                status = "refused" if e.code in _REFUSED_CODES else "failed"
                _finish(session, tid, run_id, status, e.detail, {})
                return status
        status = "stopped" if out["status"] == "stopped" else \
            ("failed" if out["status"] in ("failed", "stopped_error_rate") else "completed")
        _finish(session, tid, run_id, status, out["reason"], {**(run.get("report") or {}), **out})
        return status
    except Exception as exc:  # noqa: BLE001
        log.exception("instance move undo %s failed", run_id)
        session.rollback()
        _finish(session, tid, run_id, "failed", str(exc)[:500], {})
        return "failed"
    finally:
        _close(conn)


_STATUS_SQL = """SELECT DISTINCT ON (s.entity, s.record_key) s.entity, s.record_key, s.status, s.http_code, s.message
    FROM move_record_status s JOIN move_runs r ON r.id = s.run_id
   WHERE r.plan_id = :p AND r.dry_run = false AND r.kind <> 'undo'
   ORDER BY s.entity, s.record_key, s.updated_at DESC"""


@celery_app.task(name="workers.tasks.run_instance_move.reconcile_move", **_OPTS)
def reconcile_move(self, tenant_id: str, recon_id: str) -> str:
    """Re-read what the plan sends from the target (every effective-dated slice, filtered to the loaded people),
    compare by the catalogue key and Edm type, store the per-record report, build the undo plan from the
    before-images, plus the three DQS. GETs only."""
    from api.services.migration import reconcile as rc

    engine = get_sync_engine()
    with Session(engine) as session:
        _rls(session, tenant_id)
        plan_id = session.execute(text("SELECT plan_id FROM move_reconciliations WHERE id = :i"), {"i": recon_id}).scalar()
        plan = _plan_row(session, str(plan_id))
        conn = None
        result: dict[str, Any] = {"entities": [], "dqs": None}
        status = "completed"
        try:
            ctx = _prepare(session, engine, tenant_id, plan)
            _rls(session, tenant_id)
            conn, why = _connect(session, tenant_id, plan["target_system_id"])
            why = why or im.auth_preflight(conn)
            if why:
                raise ValueError(why)
            cat = _catalogue(session, tenant_id, plan["target_system_id"], conn)
            status_of: dict[str, dict[str, dict]] = {}
            for r in session.execute(text(_STATUS_SQL), {"p": str(plan_id)}).mappings():
                status_of.setdefault(r["entity"], {})[r["record_key"]] = dict(r)
            images = _images(session, str(plan_id))
            session.execute(text("DELETE FROM move_recon_records WHERE recon_id = :i"), {"i": recon_id})
            config = ((plan.get("preflight") or {}).get("config_lists")) or {}
            undo = []
            for s in _load_steps(_steps(plan, ctx, config)):
                e = s["entity"]
                sent = [kr for b in s["batches"] for kr in b]
                target = rc.reread(conn, e, cat, rc.people_of(cat, e, [r for _, r in sent]))
                summary, rows = rc.reconcile_records(e, sent, target, cat, status_of.get(e))
                result["entities"].append(summary)
                if e == "TimeAccount" and sent:  # balances per account type, GET only ([G] p.797, slice L10c)
                    result["balances"] = im.read_balances(conn, [r for _, r in sent], ctx["frames"])
                _rls(session, tenant_id)
                session.execute(text("""INSERT INTO move_recon_records (tenant_id, recon_id, entity, record_key, sf_key,
                        sent_status, http_code, message, found, diff_fields)
                        VALUES (:t, :i, :e, :k, :sk, :st, :c, :m, :f, :d)"""),
                    [{"t": tenant_id, "i": recon_id, "e": e, "k": x["record_key"], "sk": x["sf_key"],
                      "st": x["sent_status"], "c": x["http_code"], "m": (x["message"] or "")[:2000], "f": x["found"],
                      "d": x["diff_fields"]} for x in rows])
                # ponytail: the undo plan holds every key it touches (the approval binds to them); a set of
                # millions of keys would want them in a table
                undo.append(rc.undo_plan(e, cat, s["wave"], [x["sf_key"] for x in rows], images.get(e, {})))
            result["undo"] = {"entities": undo, "hash": rc.undo_hash(undo)}
            failed = sum(x["failed_in_load"] for x in result["entities"])
            c = ctx["cleansing"]
            result["dqs"] = im.dqs_block(c["before_results"] if c else None, c["after_results"] if c else None, None,
                                         ctx["weights"], len(c["log"]) if c else 0, failed)
            if not c:
                result["dqs"] = im.dqs_block(ctx["check"](ctx["frames"]), None, None, ctx["weights"], 0, failed)
        except Exception as exc:  # noqa: BLE001
            log.exception("instance move reconcile %s failed", recon_id)
            session.rollback()
            status, result["reason"] = "failed", str(exc)[:500]
        finally:
            _close(conn)
        _rls(session, tenant_id)
        session.execute(text("UPDATE move_reconciliations SET status = :s, result = CAST(:r AS jsonb) WHERE id = :i"),
                        {"s": status, "r": json.dumps(result, default=str), "i": recon_id})
        session.commit()
    return status
