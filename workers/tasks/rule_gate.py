"""Precision gate and intent check tasks (docs/phase2/W5-scale-aletheia-spec.md section 10).

``draw_sample`` and ``build_intent`` load the newest stored version of the rule's module, take a checks slot (the same
advisory locks as ``run_checks``, so a sample never runs next to a full analysis in the worker's memory) and write
samples and tests. ``reassess`` runs daily: it grandfathers once, asks for a fresh sample of every provisional rule that
now flags enough records and renews the suppression of the rest. Every task sets the tenant before any query, is
idempotent and answers ``{"status": "disabled"}`` when the gate is off.
"""
from __future__ import annotations

import logging
from contextlib import contextmanager

from sqlalchemy import text

from workers.celery_app import celery_app
from workers.db import get_sync_engine, tenant_session

logger = logging.getLogger("meridian.rule_gate")

_SLOT_WAIT_S = 60
_SLOT_RETRIES = 120  # about two hours of waiting behind a full analysis
_NOT_YET_COMMITTED_RETRIES = 3


@contextmanager
def checks_slot(engine):
    """Hold one of the ``run_checks`` slots (session advisory locks, freed by Postgres if the worker dies); yields
    True when taken, False when every slot is busy."""
    from workers.tasks.run_checks import _CHECKS_SLOTS, _SLOT_KEY

    lock = engine.connect()
    slot = None
    try:
        slot = next((k for k in (f"{_SLOT_KEY}{i}" for i in range(_CHECKS_SLOTS))
                     if lock.execute(text("SELECT pg_try_advisory_lock(hashtext(:k))"), {"k": k}).scalar()), None)
        yield slot is not None
    finally:
        try:
            lock.execute(text("SELECT pg_advisory_unlock_all()"))
        finally:
            lock.close()


def _rule_for(review: dict) -> dict:
    """The body of a candidate as a rule the engine can run (an id and the keys a result needs)."""
    body = review["rule_body"]
    return {"severity": "medium", "dimension": "validity", "message": body.get("message") or "", **body,
            "id": review.get("rule_id") or body.get("id") or f"GATE-{review['id'][:8]}", "module": review["module"]}


def _context(engine, session, tenant_id: str, version_id: str, meta: dict, frames):
    """Live reference values and configuration frames, as ``run_checks`` gives them to a run (best effort)."""
    refs = None
    try:
        from checks.population import lookup_tables
        from workers.tasks.run_checks import _live_config_frames, _live_reference_values, snapshot_as_of

        refs = _live_reference_values(engine, tenant_id, meta)
        frames.config = _live_config_frames(engine, tenant_id, meta, lookup_tables() - set(frames.frames))
        frames.as_of = snapshot_as_of(session, meta)
    except Exception as e:  # noqa: BLE001 - the rule still runs without them
        logger.warning(f"reference context of version {version_id} not read: {e}")
    return refs


def extractor_sample(session, review: dict, n: int, seed: int) -> dict:
    """The sample of a bulk attribute acceptance (source ``extractor``): a uniform draw of the proposed values of one
    (target, method) pair, read from the run's Parquet artefact, in the shape ``failing_sample`` returns. The values
    shown are the extracted value, its span and the value already held; the artefact must be the one the review names."""
    import numpy as np
    import pyarrow.dataset as ds

    from api.config import settings
    from api.services import columnar

    body = review["rule_body"]
    row = session.execute(text("SELECT object_key, sha256, version_id::text FROM attr_extraction_runs "
                               "WHERE id = CAST(:r AS uuid) AND status = 'done'"), {"r": body.get("run_id")}).fetchone()
    out: dict = {"evaluated": False, "reason": None, "population": 0, "hits": 0, "census": False, "keys": [],
                 "grain": "object", "values": [], "strata": None}
    if row is None or not row[0] or (body.get("artefact_sha256") and row[1] != body["artefact_sha256"]):
        out["reason"] = "the extraction run or its artefact is gone or changed"
        return out
    tbl = ds.dataset(f"{settings.minio_bucket_uploads}/{row[0]}", format="parquet", filesystem=columnar.filesystem()).to_table(
        columns=["object_key", "target", "target_name", "value", "span_text", "existing_value", "confidence"],
        filter=(ds.field("target") == body["target"]) & (ds.field("method") == body["method"])
        & (ds.field("outcome") == "proposed"))
    hits = tbl.num_rows
    pick = np.arange(hits) if hits <= n else np.sort(np.random.default_rng(seed).choice(hits, size=n, replace=False))
    rows = tbl.take(pick.tolist()).to_pylist() if hits else []
    out.update(evaluated=True, population=hits, hits=hits, census=hits <= n, version_id=row[2],
               keys=[str(r["object_key"]) for r in rows],
               values=[{"value": r["value"], "span": r["span_text"], "held": r["existing_value"],
                        "confidence": r["confidence"]} for r in rows])
    return out


