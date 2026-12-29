"""Hard delete of one analysis version and everything keyed to it.

Archiving (api/routes/versions.py) only hides a version. This is the irreversible
step behind the retention policy (api/services/retention.py), the nightly worker
(workers/tasks/purge_expired.py) and DELETE /api/v1/versions/{id}.

Order of work, all deterministic:

1. Refuse when the version still has open work (stewardship items not resolved,
   cleaning items not finished, write-back requests waiting or approved but not
   applied). Nothing is deleted; the purge_log row records ``blocked_reason``.
2. In one transaction, delete the version's rows from every version-keyed table,
   children before parents (``DELETE_ORDER``), unlink the tenant assets that
   merely point at the version (``UNLINK``), then the version row itself. Write
   the purge_log row and an audit_log row in the same transaction.
3. After the commit, remove the parquet prefix and the report objects. Storage is
   not transactional: a failure there is written back onto the purge_log row
   (``storage_errors``) instead of failing the request, since the rows are gone.

Golden records, learned rules, glossary terms, contracts, exceptions, remediation
batches and the tenant's own rules are tenant assets and are never deleted here;
where one of them points at the version, the pointer is cleared.

Record issues (api/services/record_issues.py) are tenant-wide lifecycle rows. One
whose ``last_seen_version`` is the purged version is deleted when it is closed
(``CLOSED_ISSUE_STATUSES``); when it is still open its ``last_seen_version`` (and a
``first_seen_version`` that also points here) moves to the newest remaining version
of the same system, and when no such version exists the purge is blocked.

Every DELETE and UPDATE carries ``tenant_id = :t`` as well as the version predicate;
row-level security is the second line, never the only one. Storage keys read from
version metadata are honoured only under this tenant's own prefixes; anything else
is skipped and listed as ``skipped_untrusted_key`` on the purge_log row.

A legal hold (api/services/legal_hold.py) on the version or the tenant blocks the purge the same way, ``force`` or not.

``dry_run=True`` runs the same checks and counts the same rows but commits only
the purge_log row.
"""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass, field
from typing import Any, Optional

from sqlalchemy import text

from api.middleware.cache import mark_work_changed

logger = logging.getLogger("meridian.purge")

# Record issue lifecycle (record_issues.status, migration 048): open ones survive a purge.
OPEN_ISSUE_STATUSES: tuple[str, ...] = ("open", "in_progress")
CLOSED_ISSUE_STATUSES: tuple[str, ...] = ("resolved", "accepted")
_OPEN_ISSUES = "status IN ('open', 'in_progress')"
# The newest remaining version of each system (uploads are system "upload"), looked up once per purge by
# _with_newest() into :ns_scopes / :ns_ids. A per-row subquery here re-read analysis_versions' metadata for every
# issue and ran for hours on a 2.5M-issue run.
_HAS_OTHER_VERSION = "scope = ANY(CAST(:ns_scopes AS text[]))"
_NEWEST_OTHER_VERSION = "(CAST(:ns_ids AS uuid[]))[array_position(CAST(:ns_scopes AS text[]), scope)]"
_NEWEST_SQL = (
    "SELECT DISTINCT ON (scope) scope, CAST(id AS text) FROM ("
    "SELECT COALESCE(metadata->>'system_id', 'upload') AS scope, id, run_at FROM analysis_versions "
    "WHERE tenant_id = :t AND id <> :v) x ORDER BY scope, run_at DESC NULLS LAST, id"
)
_VERSION_FINDINGS = "SELECT id FROM findings WHERE tenant_id = :t AND version_id = :v"
_VERSION_RUNS = "(SELECT id FROM migration_runs WHERE tenant_id = :t AND source_version_id = :v)"

