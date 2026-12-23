"""Sealed snapshot manifests (migration 196): digests of every object an extraction stored, write-once.

A snapshot is an extraction version plus a manifest of its stored objects (sha256, rows, schema hash). Nothing is
copied. The tables are write-once in Postgres (snapshot_write_once trigger); only ``compact`` rewrites a stored
object (subject erasure) and it appends a new generation instead of changing a row. Spec:
docs/phase2/W1-foundation-spec.md section 4.

Erasure is an overlay first: api/services/suppression.py hides erased rows at every read, so a generation-1 digest
stays true until the object is physically rewritten. ``pending_tombstones`` names the tables where a tombstone is
newer than the stored generation, and readers then take a filtered copy (columnar.table_view).
"""
from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import tempfile
from dataclasses import dataclass
from typing import TYPE_CHECKING, Iterable
from urllib.parse import quote, unquote

from sqlalchemy import text

if TYPE_CHECKING:
    import pyarrow as pa

logger = logging.getLogger("meridian.snapshot_store")

VERIFY_PART_BYTES = 8 * 1024 * 1024
VERSION_FILE = "/app/VERSION"


@dataclass(frozen=True)
class SealedObject:
    kind: str  # 'table' | 'delta' | 'changedocs'
    table: str
    object_key: str
    row_count: int
    bytes: int
    sha256: str
    schema_hash: str


def schema_hash(schema: "pa.Schema") -> str:
    """sha256 of ``<column name>\\t<arrow type>`` lines in file order."""
    lines = "\n".join(f"{f.name}\t{f.type}" for f in schema)
    return hashlib.sha256(lines.encode("utf-8")).hexdigest()


def manifest_digest(objects: Iterable[SealedObject]) -> str:
    """Same construction as api/services/migration/snapshot.digest: sorted lines, one sha256."""
    h = hashlib.sha256()
    for o in sorted(objects, key=lambda o: (o.kind, o.table)):
        h.update(f"{o.kind}\0{o.table}\0{o.sha256}\0{o.row_count}\0{o.schema_hash}\n".encode("utf-8"))
    return h.hexdigest()


def describe(table: str, kind: str, object_key: str, data: bytes) -> SealedObject:
    """Digest the exact bytes handed to storage. Only the parquet footer is parsed."""
    import pyarrow.parquet as pq

    pf = pq.ParquetFile(io.BytesIO(data))
    return SealedObject(kind, table, object_key, int(pf.metadata.num_rows), len(data),
                        hashlib.sha256(data).hexdigest(), schema_hash(pf.schema_arrow))


def delta_prefix(tenant_id: str, version_id: str) -> str:
    return f"staging/{tenant_id}/_delta/{version_id}/"


def table_of_object(object_key: str) -> str:
    """The SAP table (or entity set) a stored object holds: ``…/%2FSCWM%2FAQUA.parquet`` is ``/SCWM/AQUA``."""
    return unquote(object_key.rsplit("/", 1)[-1][: -len(".parquet")])


def object_name(prefix: str, table: str) -> str:
    return f"{prefix}{quote(table, safe='')}.parquet"


def _bucket() -> str:
    from api.config import settings
    return settings.minio_bucket_uploads


def _engine_version() -> str | None:
    try:
        with open(VERSION_FILE, encoding="utf-8") as f:
            return f.read().strip() or None
    except OSError:
        return None


def _manifest_id(session, tenant_id: str, version_id: str) -> str | None:
    row = session.execute(text("SELECT id::text FROM snapshot_manifests WHERE tenant_id = CAST(:t AS uuid) "
                               "AND version_id = CAST(:v AS uuid)"), {"t": tenant_id, "v": version_id}).fetchone()
    return row[0] if row else None