@celery_app.task(bind=True, name="workers.tasks.rule_gate.draw_sample", soft_time_limit=1800, time_limit=2100,
                 max_retries=None)
def draw_sample(self, tenant_id: str, review_id: str, kind: str = "sample") -> dict:
    """Draw the sample of a review from the newest stored version of its module (``kind="top_up"``: one more sample on
    a failed review, from the next seed)."""
    from api.config import settings
    from api.services import rule_gate
    from checks.runner import failing_sample

    if settings.rule_gate == "off":
        return {"status": "disabled"}
    engine = get_sync_engine()
    with checks_slot(engine) as got:
        if not got:
            raise self.retry(countdown=_SLOT_WAIT_S, max_retries=_SLOT_RETRIES)
        with tenant_session(engine, tenant_id) as session:
            try:
                review = rule_gate._fetch(session, tenant_id, review_id)
            except rule_gate.ReviewNotFound:
                if self.request.retries < _NOT_YET_COMMITTED_RETRIES:  # the caller's commit may still be on its way
                    raise self.retry(countdown=5, max_retries=_NOT_YET_COMMITTED_RETRIES) from None
                return {"status": "missing"}
            if review["status"] != "sampling":
                return {"status": "skipped", "review_status": review["status"]}
            try:
                body = rule_gate._body(session, tenant_id, review_id)
                review["rule_body"] = body
                if review["source"] == "extractor":  # no rule to run: the sample is drawn from the run's artefact
                    th = rule_gate.thresholds(session, tenant_id)
                    seed = rule_gate.seed_of(review_id) + (1 if kind == "top_up" else 0)
                    sample = extractor_sample(session, review, int(th["sample"]), seed)
                    sample["seed"] = format(rule_gate.seed_of(review_id), "016x")
                    sample["top_up"] = kind == "top_up"
                    rule_gate.fill_sample(session, tenant_id, review_id, sample,
                                          sample.get("version_id") or "00000000-0000-0000-0000-000000000000")
                    session.commit()
                    return {"status": "sampled" if sample["evaluated"] else "error", "hits": sample["hits"],
                            "sample": len(sample["keys"])}
                rule = _rule_for(review)
                latest = rule_gate.latest_version(session, tenant_id, review["module"])
                loaded = rule_gate.load_frames(session, tenant_id, latest[0], review["module"], rule) if latest else None
                if loaded is None:
                    rule_gate.fill_sample(session, tenant_id, review_id,
                                          {"evaluated": False, "reason": "no stored extraction of this module to sample"},
                                          latest[0] if latest else "00000000-0000-0000-0000-000000000000")
                    session.commit()
                    return {"status": "error"}
                assert latest is not None  # loaded came from it
                frames = loaded[0]
                refs = _context(engine, session, tenant_id, latest[0], latest[1], frames)
                th = rule_gate.thresholds(session, tenant_id)
                seed = rule_gate.seed_of(review_id) + (1 if kind == "top_up" else 0)
                sample = failing_sample(rule, frames, refs, int(th["sample"]), seed)
                sample["seed"] = format(rule_gate.seed_of(review_id), "016x")
                sample["top_up"] = kind == "top_up"
                rule_gate.fill_sample(session, tenant_id, review_id, sample, latest[0])
                session.commit()
                return {"status": "sampled", "hits": sample["hits"], "sample": len(sample["keys"])}
            except Exception as e:  # noqa: BLE001 - the reason is shown to the reviewer; it holds no record value
                from checks.base import reraise_soft_limit

                reraise_soft_limit(e)
                logger.exception("sample of review %s failed", review_id)
                session.rollback()
                session.execute(text("UPDATE rule_gate_reviews SET status = 'error', reason = :r "
                                     "WHERE id = CAST(:i AS uuid)"), {"r": f"sampling failed: {type(e).__name__}", "i": review_id})
                session.commit()
                return {"status": "error"}


@celery_app.task(bind=True, name="workers.tasks.rule_gate.build_intent", soft_time_limit=1800, time_limit=2100,
                 max_retries=None)