# (table, where-clause) deleted in this order. Children first so no foreign key
# without ON DELETE CASCADE can stop the transaction:
#   write_back_log -> findings; exceptions -> findings (unlinked, see UNLINK);
#   finding_records, finding_root_causes -> findings' version; the rest -> the version.
# Every clause names the tenant as well as the version (RLS is the second line).
DELETE_ORDER: tuple[tuple[str, str], ...] = (
    ("write_back_log", f"tenant_id = :t AND (version_id = :v OR finding_id IN ({_VERSION_FINDINGS}))"),
    ("work_records", "tenant_id = :t AND version_id = :v"),
    ("work_counts", "tenant_id = :t AND version_id = :v"),  # emptied by work_records' triggers (migration 108)
    ("work_groups", "tenant_id = :t AND version_id = :v"),
    ("finding_records", "tenant_id = :t AND version_id = :v"),
    ("finding_root_causes", "tenant_id = :t AND version_id = :v"),
    ("findings", "tenant_id = :t AND version_id = :v"),
    ("config_matches", "tenant_id = :t AND version_id = :v"),
    ("config_impact_results", "tenant_id = :t AND version_id = :v"),
    ("impact_records", "tenant_id = :t AND version_id = :v"),
    ("data_duplicates", "tenant_id = :t AND version_id = :v"),
    ("data_anomalies", "tenant_id = :t AND version_id = :v"),
    ("data_relationships", "tenant_id = :t AND version_id = :v"),
    ("field_dependencies", "tenant_id = :t AND version_id = :v"),
    ("field_profiles", "tenant_id = :t AND version_id = :v"),
    ("field_shift_anomalies", "tenant_id = :t AND version_id = :v"),
    ("learned_monitor_breaks", "tenant_id = :t AND version_id = :v"),
    ("table_profiles", "tenant_id = :t AND version_id = :v"),
    ("analysis_run_steps", "tenant_id = :t AND version_id = :v"),
    ("record_fixes", "tenant_id = :t AND version_id = :v"),
    ("proven_cost_results", "tenant_id = :t AND version_id = :v"),
    ("process_derivations", "tenant_id = :t AND version_id = :v"),
    ("process_variants", "tenant_id = :t AND version_id = :v"),
    ("record_hashes", "tenant_id = :t AND version_id = :v"),
    ("insight_feedback", "tenant_id = :t AND run_id = CAST(:v AS text)"),
    # closed issues whose last evidence lived only in this version (their events cascade);
    # an open one goes too only when no other version of its system remains, which
    # open_work() refuses unless the purge is forced (whole-tenant purge)
    ("record_issues", f"tenant_id = :t AND last_seen_version = :v AND (NOT ({_OPEN_ISSUES}) "
                      f"OR NOT {_HAS_OTHER_VERSION})"),
    ("reports", "tenant_id = :t AND version_id = :v"),
    # replays of the version (migration 199); their result files go with it (_storage_targets). The snapshot manifest
    # (migration 196) is not here on purpose: it stays as evidence that the version existed, and says "purged".
    ("replay_runs", "tenant_id = :t AND version_id = :v"),
    # a process evidence version (Wave 3): its run goes with it and takes every aggregate of the run (ON DELETE CASCADE)
    ("process_evidence_runs", "tenant_id = :t AND version_id = :v"),
    # the shadow load of the version's migration runs (Wave 4, migration 222); the Parquet goes with _storage_targets
    ("load_shadow_groups", f"tenant_id = :t AND run_id IN {_VERSION_RUNS}"),
    ("load_shadow_matches", f"tenant_id = :t AND run_id IN {_VERSION_RUNS}"),
    ("load_logs", f"tenant_id = :t AND run_id IN {_VERSION_RUNS}"),
    ("load_shadow_runs", f"tenant_id = :t AND run_id IN {_VERSION_RUNS}"),
    # Phase 2 wave 5 (migrations 226 to 229): what a version's records were read into. Gate samples and intent tests
    # hold masked record values of the version they were drawn from; the review and the check stay as the record of the
    # decision. Attribute rows go with the run (the Parquet with _storage_targets). Violations of a record contract keep
    # their rows: they are the standing list of open work, not a copy of the snapshot.
    ("rule_gate_samples", "tenant_id = :t AND review_id IN (SELECT id FROM rule_gate_reviews "
                          "WHERE tenant_id = :t AND version_id = :v)"),
    ("rule_tests", "tenant_id = :t AND intent_id IN (SELECT id FROM rule_intent_checks "
                   "WHERE tenant_id = :t AND version_id = :v)"),
    ("attr_extractions", "tenant_id = :t AND run_id IN (SELECT id FROM attr_extraction_runs "
                         "WHERE tenant_id = :t AND version_id = :v)"),
    ("attr_extraction_runs", "tenant_id = :t AND version_id = :v"),
    ("contract_record_runs", "tenant_id = :t AND version_id = :v"),
)

