"""The load ledger: what Meridian wrote to which SAP destination, per record, per run, under which approved payload
(migration 264). One read and write interface over every destination of the load contract
(api/services/migration/destinations.py):

* ``load_records``: one row per (run, destination, object, record key): operation, status, HTTP code, message, the
  key the destination holds the record under, a Concur provision id, the sha256 of the approved payload the record
  was sent in, the upload file it went in (Fieldglass) and the job that sent it. No field value. It replaces
  ``s4_load_records``, ``cloud_load_records``, ``fieldglass_uploads`` (per file) and the audit-only record of a
  staging load; those names stay readable as views for one release. The SuccessFactors move keeps its own ledger
  (``move_record_status``, keyed by move run); ``records`` reads it through the same shape.
* ``load_payloads``: the records a dry run checked, content-addressed by their sha256 (the ``records_sha256`` a second
  user approves). The approval pins the payload (``approved_at``); a load and a reconciliation read the payload from
  here, never from the caller.
* ``load_reconciliations``: every reconciliation of a destination, kept per run and destination, not one overwritten
  slot.

Functions take a synchronous SQLAlchemy session whose ``app.tenant_id`` is set (workers.db.tenant_session); every
statement names the tenant as well (CLAUDE.md principle 3).
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from sqlalchemy import text

RECORD_CAP = 500
SF = "successfactors"

STORE_SQL = text("""
    INSERT INTO load_records (tenant_id, run_id, destination, object, record_key, operation, status, http_code,
                              message, target_key, provision_id, payload_sha256, file_sha256, job_id, detail)
    VALUES (CAST(:t AS uuid), CAST(:r AS uuid), :d, :o, :k, :op, :st, :c, :m, :tk, :p, :ps, :fs, CAST(:j AS uuid),
            CAST(:dt AS jsonb))
    ON CONFLICT (run_id, destination, object, record_key) DO UPDATE
       SET operation = EXCLUDED.operation, status = EXCLUDED.status, http_code = EXCLUDED.http_code,
           message = EXCLUDED.message, target_key = EXCLUDED.target_key,
           provision_id = COALESCE(EXCLUDED.provision_id, load_records.provision_id),
           payload_sha256 = COALESCE(EXCLUDED.payload_sha256, load_records.payload_sha256),
           file_sha256 = COALESCE(EXCLUDED.file_sha256, load_records.file_sha256),
           job_id = COALESCE(EXCLUDED.job_id, load_records.job_id),
           detail = COALESCE(EXCLUDED.detail, load_records.detail), updated_at = now()""")

# Approving a dry-run payload pins it (api/routes/migration.py decide_load_approval); the payload was stored by the
# dry run under the same sha256 the approval names.
APPROVE_PAYLOAD_SQL = text(
    "UPDATE load_payloads SET approved_at = now(), approved_by = CAST(:u AS uuid) "
    "WHERE tenant_id = CAST(:t AS uuid) AND sha256 = :w AND run_id = CAST(:r AS uuid) AND approved_at IS NULL")


def store(s: Any, tenant_id: str, run_id: Any, destination: str, rows: list[dict], *,
          payload_sha256: Optional[str] = None, job_id: Optional[str] = None) -> None:
    """Upsert per-record rows: {object (or set), key, op, status, http_code, message, target_key, provision_id,
    file_sha256, detail}. A later status for the same record replaces the earlier one (a resend, a reconcile's
    provision poll); the payload and job stay named."""
    if not rows:
        return
    s.execute(STORE_SQL, [{
        "t": str(tenant_id), "r": str(run_id), "d": destination, "o": r.get("object") or r.get("set"),
        "k": str(r["key"]), "op": r.get("op"), "st": r["status"], "c": r.get("http_code"),
        "m": (r.get("message") or "")[:2000], "tk": r.get("target_key"), "p": r.get("provision_id"),
        "ps": payload_sha256, "fs": r.get("file_sha256"), "j": job_id,
        "dt": json.dumps(r["detail"], default=str) if r.get("detail") is not None else None} for r in rows])


def records(s: Any, tenant_id: str, run_id: Any, destination: str, status: Optional[str] = None,
            limit: int = RECORD_CAP) -> dict:
    """{counts: {status: n}, records: [row]} of a run's load into ``destination``. The SuccessFactors move reads its
    own ledger (move_record_status; ``run_id`` is then the move run)."""
    p = {"t": str(tenant_id), "r": str(run_id), "d": destination, "st": status}
    if destination == SF:
        counts = s.execute(text("SELECT status, count(*) FROM move_record_status WHERE run_id = CAST(:r AS uuid) "
                                "AND tenant_id = CAST(:t AS uuid) GROUP BY status"), p).fetchall()
        rows = s.execute(text(
            "SELECT :d AS destination, entity AS object, record_key, NULL AS operation, status, http_code, message, "
            "NULL AS target_key, NULL AS provision_id, NULL AS payload_sha256, NULL AS file_sha256, updated_at "
            "FROM move_record_status WHERE run_id = CAST(:r AS uuid) AND tenant_id = CAST(:t AS uuid) "
            "AND (CAST(:st AS text) IS NULL OR status = :st) "
            f"ORDER BY entity, pass, record_key LIMIT {int(limit)}"), p).mappings().all()
    else:
        counts = s.execute(text("SELECT status, count(*) FROM load_records WHERE run_id = CAST(:r AS uuid) "
                                "AND tenant_id = CAST(:t AS uuid) AND destination = :d GROUP BY status"), p).fetchall()
        rows = s.execute(text(
            "SELECT destination, object, record_key, operation, status, http_code, message, target_key, provision_id, "
            "payload_sha256, file_sha256, updated_at FROM load_records WHERE run_id = CAST(:r AS uuid) "
            "AND tenant_id = CAST(:t AS uuid) AND destination = :d AND (CAST(:st AS text) IS NULL OR status = :st) "
            f"ORDER BY object, record_key LIMIT {int(limit)}"), p).mappings().all()
    return {"counts": {r[0]: r[1] for r in counts}, "records": [dict(r) for r in rows]}


def loaded(s: Any, tenant_id: str, run_id: Any, destination: str) -> dict[tuple[str, str], dict]:
    """{(object, key): {op, status, target_key, provision_id}}: what a reconcile compares against."""
    return {(r[0], r[1]): {"op": r[2], "status": r[3], "target_key": r[4], "provision_id": r[5]}
            for r in s.execute(text(
                "SELECT object, record_key, operation, status, target_key, provision_id FROM load_records "
                "WHERE run_id = CAST(:r AS uuid) AND tenant_id = CAST(:t AS uuid) AND destination = :d"),
                {"r": str(run_id), "t": str(tenant_id), "d": destination}).fetchall()}


def files(s: Any, tenant_id: str, run_id: Any, destination: str, limit: int = RECORD_CAP) -> list[dict]:
    """The upload files of a file-based load (Fieldglass), newest first: object, status, records, HTTP code,
    message, file sha256, when. A file migrated from fieldglass_uploads is one row carrying its record count."""
    rows = s.execute(text(f"""
        SELECT object, min(status) AS status,
               (count(*) FILTER (WHERE record_key NOT LIKE 'file:%')
                + coalesce(sum((detail->>'records')::int) FILTER (WHERE record_key LIKE 'file:%'), 0))::int AS records,
               max(http_code) AS http_code, max(message) AS message, file_sha256, max(updated_at) AS uploaded_at
        FROM load_records WHERE run_id = CAST(:r AS uuid) AND tenant_id = CAST(:t AS uuid) AND destination = :d
          AND file_sha256 IS NOT NULL
        GROUP BY object, file_sha256 ORDER BY max(updated_at) DESC LIMIT {int(limit)}"""),
        {"r": str(run_id), "t": str(tenant_id), "d": destination}).mappings().all()
    return [dict(r) for r in rows]


def file_status(s: Any, tenant_id: str, run_id: Any, destination: str) -> dict[str, str]:
    """{object: status of its newest upload file}: what a file destination's reconcile reads back."""
    return {f["object"]: f["status"] for f in reversed(files(s, tenant_id, run_id, destination, 10_000))}


