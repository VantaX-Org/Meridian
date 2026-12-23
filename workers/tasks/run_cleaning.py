"""Celery task: run cleaning detection after check suite completes.

Enqueued by run_checks.py after checks complete successfully.
A cleaning failure must never affect the analysis result stored in findings.
"""

import json
import logging
import traceback

from sqlalchemy import text
from sqlalchemy.orm import Session

from workers.celery_app import celery_app
from workers.db import get_sync_engine

from api.services import app_links

logger = logging.getLogger("meridian.worker.cleaning")


def _clear_prior(session, tenant_id, version_id, object_type) -> None:
    """Delete what an earlier run of this version+object proposed and nobody has progressed."""
    session.execute(
        text(
            "DELETE FROM cleaning_queue WHERE tenant_id = :tid "
            "AND version_id = :vid AND object_type = :ot AND status = 'detected'"
        ),
        {"tid": tenant_id, "vid": version_id, "ot": object_type},
    )
    session.execute(
        text(
            "DELETE FROM dedup_candidates WHERE tenant_id = :tid "
            "AND object_type = :ot AND status = 'pending'"
        ),
        {"tid": tenant_id, "ot": object_type},
    )


def _norm_context(tenant_id, version_id):
    """The unit table, templates and word list for this run; None when MERIDIAN_NORMALISE is off or they cannot be
    loaded (the run then behaves as before Wave 2)."""
    from api.config import settings
    if not settings.normalise:
        return None
    try:
        from api.services.normalisation import load_context
        with Session(get_sync_engine()) as session:
            session.execute(text("SET app.tenant_id = :tid"), {"tid": str(tenant_id)})
            system_id = session.execute(
                text("SELECT metadata->>'system_id' FROM analysis_versions WHERE id = CAST(:v AS uuid)"),
                {"v": str(version_id)}).scalar()
            return load_context(session, str(tenant_id), system_id)
    except Exception as e:
        logger.warning(f"normalisation context not loaded (non-fatal): {e}")
        return None


def _save_norm_run(tenant_id, version_id, object_type, norm) -> None:
    if norm is None or not norm.stats:
        return
    try:
        from api.services.normalisation import save_run
        with Session(get_sync_engine()) as session:
            session.execute(text("SET app.tenant_id = :tid"), {"tid": str(tenant_id)})
            save_run(session, str(tenant_id), str(version_id), object_type, norm.stats)
            session.commit()
    except Exception as e:
        logger.warning(f"normalisation run summary not saved (non-fatal): {e}")


@celery_app.task(bind=True, name="workers.tasks.run_cleaning.run_cleaning",
                 soft_time_limit=1800, time_limit=2100)