# Tenant assets that point at the version: the pointer is cleared, the row stays.
UNLINK: tuple[tuple[str, str, str], ...] = (
    ("exceptions", "linked_finding_id = NULL",
     f"tenant_id = :t AND linked_finding_id IN ({_VERSION_FINDINGS})"),
    # open issues last seen in this version move to the newest remaining version of their system
    ("record_issues", f"last_seen_version = {_NEWEST_OTHER_VERSION}",
     f"tenant_id = :t AND last_seen_version = :v AND {_OPEN_ISSUES} AND {_HAS_OTHER_VERSION}"),
    ("record_issues", "first_seen_version = last_seen_version",
     "tenant_id = :t AND first_seen_version = :v AND last_seen_version <> :v"),
    ("record_issues", "resolved_version = NULL", "tenant_id = :t AND resolved_version = :v"),
    ("record_issue_events", "version_id = NULL", "tenant_id = :t AND version_id = :v"),
    ("remediation_events", "version_id = NULL", "tenant_id = :t AND version_id = :v"),
    ("remediation_items", "recon_version = NULL", "tenant_id = :t AND recon_version = :v"),
    ("cleaning_queue", "version_id = NULL", "tenant_id = :t AND version_id = :v"),
    ("contract_compliance_history", "version_id = NULL", "tenant_id = :t AND version_id = :v"),
    ("learned_rule_proposals", "version_id = NULL", "tenant_id = :t AND version_id = :v"),
    # Record rows come from the target and source extracts, so either version going takes them. Must stay before
    # migration_runs, which loses the source pointer this matches on. The counts stay.
    ("migration_reconciliations",
     "target_version_id = NULLIF(target_version_id, :v), records = CAST('{}' AS jsonb)",
     "tenant_id = :t AND (target_version_id = :v OR run_id IN "
     "(SELECT id FROM migration_runs WHERE tenant_id = :t AND source_version_id = :v))"),
    # The export snapshots copy this version's record values; their objects go with the version (_storage_targets).
    # Must stay before migration_runs for the same reason.
    ("migration_export_files",
     "snapshot_prefix = NULL, snapshot_sha256 = NULL, snapshot_error = 'removed with the source version'",
     "tenant_id = :t AND snapshot_prefix IS NOT NULL AND run_id IN "
     "(SELECT id FROM migration_runs WHERE tenant_id = :t AND source_version_id = :v)"),
    ("migration_runs", "source_version_id = NULL", "tenant_id = :t AND source_version_id = :v"),
    ("process_discovery_runs", "extraction_version_id = NULL", "tenant_id = :t AND extraction_version_id = :v"),
)

# The unlink steps that must run before a delete step they would otherwise collide with.
# exceptions.linked_finding_id has no ON DELETE clause, so findings cannot go first;
# record_issues.first_seen_version is NOT NULL and open issues are re-pointed, not deleted.
_UNLINK_BEFORE_DELETE = {"exceptions", "record_issues"}

OPEN_STEWARDSHIP_SQL = """
    SELECT count(*) FROM stewardship_queue sq
     WHERE sq.tenant_id = :t AND sq.status NOT IN ('resolved', 'closed', 'dismissed')
       AND ((sq.item_type = 'exception' AND sq.source_id IN (
                SELECT e.id FROM exceptions e JOIN findings f ON f.id = e.linked_finding_id
                 WHERE f.version_id = :v))
         OR (sq.item_type = 'writeback_approval' AND sq.source_id IN (
                SELECT id FROM cleaning_queue WHERE version_id = :v)))
"""
OPEN_CLEANING_SQL = """
    SELECT count(*) FROM cleaning_queue
     WHERE tenant_id = :t AND version_id = :v
       AND status NOT IN ('applied', 'verified', 'rejected', 'rolled_back', 'merged')
"""
OPEN_WRITEBACK_SQL = f"""
    SELECT count(*) FROM write_back_log w
     WHERE w.tenant_id = :t AND w.dry_run = false AND w.applied_at IS NULL
       AND (w.version_id = :v OR w.finding_id IN ({_VERSION_FINDINGS}))
"""
# Open record issues last seen in this version with no other version of their system to move to.
STRANDED_ISSUES_SQL = f"""
    SELECT count(*) FROM record_issues
     WHERE tenant_id = :t AND last_seen_version = :v AND {_OPEN_ISSUES}
       AND NOT {_HAS_OTHER_VERSION}
"""