# ── the approved payload (content-addressed) ─────────────────────────────────


def canonical(records: dict) -> str:
    """The canonical JSON a records sha256 is taken over (sap.cloud_layouts.records_hash)."""
    return json.dumps(records, sort_keys=True, default=str)


def put_payload(s: Any, tenant_id: str, run_id: Any, destination: str, records: dict, sha256: str,
                by: Optional[str]) -> None:
    """Keep the records a dry run checked under their sha256; drop the run's earlier payloads of this destination
    that no approval pinned (a dry run of new records supersedes them)."""
    put_raw(s, tenant_id, run_id, destination, canonical(records).encode(), sha256, by,
         sum(len(v) for v in records.values() if isinstance(v, list)))


RAW = "base64:"  # a body that is not text: a workbook's bytes (a canonical JSON body starts with { or [)


def put_raw(s: Any, tenant_id: str, run_id: Any, destination: str, data: bytes, sha256: str, by: Optional[str],
            n: int) -> None:
    """Keep ``data`` under the sha256 of its bytes (``n`` records): a records document (put_payload), the staging
    rows' document (staging_load.rows_doc) or a filled workbook's bytes (kept as base64)."""
    import base64
    import hashlib

    if hashlib.sha256(data).hexdigest() != sha256:
        raise ValueError("payload does not hash to the sha256 it is stored under")
    try:
        body = "" if data.startswith(RAW.encode()) else data.decode("utf-8")
    except UnicodeDecodeError:
        body = ""
    if not body or "\x00" in body:  # Postgres text holds no NUL
        body = RAW + base64.b64encode(data).decode("ascii")
    p = {"t": str(tenant_id), "r": str(run_id), "d": destination, "h": sha256}
    s.execute(text("DELETE FROM load_payloads WHERE tenant_id = CAST(:t AS uuid) AND run_id = CAST(:r AS uuid) "
                   "AND destination = :d AND approved_at IS NULL AND sha256 <> :h"), p)
    s.execute(text(
        "INSERT INTO load_payloads (tenant_id, sha256, run_id, destination, body, records, created_by) "
        "VALUES (CAST(:t AS uuid), :h, CAST(:r AS uuid), :d, :b, :n, CAST(:u AS uuid)) "
        "ON CONFLICT (tenant_id, sha256) DO NOTHING"),
        {**p, "b": body, "n": n, "u": by})