def seal(session, tenant_id: str, version_id: str, objects: list[SealedObject], *, system_id: str | None,
         extraction_mode: str, baseline_version_id: str | None, sealed_by: str = "extraction") -> str:
    """Manifest id; idempotent: a second seal of a version returns the first id and writes nothing."""
    existing = _manifest_id(session, tenant_id, version_id)
    if existing:
        return existing
    tables = [o for o in objects if o.kind == "table"]
    sys_type = label = None
    if system_id:
        row = session.execute(text("SELECT system_type, name FROM sap_systems WHERE tenant_id = CAST(:t AS uuid) "
                                   "AND id::text = :s"), {"t": tenant_id, "s": system_id}).fetchone()
        sys_type, label = (row[0], row[1]) if row else (None, None)
    prefix = tables[0].object_key if extraction_mode == "upload" and tables else f"staging/{tenant_id}/{version_id}/"
    mid = session.execute(text("""
        INSERT INTO snapshot_manifests (tenant_id, version_id, system_id, system_type, source_label,
            baseline_version_id, extraction_mode, prefix, table_count, row_count, bytes, manifest_sha256, sealed_by,
            engine_version)
        VALUES (CAST(:t AS uuid), CAST(:v AS uuid), :sys, :stype, :label, CAST(:base AS uuid), :mode, :prefix, :nt,
                :rows, :bytes, :digest, :by, :eng)
        ON CONFLICT (tenant_id, version_id) DO NOTHING RETURNING id::text"""),
        {"t": tenant_id, "v": version_id, "sys": system_id, "stype": sys_type, "label": label,
         "base": baseline_version_id, "mode": extraction_mode, "prefix": prefix, "nt": len(tables),
         "rows": sum(o.row_count for o in tables), "bytes": sum(o.bytes for o in objects),
         "digest": manifest_digest(objects), "by": sealed_by, "eng": _engine_version()}).scalar()
    if mid is None:  # another writer sealed it between the check and the insert
        return _manifest_id(session, tenant_id, version_id)  # type: ignore[return-value]
    for o in objects:
        session.execute(text("""
            INSERT INTO snapshot_objects (tenant_id, manifest_id, kind, table_name, object_key, generation, row_count,
                                          bytes, sha256, schema_hash)
            VALUES (CAST(:t AS uuid), CAST(:m AS uuid), :kind, :tbl, :key, 1, :rows, :bytes, :sha, :sh)"""),
            {"t": tenant_id, "m": mid, "kind": o.kind, "tbl": o.table, "key": o.object_key, "rows": o.row_count,
             "bytes": o.bytes, "sha": o.sha256, "sh": o.schema_hash})
    session.commit()
    return mid


def current_objects(session, tenant_id: str, version_id: str, kind: str = "table") -> dict[str, dict]:
    """The highest generation of each object of ``kind``, by table name."""
    rows = session.execute(text("""
        SELECT DISTINCT ON (o.table_name) o.id::text AS id, o.table_name, o.object_key, o.generation, o.row_count,
               o.bytes, o.sha256, o.schema_hash, o.reason, o.created_at, o.manifest_id::text AS manifest_id
          FROM snapshot_objects o JOIN snapshot_manifests m ON m.id = o.manifest_id
         WHERE m.tenant_id = CAST(:t AS uuid) AND m.version_id = CAST(:v AS uuid) AND o.kind = :k
         ORDER BY o.table_name, o.generation DESC"""), {"t": tenant_id, "v": version_id, "k": kind}).mappings().all()
    return {r["table_name"]: dict(r) for r in rows}


def _pending(session, tenant_id: str, version_id: str, kind: str) -> set[str]:
    rows = session.execute(text("""
        SELECT DISTINCT e.table_name
          FROM snapshot_events e JOIN snapshot_manifests m ON m.id = e.manifest_id
         WHERE m.tenant_id = CAST(:t AS uuid) AND m.version_id = CAST(:v AS uuid) AND e.event = 'tombstone'
           AND e.table_name IS NOT NULL
           AND e.created_at > COALESCE((SELECT max(o.created_at) FROM snapshot_objects o
                                         WHERE o.manifest_id = m.id AND o.kind = :k AND o.table_name = e.table_name),
                                       '-infinity'::timestamptz)
           AND EXISTS (SELECT 1 FROM snapshot_objects o WHERE o.manifest_id = m.id AND o.kind = :k
                        AND o.table_name = e.table_name)"""),
        {"t": tenant_id, "v": version_id, "k": kind}).fetchall()
    return {r[0] for r in rows}


def pending_tombstones(session, tenant_id: str, version_id: str, kind: str = "table") -> set[str]:
    """Table names with a tombstone newer than the current generation."""
    return _pending(session, tenant_id, version_id, kind)