@dataclass
class Actor:
    """Who asked for the purge: a user (API) or the scheduler (``None`` fields)."""
    user_id: Optional[str] = None
    email: Optional[str] = None
    method: str = "TASK"
    path: str = "workers.tasks.purge_expired"


@dataclass
class PurgeResult:
    rows_by_table: dict[str, int] = field(default_factory=dict)
    bytes_freed: int = 0
    blocked_reason: Optional[str] = None
    storage_errors: list[str] = field(default_factory=list)
    purge_log_id: Optional[str] = None

    def as_dict(self) -> dict[str, Any]:
        return {"rows_by_table": self.rows_by_table, "bytes_freed": self.bytes_freed,
                "blocked_reason": self.blocked_reason, "storage_errors": self.storage_errors,
                "purge_log_id": self.purge_log_id}


def _with_newest(session: Any, p: dict) -> dict:
    """``p`` plus the newest other version of each system, for _HAS_OTHER_VERSION and _NEWEST_OTHER_VERSION."""
    rows = session.execute(text(_NEWEST_SQL), p).fetchall()
    return {**p, "ns_scopes": [r[0] for r in rows], "ns_ids": [r[1] for r in rows]}


class VersionNotFound(LookupError):
    pass


def open_work(session: Any, tenant_id: str, version_id: str) -> Optional[str]:
    """Why this version cannot be purged yet, or None."""
    p = {"t": str(tenant_id), "v": str(version_id)}
    reasons = []
    sp = _with_newest(session, p)
    n = session.execute(text(OPEN_STEWARDSHIP_SQL), p).scalar() or 0
    if n:
        reasons.append(f"{n} stewardship item{'s' if n != 1 else ''} not resolved")
    n = session.execute(text(OPEN_CLEANING_SQL), p).scalar() or 0
    if n:
        reasons.append(f"{n} cleaning item{'s' if n != 1 else ''} not finished")
    n = session.execute(text(OPEN_WRITEBACK_SQL), p).scalar() or 0
    if n:
        reasons.append(f"{n} write-back request{'s' if n != 1 else ''} pending or approved")
    n = session.execute(text(STRANDED_ISSUES_SQL), sp).scalar() or 0
    if n:
        reasons.append(f"{n} open record issue{'s were' if n != 1 else ' was'} only observed in this run; "
                       "resolve or dismiss them first")
    return "; ".join(reasons) if reasons else None


def _count(session: Any, table: str, where: str, p: dict) -> int:
    return int(session.execute(text(f"SELECT count(*) FROM {table} WHERE {where}"), p).scalar() or 0)


def _trusted_key(key: Any, *prefixes: str) -> Optional[str]:
    """``key`` when it is a plain object name under one of ``prefixes``, else None."""
    if not isinstance(key, str) or not key or "://" in key or key.startswith("/"):
        return None
    if any(part in ("..", "") for part in key.split("/")[:-1]):
        return None
    return key if any(key.startswith(p) for p in prefixes) else None