def stored(s: Any, tenant_id: str, sha256: str) -> bool:
    """Whether a payload is kept under ``sha256`` (without reading it)."""
    return s.execute(text("SELECT 1 FROM load_payloads WHERE tenant_id = CAST(:t AS uuid) AND sha256 = :h"),
                     {"t": str(tenant_id), "h": sha256}).first() is not None


def raw(s: Any, tenant_id: str, sha256: str) -> Optional[bytes]:
    """The stored bytes of ``sha256``, verified against it; None when none is stored."""
    import base64
    import hashlib

    body = s.execute(text("SELECT body FROM load_payloads WHERE tenant_id = CAST(:t AS uuid) AND sha256 = :h"),
                     {"t": str(tenant_id), "h": sha256}).scalar()
    if body is None:
        return None
    data = base64.b64decode(body[len(RAW):]) if body.startswith(RAW) else body.encode()
    if hashlib.sha256(data).hexdigest() != sha256:
        raise ValueError(f"stored payload {sha256[:12]} does not match its sha256")
    return data


def payload(s: Any, tenant_id: str, sha256: str) -> Optional[dict]:
    """The stored records of ``sha256``, verified against it; None when none is stored."""
    data = raw(s, tenant_id, sha256)
    return None if data is None else dict(json.loads(data))


def _approved(s: Any, tenant_id: str, run_id: Any, sha256: str) -> bool:
    return bool(s.execute(text(
        "SELECT 1 FROM load_approvals WHERE tenant_id = CAST(:t AS uuid) AND run_id = CAST(:r AS uuid) "
        "AND workbook_sha256 = :h AND decision = 'approved'"),
        {"t": str(tenant_id), "r": str(run_id), "h": sha256}).first())


def last_payload_sha(s: Any, tenant_id: str, run_id: Any, destination: str) -> Optional[str]:
    """The sha256 of the payload the run's newest load into ``destination`` sent; None before a load or for a load
    recorded before payloads were kept."""
    return s.execute(text(
        "SELECT payload_sha256 FROM load_records WHERE run_id = CAST(:r AS uuid) AND tenant_id = CAST(:t AS uuid) "
        "AND destination = :d ORDER BY (payload_sha256 IS NULL), updated_at DESC LIMIT 1"),
        {"r": str(run_id), "t": str(tenant_id), "d": destination}).scalar()