def record_tombstones(session, tenant_id: str, files: dict[str, int], request_id: str) -> int:
    """One ``tombstone`` event per sealed object the erasure found rows in. ``files`` is ``{object name: rows}``
    as scan_extracts reports it. Returns the number of events written; counts only, never a key or a value."""
    n = 0
    for name, rows in files.items():
        for mid, kind, table in session.execute(text("""
                SELECT DISTINCT o.manifest_id::text, o.kind, o.table_name FROM snapshot_objects o
                 WHERE o.tenant_id = CAST(:t AS uuid) AND o.object_key = :k"""),
                {"t": tenant_id, "k": name}).fetchall():
            session.execute(text("""
                INSERT INTO snapshot_events (tenant_id, manifest_id, event, table_name, detail, actor_label)
                VALUES (CAST(:t AS uuid), CAST(:m AS uuid), 'tombstone', :tbl, CAST(:d AS jsonb), 'erasure')"""),
                {"t": tenant_id, "m": mid, "tbl": table,
                 "d": json.dumps({"rows": int(rows), "request_id": request_id, "kind": kind})})
            n += 1
    return n


def compact(session, tenant_id: str, manifest_id: str, table: str, kind: str = "table") -> dict:
    """Rewrite the object without the suppressed rows under the same key and append generation + 1.
    Generation 1's row is never touched, so the manifest digest stays what was sealed.

    ponytail: the object is read whole, as suppression.filter_parquet does; stream by row group if objects outgrow
    a request."""
    from api.services import storage, suppression

    cur = session.execute(text("""
        SELECT id::text, object_key, generation FROM snapshot_objects
         WHERE tenant_id = CAST(:t AS uuid) AND manifest_id = CAST(:m AS uuid) AND kind = :k AND table_name = :tbl
         ORDER BY generation DESC LIMIT 1"""), {"t": tenant_id, "m": manifest_id, "k": kind, "tbl": table}).fetchone()
    if cur is None:
        return {"compacted": False, "reason": "no such object"}
    oid, key, gen = cur
    bucket = _bucket()
    data = storage.download_file(bucket, key)
    new, counts, _ = suppression.filter_parquet(key, data)
    removed = sum(counts.values())
    if not removed:
        return {"compacted": False, "reason": "nothing to remove"}
    storage.upload_file(bucket, key, new, suppress=False)
    d = describe(table, kind, key, new)
    session.execute(text("""
        INSERT INTO snapshot_objects (tenant_id, manifest_id, kind, table_name, object_key, generation, row_count,
                                      bytes, sha256, schema_hash, supersedes, reason)
        VALUES (CAST(:t AS uuid), CAST(:m AS uuid), :k, :tbl, :key, :gen, :rows, :bytes, :sha, :sh, CAST(:sup AS uuid),
                'erasure')"""),
        {"t": tenant_id, "m": manifest_id, "k": kind, "tbl": table, "key": key, "gen": gen + 1, "rows": d.row_count,
         "bytes": d.bytes, "sha": d.sha256, "sh": d.schema_hash, "sup": oid})
    session.execute(text("""
        INSERT INTO snapshot_events (tenant_id, manifest_id, event, table_name, detail, actor_label)
        VALUES (CAST(:t AS uuid), CAST(:m AS uuid), 'compacted', :tbl, CAST(:d AS jsonb), 'erasure')"""),
        {"t": tenant_id, "m": manifest_id, "tbl": table,
         "d": json.dumps({"generation": gen + 1, "rows_removed": removed, "sha256": d.sha256})})
    session.commit()
    return {"compacted": True, "generation": gen + 1, "rows_removed": removed, "sha256": d.sha256}


def compact_files(session, tenant_id: str, files: dict[str, int]) -> int:
    """Compact every sealed object named in ``files`` (the erasure's hit list). Returns how many were rewritten."""
    n = 0
    for name in files:
        for mid, kind, table in session.execute(text("""
                SELECT DISTINCT o.manifest_id::text, o.kind, o.table_name FROM snapshot_objects o
                 WHERE o.tenant_id = CAST(:t AS uuid) AND o.object_key = :k"""),
                {"t": tenant_id, "k": name}).fetchall():
            n += bool(compact(session, tenant_id, mid, table, kind).get("compacted"))
    return n


def _hash_stored(bucket: str, key: str) -> tuple[str, int]:
    """sha256 and size of a stored object, streamed in 8 MiB parts."""
    from api.services.storage import get_minio_client

    resp = get_minio_client().get_object(bucket, key)
    h, size = hashlib.sha256(), 0
    try:
        for part in resp.stream(VERIFY_PART_BYTES):
            h.update(part)
            size += len(part)
    finally:
        resp.close()
        resp.release_conn()
    return h.hexdigest(), size