def _storage_targets(session: Any, tenant_id: str, version_id: str, metadata: Optional[dict]) -> dict[str, Any]:
    """What to remove from object storage: prefixes plus named objects.

    Keys read from the database are honoured only under this tenant's own prefixes
    (``staging/<tenant>/``, ``uploads/<tenant>/`` in the uploads bucket; ``reports/<tenant>/``,
    ``archive/<tenant>/`` in the reports bucket). Anything else lands in ``skipped``.
    """
    from api.config import settings

    meta = metadata or {}
    uploads, reports = settings.minio_bucket_uploads, settings.minio_bucket_reports
    staging_root, uploads_root = f"staging/{tenant_id}/", f"uploads/{tenant_id}/"
    from api.services import snapshot_store
    prefixes: list[tuple[str, str]] = [(uploads, f"{staging_root}{version_id}/"),
                                       (uploads, snapshot_store.delta_prefix(tenant_id, version_id))]
    for (result_prefix,) in session.execute(text(
            "SELECT result_prefix FROM replay_runs WHERE tenant_id = :t AND version_id = :v "
            "AND result_prefix IS NOT NULL"), {"t": str(tenant_id), "v": str(version_id)}).fetchall():
        if _trusted_key(result_prefix, f"replays/{tenant_id}/"):
            prefixes.append((reports, result_prefix))
    objects: list[tuple[str, str]] = []
    skipped: list[str] = []

    def add_object(bucket: str, key: Any, *allowed: str) -> None:
        ok = _trusted_key(key, *allowed)
        if ok is None:
            skipped.append(str(key))
        elif not any(b == bucket and ok.startswith(pfx) for b, pfx in prefixes):
            objects.append((bucket, ok))

    from api.services.migration import shadow_store, snapshot
    for (run_id,) in session.execute(text(
            "SELECT id FROM migration_runs WHERE tenant_id = :t AND source_version_id = :v"),
            {"t": str(tenant_id), "v": str(version_id)}).fetchall():
        prefixes.append((uploads, snapshot.run_prefix(tenant_id, run_id)))
        prefixes.append((uploads, shadow_store.run_prefix(tenant_id, run_id)))  # Wave 4: predictions and load logs
    for (run_id,) in session.execute(text(  # Wave 5: attribute proposals, attrs/<tenant>/<run id>/proposals.parquet
            "SELECT id FROM attr_extraction_runs WHERE tenant_id = :t AND version_id = :v"),
            {"t": str(tenant_id), "v": str(version_id)}).fetchall():
        prefixes.append((uploads, f"attrs/{tenant_id}/{run_id}/"))

    pdf_paths = session.execute(text(
        "SELECT pdf_path FROM reports WHERE tenant_id = :t AND version_id = :v AND pdf_path IS NOT NULL"),
        {"t": str(tenant_id), "v": str(version_id)}).fetchall()
    for (path,) in pdf_paths:
        add_object(reports, path, f"reports/{tenant_id}/")
    if meta.get("findings_archive"):
        add_object(reports, meta["findings_archive"], f"archive/{tenant_id}/")
    dataset = meta.get("dataset_path")
    if isinstance(dataset, str) and dataset:
        add_object(uploads, dataset, staging_root)
        # an upload's parquet is staging/<tenant>/<file_id>.parquet; its raw file sits at
        # uploads/<tenant>/<file_id>.<ext> (older versions carry no upload_path)
        if _trusted_key(dataset, staging_root) and dataset.endswith(".parquet"):
            file_id = dataset[len(staging_root):-len(".parquet")]
            if file_id and "/" not in file_id:
                prefixes.append((uploads, f"{uploads_root}{file_id}."))
    if meta.get("upload_path"):
        add_object(uploads, meta["upload_path"], uploads_root)
    return {"prefixes": prefixes, "objects": objects, "skipped": skipped}


def _measure_storage(targets: dict[str, Any]) -> tuple[int, list[str]]:
    """Bytes a purge would free; storage errors are reported, not raised."""
    from api.services import storage

    errors: list[str] = []
    total = 0
    for bucket, prefix in targets["prefixes"]:
        try:
            total += sum(size for _, size in storage.list_prefix(bucket, prefix))
        except Exception as e:  # noqa: BLE001 — storage down must not block a preview
            errors.append(f"list {prefix}: {e}")
    for bucket, name in targets["objects"]:
        try:
            total += storage.object_size(bucket, name) or 0
        except Exception as e:  # noqa: BLE001
            errors.append(f"stat {name}: {e}")
    return total, errors