class PayloadRefused(Exception):
    """Why a reconcile cannot name the records it compares (the route answers 409)."""


def reconcile_payload(s: Any, tenant_id: str, run_id: Any, destination: str, sent: Optional[dict],
                      hash_of: Callable[[dict], str], by: Optional[str]) -> tuple[str, dict]:
    """(sha256, records) a reconcile compares the target against: the approved payload of the run's last load, read
    from load_payloads. Records the caller sends are only a cross-check: refused unless they hash to that payload.
    A load recorded before payloads were kept has none stored; then the caller's records are accepted only when they
    hash to a payload a second user approved on this run, and are kept under that sha256 from then on."""
    want = last_payload_sha(s, tenant_id, run_id, destination)
    got = hash_of(sent) if sent else None
    if want:
        if got and got != want:
            raise PayloadRefused(f"The records sent ({got[:12]}) are not the approved records the last load sent "
                                 f"({want[:12]}); the reconcile compares the approved records. Send none, or the same.")
        stored = payload(s, tenant_id, want)
        if stored is not None:
            return want, stored
        if not got:
            raise PayloadRefused(f"The approved records of the last load ({want[:12]}) are not stored; send them once "
                                 "and they are kept for later reconciliations.")
    if not got or sent is None:
        raise PayloadRefused("No load of this run into this destination has an approved payload stored; send the "
                             "approved records once.")
    if not _approved(s, tenant_id, run_id, got):
        raise PayloadRefused(f"The records sent ({got[:12]}) are not records a second user approved on this run.")
    put_payload(s, tenant_id, run_id, destination, sent, got, by)
    s.execute(text("UPDATE load_payloads SET approved_at = COALESCE(approved_at, now()) "
                   "WHERE tenant_id = CAST(:t AS uuid) AND sha256 = :h"), {"t": str(tenant_id), "h": got})
    return got, sent


# ── reconciliations, one per destination and time ───────────────────────────


def save_reconcile(s: Any, tenant_id: str, run_id: Any, destination: str, payload_sha256: Optional[str],
                   out: dict) -> None:
    """Keep a reconciliation of one destination. The run's staging_reconcile slot is still written by the caller
    (GET /migration/runs/{id}/staging/reconcile shows the newest of any destination)."""
    s.execute(text(
        "INSERT INTO load_reconciliations (tenant_id, run_id, destination, payload_sha256, result, reconciled_by) "
        "VALUES (CAST(:t AS uuid), CAST(:r AS uuid), :d, :h, CAST(:j AS jsonb), :b)"),
        {"t": str(tenant_id), "r": str(run_id), "d": destination, "h": payload_sha256,
         "j": json.dumps(out, default=str), "b": out.get("by")})
    s.execute(text("UPDATE migration_runs SET staging_reconcile = CAST(:j AS jsonb) WHERE id = CAST(:r AS uuid) "
                   "AND tenant_id = CAST(:t AS uuid)"),
              {"j": json.dumps(out, default=str), "r": str(run_id), "t": str(tenant_id)})


def reconciliations(s: Any, tenant_id: str, run_id: Any, destination: str, limit: int = 20) -> list[dict]:
    """The destination's reconciliations of the run, newest first."""
    rows = s.execute(text(
        "SELECT result FROM load_reconciliations WHERE run_id = CAST(:r AS uuid) AND tenant_id = CAST(:t AS uuid) "
        f"AND destination = :d ORDER BY reconciled_at DESC, id DESC LIMIT {int(limit)}"),
        {"r": str(run_id), "t": str(tenant_id), "d": destination}).fetchall()
    return [r[0] if isinstance(r[0], dict) else json.loads(r[0]) for r in rows]


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# ── load jobs: each load runs in the Celery worker (workers/tasks/run_destination_load.py) ───────────────────────

JOB_TIME_LIMIT = 3600  # seconds; the worker task's hard limit. A job still active past it (a lost worker) is failed
JOB_COLUMNS = ("id, run_id, destination, payload_sha256, options, status, result, error, error_status, started_by, "
               "created_at, started_at, finished_at")