def _admins(session, tenant_id: str) -> list[str]:
    return [str(r[0]) for r in session.execute(text(
        "SELECT id FROM users WHERE tenant_id = CAST(:t AS uuid) AND role = 'admin'"), {"t": tenant_id})]


def verify(session, tenant_id: str, version_id: str, *, byte_budget: int | None = None) -> dict:
    """Recompute each current generation's sha256 from the stored bytes and compare. A mismatch appends
    ``verify_failed``, writes an audit row ``snapshot.verify_failed`` and tells the tenant's admins.
    ``byte_budget`` stops the walk once that many stored bytes were read (``complete`` is then False)."""
    mid = _manifest_id(session, tenant_id, version_id)
    if mid is None:
        return {"ok": False, "status": "no_manifest"}
    if session.execute(text("SELECT 1 FROM snapshot_events WHERE manifest_id = CAST(:m AS uuid) AND event = 'purged'"),
                       {"m": mid}).fetchone():
        return {"ok": False, "status": "purged"}
    bucket = _bucket()
    objs = [o for kind in ("table", "delta", "changedocs") for o in current_objects(session, tenant_id, version_id, kind).values()]
    read, checked, failed, complete = 0, 0, [], True
    for o in objs:
        if byte_budget is not None and read >= byte_budget:
            complete = False
            break
        try:
            sha, size = _hash_stored(bucket, o["object_key"])
        except Exception as e:  # noqa: BLE001 - a missing or unreadable object is a failed check, not a crash
            logger.warning("snapshot verify: %s unreadable: %s", o["object_key"], type(e).__name__)
            sha, size = "", 0
        read += size
        checked += 1
        if sha != o["sha256"] or size != int(o["bytes"]):
            failed.append(o["table_name"])
    ok = not failed
    session.execute(text("""
        INSERT INTO snapshot_events (tenant_id, manifest_id, event, detail, actor_label)
        VALUES (CAST(:t AS uuid), CAST(:m AS uuid), :ev, CAST(:d AS jsonb), 'verify')"""),
        {"t": tenant_id, "m": mid, "ev": "verified" if ok else "verify_failed",
         "d": json.dumps({"objects": checked, "bytes": read, "complete": complete, **({"tables": failed} if failed else {})})})
    if not ok:
        from api.services.notifications import create_notification_sync
        from api.services.purge import write_audit_row
        write_audit_row(session, tenant_id, None, "snapshot.verify_failed", "snapshot", version_id,
                        {"tables": failed, "objects_checked": checked})
        for uid in _admins(session, tenant_id):
            create_notification_sync(tenant_id, uid, "snapshot_verify_failed", "A stored snapshot changed",
                                     f"{len(failed)} stored object(s) of a snapshot no longer match their sealed digest.",
                                     f"/extractions/{version_id}", session)
    session.commit()
    return {"ok": ok, "status": "verified" if ok else "verify_failed", "objects_checked": checked, "bytes": read,
            "failed": failed, "complete": complete}


def mark_purged(session, tenant_id: str, version_id: str, actor_label: str | None) -> None:
    """Keep the manifest and its object rows as evidence and append ``purged``. No-op without a manifest."""
    mid = _manifest_id(session, tenant_id, version_id)
    if mid is None or session.execute(text(
            "SELECT 1 FROM snapshot_events WHERE manifest_id = CAST(:m AS uuid) AND event = 'purged'"),
            {"m": mid}).fetchone():
        return
    session.execute(text("""
        INSERT INTO snapshot_events (tenant_id, manifest_id, event, detail, actor_label)
        VALUES (CAST(:t AS uuid), CAST(:m AS uuid), 'purged', '{}'::jsonb, :a)"""),
        {"t": tenant_id, "m": mid, "a": actor_label})