def _delete_storage(targets: dict[str, Any]) -> tuple[int, list[str]]:
    from api.services import storage

    errors: list[str] = []
    freed = 0
    for bucket, prefix in targets["prefixes"]:
        try:
            _, n = storage.delete_prefix(bucket, prefix)
            freed += n
        except Exception as e:  # noqa: BLE001
            errors.append(f"delete prefix {prefix}: {e}")
    for bucket, name in targets["objects"]:
        try:
            size = storage.object_size(bucket, name)
            if size is None:
                continue
            storage.delete_file(bucket, name)
            freed += size
        except Exception as e:  # noqa: BLE001
            errors.append(f"delete {name}: {e}")
    return freed, errors


PURGE_SOURCES = ("nightly", "preview", "manual", "tenant")


def write_purge_log(session: Any, tenant_id: str, kind: str, target_id: Optional[str], dry_run: bool,
                    rows_by_table: dict[str, Any], bytes_freed: int, blocked_reason: Optional[str],
                    actor: Optional[Actor], source: str = "manual") -> str:
    """Insert the purge_log row (caller commits). Returns its id. ``source`` says who
    wrote it (``PURGE_SOURCES``); only ``nightly`` dry runs count towards the gate."""
    if source not in PURGE_SOURCES:
        raise ValueError(f"unknown purge source {source!r}")
    log_id = str(uuid.uuid4())
    session.execute(text(
        "INSERT INTO purge_log (id, tenant_id, kind, target_id, dry_run, source, rows_by_table, bytes_freed, "
        "blocked_reason, actor_user_id, actor_email) VALUES (:id, :t, :k, :target, :d, :src, CAST(:r AS jsonb), "
        ":b, :why, :u, :e)"),
        {"id": log_id, "t": str(tenant_id), "k": kind, "target": str(target_id) if target_id else None,
         "d": dry_run, "src": source, "r": json.dumps(rows_by_table), "b": int(bytes_freed),
         "why": blocked_reason, "u": actor.user_id if actor else None, "e": actor.email if actor else None})
    return log_id


def write_audit_row(session: Any, tenant_id: str, actor: Optional[Actor], action: str, entity_type: str,
                    entity_id: str, after: dict) -> None:
    """Same columns api.services.rbac.write_audit fills, from a sync session without a request."""
    a = actor or Actor()
    session.execute(text(
        "INSERT INTO audit_log (tenant_id, actor_user_id, actor_email, action, entity_type, entity_id, "
        "method, path, status_code, after_json) VALUES (:t, "
        # attributed only to a user row of the tenant (as rbac.write_audit): a token for a removed user still acts
        "(SELECT u.id FROM users u WHERE u.id::text = :u AND u.tenant_id = :t), "
        ":e, :a, :et, :ei, :m, :p, 200, CAST(:af AS jsonb))"),
        {"t": str(tenant_id), "u": a.user_id, "e": a.email or "system", "a": action, "et": entity_type,
         "ei": entity_id, "m": a.method, "p": a.path, "af": json.dumps(after, default=str)})