class JobBusy(Exception):
    """Another load of this run and destination is queued or running."""


def _job_out(row: Any) -> dict:
    d = dict(row)
    return {"job_id": str(d["id"]), "run_id": str(d["run_id"]), "destination": d["destination"],
            "records_sha256": d["payload_sha256"], "options": d["options"] or {}, "status": d["status"],
            "result": d["result"], "error": d["error"], "error_status": d["error_status"],
            "started_by": str(d["started_by"]) if d["started_by"] else None, "created_at": d["created_at"],
            "started_at": d["started_at"], "finished_at": d["finished_at"]}


def enqueue_job(s: Any, tenant_id: str, run_id: Any, destination: str, payload_sha256: str, options: dict,
                by: Optional[str]) -> dict:
    """Record a queued load job. A job left queued or running past JOB_TIME_LIMIT (its worker was lost) is failed
    first; a live one raises JobBusy (the partial unique index ux_load_jobs_active holds the same rule under
    concurrency)."""
    import uuid

    from sqlalchemy.exc import IntegrityError

    p = {"t": str(tenant_id), "r": str(run_id), "d": destination}
    s.execute(text(
        "UPDATE load_jobs SET status = 'failed', finished_at = now(), error = :e, error_status = 504 "
        "WHERE tenant_id = CAST(:t AS uuid) AND run_id = CAST(:r AS uuid) AND destination = :d "
        "AND status IN ('queued', 'running') AND created_at < now() - make_interval(secs => :lim)"),
        {**p, "lim": JOB_TIME_LIMIT * 2, "e": "The worker never finished this load; its records without an answer are "
                                              "in doubt: reconcile before loading again."})
    jid = str(uuid.uuid4())
    try:
        with s.begin_nested():
            row = s.execute(text(
                f"INSERT INTO load_jobs (id, tenant_id, run_id, destination, payload_sha256, options, status, started_by) "
                f"VALUES (CAST(:j AS uuid), CAST(:t AS uuid), CAST(:r AS uuid), :d, :h, CAST(:o AS jsonb), 'queued', "
                f"CAST(:u AS uuid)) RETURNING {JOB_COLUMNS}"),
                {**p, "j": jid, "h": payload_sha256, "o": json.dumps(options), "u": by}).mappings().one()
    except IntegrityError:
        raise JobBusy() from None
    return _job_out(row)


def claim_job(s: Any, tenant_id: str, job_id: str) -> Optional[dict]:
    """Move a queued job to running and return it; None when it is not queued any more (a redelivered or retried
    task): the worker then sends nothing, so no record is sent twice."""
    row = s.execute(text(
        f"UPDATE load_jobs SET status = 'running', started_at = now() WHERE id = CAST(:j AS uuid) "
        f"AND tenant_id = CAST(:t AS uuid) AND status = 'queued' RETURNING {JOB_COLUMNS}"),
        {"j": job_id, "t": str(tenant_id)}).mappings().first()
    return _job_out(row) if row else None


def finish_job(s: Any, tenant_id: str, job_id: str, status: str, result: Optional[dict] = None,
               error: Optional[str] = None, error_status: Optional[int] = None) -> None:
    s.execute(text(
        "UPDATE load_jobs SET status = :st, result = CAST(:res AS jsonb), error = :e, error_status = :es, "
        "finished_at = now() WHERE id = CAST(:j AS uuid) AND tenant_id = CAST(:t AS uuid)"),
        {"st": status, "res": json.dumps(result, default=str) if result is not None else None,
         "e": (error or None) and error[:2000], "es": error_status, "j": job_id, "t": str(tenant_id)})


def job(s: Any, tenant_id: str, run_id: Any, destination: str, job_id: str) -> Optional[dict]:
    row = s.execute(text(
        f"SELECT {JOB_COLUMNS} FROM load_jobs WHERE id = CAST(:j AS uuid) AND tenant_id = CAST(:t AS uuid) "
        "AND run_id = CAST(:r AS uuid) AND destination = :d"),
        {"j": job_id, "t": str(tenant_id), "r": str(run_id), "d": destination}).mappings().first()
    return _job_out(row) if row else None