def run_cleaning(self, version_id: str, tenant_id: str, object_type: str, parquet_path: str):
    """Detect cleaning candidates for a completed analysis run."""
    logger.info(f"run_cleaning started: version_id={version_id}, object_type={object_type}")
    from api.middleware.licence import licensed_modules_of
    if not licensed_modules_of([object_type]):
        logger.warning(f"run_cleaning {version_id}: {object_type} is not licensed, nothing detected")
        return {"version_id": version_id, "candidates": 0, "skipped": "not licensed"}

    try:
        # Load the module's records (flat upload or extraction bundle)
        from workers.dataset import load_module_frame
        df = load_module_frame(parquet_path, object_type)
        logger.info(f"Loaded DataFrame for cleaning: {len(df)} rows")

        # Run cleaning detection
        from api.services.cleaning_engine import CleaningEngine
        engine = CleaningEngine()
        norm = _norm_context(tenant_id, version_id)
        candidates = engine.detect_candidates(df, object_type, version_id, tenant_id, norm)
        _save_norm_run(tenant_id, version_id, object_type, norm)

        # HR: the extract keeps full history, but fixes and clean-up are for active employees only.
        if candidates:
            from checks import record_context
            from sap.ddic import get_dictionary
            from workers.dataset import load_dataset
            frames = load_dataset(parquet_path, get_dictionary("s4hana"), [object_type],
                                  tables={"EMPJOBHIST", "EMPEMPLOYMENT"})[0]
            index = record_context.employee_index(frames)
            if index:
                candidates, dropped = record_context.drop_inactive(
                    candidates, index, record_context.person_users(frames))
                logger.info(f"run_cleaning {version_id}: {dropped} candidates for inactive employees skipped")
            else:
                from sap.extraction_plan import MODULES_BY_SYSTEM
                if object_type in MODULES_BY_SYSTEM["successfactors"]:
                    logger.warning(f"run_cleaning {version_id}: no employee index for {object_type} "
                                   "(EMPJOBHIST missing or empty); the active-only filter dropped nothing")

        db_engine = get_sync_engine()
        if not candidates:
            # a re-run that finds nothing must still clear what the earlier run left behind
            with Session(db_engine) as session:
                session.execute(text("SET app.tenant_id = :tid"), {"tid": str(tenant_id)})
                _clear_prior(session, tenant_id, version_id, object_type)
                session.commit()
            logger.info(f"run_cleaning complete: version_id={version_id}, candidates=0")
            return {"version_id": version_id, "candidates": 0}

        # Bulk insert into cleaning_queue
        with Session(db_engine) as session:
            session.execute(text("SET app.tenant_id = :tid"), {"tid": str(tenant_id)})

            # Golden record batch lookup — one query, not per-record
            record_keys = list({c['record_key'] for c in candidates})
            golden_map: dict[str, dict] = {}
            if record_keys:
                # Batch in groups of 500 to avoid query size limits
                for batch_start in range(0, len(record_keys), 500):
                    batch = record_keys[batch_start:batch_start + 500]
                    placeholders = ', '.join(f':k{i}' for i in range(len(batch)))
                    params = {'tid': tenant_id, 'domain': object_type}
                    params.update({f'k{i}': k for i, k in enumerate(batch)})
                    result = session.execute(text(f"""
                        SELECT sap_object_key, id, golden_fields
                        FROM master_records
                        WHERE tenant_id = :tid
                          AND domain = :domain
                          AND status = 'golden'
                          AND sap_object_key IN ({placeholders})
                    """), params)
                    for row in result.fetchall():
                        golden_map[row[0]] = {'id': str(row[1]), 'golden_fields': row[2] or {}}

            # Link each candidate to its golden record (candidates are record-level,
            # so there is no single field value to carry)
            for c in candidates:
                gr = golden_map.get(c['record_key'])
                c['golden_record_id'] = gr['id'] if gr else None
                c['golden_field_value'] = None

            # Idempotency: a re-run of checks re-enqueues run_cleaning for the same
            # version+object_type. Clear prior auto-detected rows first so we don't
            # double-insert (ponytail: delete-before-insert, like run_migration.py;
            # status filter preserves rows a steward has already progressed).
            _clear_prior(session, tenant_id, version_id, object_type)

            # Steward pair decisions survive reruns: do_not_match pairs are never re-proposed,
            # always_match pairs are proposed even when the detector misses them.
            from api.services.merge_explain import drop_blocked_pairs
            blocked = {(r[0], r[1]) for r in session.execute(
                text("SELECT key_lo, key_hi FROM mdm_pair_constraints WHERE tenant_id = :tid "
                     "AND domain = :ot AND kind = 'do_not_match'"),
                {"tid": tenant_id, "ot": object_type})}
            candidates = drop_blocked_pairs(candidates, blocked)

            for c in candidates:
                # Separate dedup candidates
                if c.get("category") == "dedup" and c.get("merge_preview"):
                    # Insert into dedup_candidates
                    keys = c["record_key"].split("|")
                    key_a = keys[0] if len(keys) > 0 else ""
                    key_b = keys[1] if len(keys) > 1 else ""
                    session.execute(
                        text("""
                            INSERT INTO dedup_candidates (
                                id, tenant_id, object_type, record_key_a, record_key_b,
                                match_score, match_method, match_fields, status
                            ) VALUES (
                                gen_random_uuid(), :tid, :ot, :ka, :kb,
                                :score, :method, CAST(:fields AS jsonb), 'pending'
                            )
                        """),
                        {
                            "tid": tenant_id,
                            "ot": c["object_type"],
                            "ka": key_a,
                            "kb": key_b,
                            "score": c["confidence"],
                            "method": c.get("match_method", "fuzzy"),
                            "fields": json.dumps(c.get("match_fields", {})),
                        },
                    )

                # Insert all candidates into cleaning_queue
                session.execute(
                    text("""
                        INSERT INTO cleaning_queue (
                            id, tenant_id, rule_id, object_type, status, confidence,
                            record_key, record_data_before, record_data_after,
                            merge_preview, priority, version_id,
                            golden_record_id, golden_field_value, check_id, field
                        ) VALUES (
                            gen_random_uuid(), :tid, :rid, :ot, 'detected', :conf,
                            :rk, CAST(:before AS jsonb), CAST(:after AS jsonb),
                            CAST(:mp AS jsonb), :pri, :vid,
                            CAST(:grid AS uuid), :gfv, :check_id, :field
                        )
                    """),
                    {
                        "tid": tenant_id,
                        "rid": c.get("rule_id"),
                        "ot": c["object_type"],
                        "conf": c["confidence"],
                        "rk": c["record_key"],
                        "before": json.dumps(c.get("record_data_before") or {}),
                        "after": json.dumps(c.get("record_data_after") or {}),
                        "mp": json.dumps(c.get("merge_preview") or {}),
                        "pri": c.get("priority", 50),
                        "vid": version_id,
                        "grid": c.get("golden_record_id"),
                        "gfv": c.get("golden_field_value"),
                        # the issue this proposal fixes (worklist record panel): the check when the
                        # candidate names one, the field when it changes exactly one
                        "check_id": c.get("check_id"),
                        "field": c.get("field") or (next(iter(c["record_data_after"]))
                                                    if len(c.get("record_data_after") or {}) == 1 else None),
                    },
                )

            session.execute(
                text("""
                    INSERT INTO dedup_candidates (id, tenant_id, object_type, record_key_a, record_key_b,
                                                  match_score, match_method, match_fields, status)
                    SELECT gen_random_uuid(), p.tenant_id, p.domain, p.key_lo, p.key_hi, 100, 'always_match',
                           '{}'::jsonb, 'pending'
                      FROM mdm_pair_constraints p
                     WHERE p.tenant_id = :tid AND p.domain = :ot AND p.kind = 'always_match'
                       AND NOT EXISTS (SELECT 1 FROM dedup_candidates d
                                        WHERE d.tenant_id = p.tenant_id AND d.object_type = p.domain
                                          AND ((d.record_key_a = p.key_lo AND d.record_key_b = p.key_hi)
                                            OR (d.record_key_a = p.key_hi AND d.record_key_b = p.key_lo)))
                """),
                {"tid": tenant_id, "ot": object_type},
            )
            session.commit()

        # Create notification for cleaning candidates
        try:
            from api.services.notifications import create_notification_sync
            with Session(db_engine) as notif_session:
                notif_session.execute(text("SET app.tenant_id = :tid"), {"tid": str(tenant_id)})
                create_notification_sync(
                    tenant_id=tenant_id,
                    user_id=None,
                    type="cleaning",
                    title=f"{len(candidates)} cleaning items need review",
                    body=f"Cleaning detection found {len(candidates)} candidates for {object_type}.",
                    link=app_links.work(filter="proposed"),
                    session=notif_session,
                )
                notif_session.commit()
        except Exception as e:
            logger.warning(f"Failed to create cleaning notification (non-fatal): {e}")

        # Populate stewardship queue so stewards see items immediately
        try:
            from workers.tasks.populate_stewardship_queue import populate_queue
            populate_queue.delay()
            logger.info(f"Enqueued populate_stewardship_queue for tenant_id={tenant_id}")
        except Exception as e:
            logger.warning(f"Failed to enqueue populate_stewardship_queue (non-fatal): {e}")

        logger.info(f"run_cleaning complete: version_id={version_id}, candidates={len(candidates)}")
        return {"version_id": version_id, "candidates": len(candidates)}

    except Exception as e:
        # Cleaning failure must never affect analysis results
        logger.error(f"run_cleaning failed (non-fatal): {traceback.format_exc()}")
        return {"version_id": version_id, "candidates": 0, "error": str(e)}