def purge_version(session: Any, tenant_id: str, version_id: str, *, dry_run: bool,
                  actor: Optional[Actor] = None, force: bool = False, source: str = "manual") -> dict[str, Any]:
    """Delete one version and everything keyed to it. See the module docstring.

    ``force`` skips the open-work check (tenant purge only). ``source`` is written to
    the purge_log row (``PURGE_SOURCES``). Raises ``VersionNotFound`` when the version
    is not this tenant's.
    """
    from api.services import snapshot_store

    tid, vid = str(tenant_id), str(version_id)
    p = {"t": tid, "v": vid}
    row = session.execute(text(
        "SELECT label, metadata FROM analysis_versions WHERE id = :v AND tenant_id = :t"), p).fetchone()
    if row is None:
        raise VersionNotFound(vid)
    label, metadata = row[0], row[1]
    result = PurgeResult()

    # a legal hold stops the purge whatever ``force`` says (api/services/legal_hold.py)
    from api.services.legal_hold import active_hold, lock_tenant
    lock_tenant(session, tid)  # released by the commit below; a hold placed meanwhile waits for this purge
    hold = active_hold(session, tid, vid)
    blocked = hold.blocked_reason if hold else (None if force else open_work(session, tid, vid))
    if blocked:
        result.blocked_reason = blocked
        result.purge_log_id = write_purge_log(session, tid, "version", vid, dry_run, {}, 0, blocked, actor,
                                              source=source)
        session.commit()
        return result.as_dict()

    targets = _storage_targets(session, tid, vid, metadata)
    p = _with_newest(session, p)
    notes: dict[str, Any] = {"skipped_untrusted_key": targets["skipped"]} if targets["skipped"] else {}
    if targets["skipped"]:
        logger.warning("purge %s: storage keys outside the tenant's prefixes skipped: %s", vid, targets["skipped"])

    if dry_run:
        for table, where in DELETE_ORDER:
            n = _count(session, table, where, p)
            if n:
                result.rows_by_table[table] = n
        for table, _set, where in UNLINK:
            n = _count(session, table, where, p)
            if n:
                key = f"{table} (unlinked)"
                result.rows_by_table[key] = result.rows_by_table.get(key, 0) + n
        result.rows_by_table["analysis_versions"] = 1
        result.bytes_freed, result.storage_errors = _measure_storage(targets)
        result.purge_log_id = write_purge_log(session, tid, "version", vid, True, {**result.rows_by_table, **notes},
                                              result.bytes_freed, None, actor, source=source)
        session.commit()
        return result.as_dict()

    # Unlinks that must precede the deletes (no ON DELETE on exceptions.linked_finding_id,
    # NOT NULL on record_issues.first_seen_version).
    for table, set_clause, where in UNLINK:
        if table not in _UNLINK_BEFORE_DELETE:
            continue
        n = session.execute(text(f"UPDATE {table} SET {set_clause} WHERE {where}"), p).rowcount or 0
        if n:
            key = f"{table} (unlinked)"
            result.rows_by_table[key] = result.rows_by_table.get(key, 0) + n
    for table, where in DELETE_ORDER:
        n = session.execute(text(f"DELETE FROM {table} WHERE {where}"), p).rowcount or 0
        if n:
            result.rows_by_table[table] = n
    for table, set_clause, where in UNLINK:
        if table in _UNLINK_BEFORE_DELETE:
            continue
        n = session.execute(text(f"UPDATE {table} SET {set_clause} WHERE {where}"), p).rowcount or 0
        if n:
            key = f"{table} (unlinked)"
            result.rows_by_table[key] = result.rows_by_table.get(key, 0) + n
    n = session.execute(text("DELETE FROM analysis_versions WHERE id = :v AND tenant_id = :t"), p).rowcount or 0
    result.rows_by_table["analysis_versions"] = n

    result.purge_log_id = write_purge_log(session, tid, "version", vid, False, {**result.rows_by_table, **notes},
                                          0, None, actor, source=source)
    write_audit_row(session, tid, actor, "purge", "analysis_version", vid,
                    {"label": label, "rows_by_table": result.rows_by_table, "purge_log_id": result.purge_log_id})
    snapshot_store.mark_purged(session, tid, vid, actor.email if actor else None)
    mark_work_changed(session, tid)  # the cached landscape and work summary drop the run on commit
    session.commit()

    # Storage after the commit: the rows are gone either way, so a storage failure
    # is recorded on the log row rather than raised.
    result.bytes_freed, result.storage_errors = _delete_storage(targets)
    try:
        session.execute(text(
            "UPDATE purge_log SET bytes_freed = :b, rows_by_table = rows_by_table || CAST(:err AS jsonb) "
            "WHERE id = :id"),
            {"b": int(result.bytes_freed), "id": result.purge_log_id,
             "err": json.dumps({"storage_errors": result.storage_errors} if result.storage_errors else {})})
        session.commit()
    except Exception:  # noqa: BLE001
        logger.exception("purge %s: could not record storage outcome on purge_log %s", vid, result.purge_log_id)
    if result.storage_errors:
        logger.warning("purge %s: storage errors %s", vid, result.storage_errors)
    return result.as_dict()