def build_intent(self, tenant_id: str, intent_id: str) -> dict:
    """Read the rule back in words and choose its test records (the model is not called)."""
    from api.config import settings
    from api.services import rule_gate, rule_tests
    from api.services.rule_authoring import build_tests, paraphrase

    if settings.rule_gate == "off" and not settings.rule_intent:
        return {"status": "disabled"}
    engine = get_sync_engine()
    with checks_slot(engine) as got:
        if not got:
            raise self.retry(countdown=_SLOT_WAIT_S, max_retries=_SLOT_RETRIES)
        with tenant_session(engine, tenant_id) as session:
            try:
                it = rule_tests._intent(session, tenant_id, intent_id)
            except rule_gate.ReviewNotFound:
                if self.request.retries < _NOT_YET_COMMITTED_RETRIES:
                    raise self.retry(countdown=5, max_retries=_NOT_YET_COMMITTED_RETRIES) from None
                return {"status": "missing"}
            if it["status"] != "building":
                return {"status": "skipped", "intent_status": it["status"]}
            try:
                body = rule_gate._json(session.execute(text(
                    "SELECT rule_body FROM rule_intent_checks WHERE id = CAST(:i AS uuid)"), {"i": intent_id}).scalar())
                rule = {"severity": "medium", "dimension": "validity", "message": "", **body,
                        "id": body.get("id") or f"INTENT-{intent_id[:8]}", "module": it["module"]}
                latest = rule_gate.latest_version(session, tenant_id, it["module"])
                loaded = rule_gate.load_frames(session, tenant_id, latest[0], it["module"], rule) if latest else None
                if loaded is None:
                    session.execute(text("UPDATE rule_intent_checks SET status = 'error' WHERE id = CAST(:i AS uuid)"),
                                    {"i": intent_id})
                    session.commit()
                    return {"status": "error"}
                assert latest is not None  # loaded came from it
                frames, dictionary = loaded
                refs = _context(engine, session, tenant_id, latest[0], latest[1], frames)
                tests = build_tests(rule, frames, per_side=int(settings.rule_intent_tests),
                                    seed=rule_gate.seed_of(intent_id), refs=refs)
                rule_tests.fill(session, tenant_id, intent_id, paraphrase(rule, dictionary), tests, latest[0])
                session.commit()
                return {"status": "built", "tests": len(tests)}
            except Exception as e:  # noqa: BLE001
                from checks.base import reraise_soft_limit

                reraise_soft_limit(e)
                logger.exception("intent check %s failed", intent_id)
                session.rollback()
                session.execute(text("UPDATE rule_intent_checks SET status = 'error' WHERE id = CAST(:i AS uuid)"),
                                {"i": intent_id})
                session.commit()
                return {"status": "error"}


def _reassess_tenant(session, tenant_id: str) -> dict:
    """Grandfather once; then for each provisional review: a fresh sample when its rule now flags at least
    ``min_evidence`` records in the newest run, else renew the suppression."""
    from api.services import rule_gate

    out = {"grandfathered": rule_gate.ensure_grandfathered(session), "resampled": 0, "renewed": 0}
    th = rule_gate.thresholds(session, tenant_id)
    for rv in session.execute(text(
            "SELECT id::text AS id, source, source_ref, module, rule_id, rule_body FROM rule_gate_reviews "
            "WHERE tenant_id = CAST(:t AS uuid) AND status = 'provisional' AND rule_id IS NOT NULL"),
            {"t": str(tenant_id)}).fetchall():
        hits = session.execute(text(
            "SELECT f.affected_count FROM findings f JOIN analysis_versions av ON av.id = f.version_id "
            "WHERE f.tenant_id = CAST(:t AS uuid) AND f.check_id = :c ORDER BY av.run_at DESC LIMIT 1"),
            {"t": str(tenant_id), "c": rv.rule_id}).scalar()
        if hits is not None and int(hits) >= int(th["min_evidence"]):
            cand = rule_gate.Candidate(rv.source, rv.source_ref, rv.module, rv.rule_id, rule_gate._json(rv.rule_body))
            review = rule_gate.open_review(session, tenant_id, cand)
            rule_gate.notify_open(session, tenant_id, review)
            out["resampled"] += 1
        else:
            rule_gate._suppress(session, tenant_id, rv.rule_id, th["provisional_days"])
            out["renewed"] += 1
    return out


@celery_app.task(bind=True, name="workers.tasks.rule_gate.reassess", soft_time_limit=3600, time_limit=3900)
def reassess(self) -> dict:
    from api.config import settings

    if settings.rule_gate == "off":
        return {"status": "disabled"}
    engine = get_sync_engine()
    with tenant_session(engine, "00000000-0000-0000-0000-000000000000") as session:
        tenants = [str(r[0]) for r in session.execute(text("SELECT id FROM tenants")).fetchall()]
    done = 0
    for tid in tenants:
        try:
            with tenant_session(engine, tid) as session:
                _reassess_tenant(session, tid)
                session.commit()
            done += 1
        except Exception:  # noqa: BLE001 - one tenant never stops the others
            logger.exception("rule gate reassessment failed for tenant %s", tid)
    return {"status": "done", "tenants": len(tenants), "done": done}