def manifest(session, tenant_id: str, version_id: str) -> dict | None:
    """Header, current objects, events (the response of GET /snapshots/{version_id}/manifest). None when unsealed."""
    h = session.execute(text("""
        SELECT id::text AS id, version_id::text AS version_id, manifest_sha256, sealed_at, sealed_by, extraction_mode,
               system_id, baseline_version_id::text AS baseline_version_id, table_count, row_count, bytes
          FROM snapshot_manifests WHERE tenant_id = CAST(:t AS uuid) AND version_id = CAST(:v AS uuid)"""),
        {"t": tenant_id, "v": version_id}).mappings().fetchone()
    if h is None:
        return None
    objs = session.execute(text("""
        SELECT kind, table_name, generation, row_count, bytes, sha256, schema_hash, reason
          FROM snapshot_objects WHERE manifest_id = CAST(:m AS uuid) ORDER BY kind, table_name, generation"""),
        {"m": h["id"]}).mappings().all()
    events = session.execute(text("""
        SELECT event, table_name, detail, created_at FROM snapshot_events
         WHERE manifest_id = CAST(:m AS uuid) ORDER BY created_at, id"""), {"m": h["id"]}).mappings().all()
    last = next(({"at": e["created_at"], "ok": e["event"] == "verified"} for e in reversed(events)
                 if e["event"] in ("verified", "verify_failed")), None)
    return {
        **{k: h[k] for k in ("version_id", "manifest_sha256", "sealed_at", "sealed_by", "extraction_mode", "system_id",
                              "baseline_version_id", "table_count", "row_count", "bytes")},
        "purged": any(e["event"] == "purged" for e in events),
        "objects": [{"kind": o["kind"], "table": o["table_name"], "generation": o["generation"],
                     "row_count": o["row_count"], "bytes": o["bytes"], "sha256": o["sha256"],
                     "schema_hash": o["schema_hash"], "reason": o["reason"]} for o in objs],
        "events": [{"event": e["event"], "table": e["table_name"],
                    "detail": e["detail"] if isinstance(e["detail"], dict) else json.loads(e["detail"] or "{}"),
                    "at": e["created_at"]} for e in events],
        "pending_tombstones": sorted(_pending(session, tenant_id, version_id, "table")),
        "last_verified": last,
    }


def _stream_describe(bucket: str, key: str, table: str, kind: str) -> SealedObject:
    """Digest a stored object without holding it in memory: stream to a temp file while hashing, read the footer."""
    import pyarrow.parquet as pq

    from api.services.storage import get_minio_client

    resp = get_minio_client().get_object(bucket, key)
    h, size = hashlib.sha256(), 0
    with tempfile.NamedTemporaryFile(suffix=".parquet") as tmp:
        try:
            for part in resp.stream(VERIFY_PART_BYTES):
                h.update(part)
                tmp.write(part)
                size += len(part)
        finally:
            resp.close()
            resp.release_conn()
        tmp.flush()
        pf = pq.ParquetFile(tmp.name)
        return SealedObject(kind, table, key, int(pf.metadata.num_rows), size, h.hexdigest(), schema_hash(pf.schema_arrow))


def backfill(session, tenant_id: str, version_id: str) -> str | None:
    """Seal an existing version from its stored objects (sealed_by 'backfill': it proves no change since now).
    None when the version is unknown or has no objects left."""
    from api.services import storage

    existing = _manifest_id(session, tenant_id, version_id)
    if existing:
        return existing
    row = session.execute(text("SELECT metadata FROM analysis_versions WHERE tenant_id = CAST(:t AS uuid) "
                               "AND id = CAST(:v AS uuid)"), {"t": tenant_id, "v": version_id}).fetchone()
    if row is None:
        return None
    meta = row[0] or {}
    path = meta.get("dataset_path")
    if not isinstance(path, str) or not path.startswith(f"staging/{tenant_id}/"):
        return None
    bucket = _bucket()
    found: list[tuple[str, str, str]] = []  # (kind, table, key)
    if path.endswith("/"):
        found = [("table", table_of_object(n), n) for n, _ in storage.list_prefix(bucket, path) if n.endswith(".parquet")]
    elif storage.object_size(bucket, path) is not None:
        found = [("table", "upload", path)]
    for n, _ in storage.list_prefix(bucket, delta_prefix(tenant_id, version_id)):
        if n.endswith(".parquet"):
            t = table_of_object(n)
            found.append(("changedocs" if t == "CDHDR" else "delta", t, n))
    if not any(k == "table" for k, _, _ in found):
        return None
    objects = [_stream_describe(bucket, n, t, k) for k, t, n in found]
    delta = meta.get("delta") if isinstance(meta.get("delta"), dict) else {}
    base = delta.get("baseline_version_id")
    mode = "upload" if not meta.get("system_id") else ("delta" if base else "full")
    return seal(session, tenant_id, version_id, objects, system_id=meta.get("system_id"), extraction_mode=mode,
                baseline_version_id=base, sealed_by="backfill")
