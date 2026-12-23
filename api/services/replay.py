"""Replay: re-run a rule set on a past snapshot and prove the result (migration 199, docs/phase2 section 9.5).

A replay never writes to findings, finding_records, record_issues or the work list. It runs the stored run input
bundle through the current engine, writes a canonical three-file JSON Lines artefact to object storage, and records
its digests in ``replay_runs`` beside the digests recorded when the run first finished (``kind = 'original'``).

Byte for byte is defined on that artefact (section 9.4) and only under the conditions listed in ``guarantee``.
"""
from __future__ import annotations

import hashlib
import json
import logging
import tempfile
import uuid
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
from decimal import ROUND_HALF_EVEN, Decimal
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator

from sqlalchemy import event, text

logger = logging.getLogger("meridian.replay")

PARTS = {"findings": "findings.jsonl", "records": "records.jsonl", "worklist": "worklist.jsonl"}
_BATCH = 50_000
_SIX = Decimal("0.000001")


class ReplayError(Exception):
    """A refusal with the HTTP status the route reports."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


# --- canonical lines (section 9.4) -------------------------------------------------------------------------

def _line(obj: dict) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8") + b"\n"


def rate_str(v: Any) -> str | None:
    """A rate or score as a string with six decimals. float and Decimal go through the same decimal text."""
    if v is None:
        return None
    return str(Decimal(str(v)).quantize(_SIX, rounding=ROUND_HALF_EVEN))


def finding_obj(row: dict) -> dict:
    affected = int(row.get("affected_count") or 0)
    error = row.get("error") or None
    return {
        "module": row.get("module"), "check_id": row.get("check_id"), "field": row.get("field") or "",
        "severity": row.get("severity"), "dimension": row.get("dimension"),
        "passed": bool(row["passed"]) if row.get("passed") is not None else (affected == 0 and not error),
        "affected_count": affected, "total_count": int(row.get("total_count") or 0),
        "pass_rate": rate_str(row.get("pass_rate")), "rule_hash": row.get("rule_hash") or None, "error": error,
    }


def _hex(v: Any) -> str | None:
    if v is None:
        return None
    return bytes(v).hex() if not isinstance(v, str) else v


def record_obj(row: dict) -> dict:
    return {"module": row.get("module"), "check_id": row.get("check_id"), "grain": row.get("grain") or None,
            "record_key": row.get("record_key"), "input_hash": _hex(row.get("input_hash"))}


def canonical_findings(rows: Iterable[dict]) -> Iterator[bytes]:
    """findings.jsonl lines, ordered by module then check_id."""
    for o in sorted((finding_obj(r) for r in rows), key=lambda o: (o["module"], o["check_id"])):
        yield _line(o)


def canonical_records(rows: Iterable[dict], presorted: bool = False) -> Iterator[bytes]:
    """records.jsonl lines, ordered by check_id then record_key. ``presorted``: the caller sorts (millions of
    rows arrive from a database or DuckDB sort); an out-of-order row then raises instead of being reordered."""
    objs: Iterator[dict] = (record_obj(r) for r in rows)
    if not presorted:
        objs = iter(sorted(objs, key=lambda o: (o["check_id"], o["record_key"])))
    prev = None
    for o in objs:
        k = (o["check_id"], o["record_key"])
        if presorted and prev is not None and k < prev:
            raise ValueError("records are not in (check_id, record_key) order")
        prev = k
        yield _line(o)


def worklist_state(decision: str | None, decision_hash: bytes | None, record_hash: bytes | None) -> str:
    """The work list state of a failing record under the decision standing at the pinned ledger position."""
    if decision in ("reject", "waive"):
        # a decision or record without a hash is not tied to values: it stays accepted, as carry-forward leaves it
        if decision_hash is None or record_hash is None or bytes(decision_hash) == bytes(record_hash):
            return "accepted"
        return "open_input_changed"
    if decision in ("accept", "fix_value"):
        return "fix_approved"
    return "open"  # no decision, withdraw, reopen


def _ts(v: Any) -> str | None:
    if v is None:
        return None
    if isinstance(v, str):
        return v
    v = v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    return v.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def worklist_obj(rec: dict, dec: dict | None) -> dict:
    d = dec or {}
    dh = d.get("input_hash")
    return {**record_obj(rec),
            "state": worklist_state(d.get("decision"), bytes.fromhex(_hex(dh) or "") if dh else None,
                                    bytes.fromhex(rec["input_hash"]) if rec.get("input_hash") else None),
            "decision": d.get("decision"), "decision_seq": d.get("ledger_seq"), "decided_at": _ts(d.get("decided_at")),
            "actor_label": d.get("actor_label"), "approver_label": d.get("approver_label")}


class _Sink:
    """Writes lines to a file and hashes them as they go."""

    def __init__(self, path: Path | None = None):  # no path: hash only
        self.sha, self.n = hashlib.sha256(), 0
        self._f = open(path, "wb") if path else None

    def write(self, lines: Iterable[bytes]) -> "_Sink":
        for b in lines:
            if self._f:
                self._f.write(b)
            self.sha.update(b)
            self.n += 1
        return self

    def close(self) -> str:
        if self._f:
            self._f.close()
        return self.sha.hexdigest()


def result_digest(findings: str, records: str, worklist: str) -> str:
    return hashlib.sha256(f"{findings}\n{records}\n{worklist}\n".encode()).hexdigest()


# --- the original run, read back from Postgres -------------------------------------------------------------

def _scope(meta: dict) -> str:
    base = meta.get("system_id") or "upload"
    return f"sandbox:{base}" if meta.get("sandbox") is True else base


def original_findings(session, tenant_id: str, version_id: str) -> Iterator[dict]:
    """Rule findings of the stored run in canonical order (bytewise: C collation matches DuckDB and Python)."""
    sql = text("""
        SELECT module, check_id, details->>'field_checked' AS field, severity, dimension, affected_count,
               total_count, pass_rate, details->>'rule_hash' AS rule_hash, details->>'error' AS error
          FROM findings
         WHERE tenant_id = CAST(:t AS uuid) AND version_id = CAST(:v AS uuid) AND finding_type = 'rule'
         ORDER BY module COLLATE "C", check_id COLLATE "C" """)
    for r in session.execute(sql.execution_options(stream_results=True), {"t": tenant_id, "v": version_id}).mappings():
        yield dict(r)


def original_records(session, tenant_id: str, version_id: str, after: tuple[str, str] | None = None) -> Iterator[dict]:
    seek = ('AND (fr.check_id COLLATE "C", fr.record_key COLLATE "C") > (CAST(:ac AS text) COLLATE "C", '
            'CAST(:ak AS text) COLLATE "C")') if after else ""
    sql = text(f"""
        SELECT fr.module, fr.check_id, fr.grain, fr.record_key, encode(fr.input_hash, 'hex') AS input_hash
          FROM finding_records fr
          JOIN findings f ON f.version_id = fr.version_id AND f.check_id = fr.check_id AND f.tenant_id = fr.tenant_id
                         AND f.finding_type = 'rule'
         WHERE fr.tenant_id = CAST(:t AS uuid) AND fr.version_id = CAST(:v AS uuid) {seek}
         ORDER BY fr.check_id COLLATE "C", fr.record_key COLLATE "C" """)
    p = {"t": tenant_id, "v": version_id, **({"ac": after[0], "ak": after[1]} if after else {})}
    for r in session.execute(sql.execution_options(stream_results=True), p).mappings():
        yield dict(r)


def _ledger_head_seq(session, tenant_id: str) -> int:
    from api.services import ledger
    return int((ledger.head(session, tenant_id) or {}).get("last_seq") or 0)


def _anchor(session, tenant_id: str) -> None:
    from api.services import ledger
    try:
        ledger.anchor(session, tenant_id)
    except Exception as e:  # an anchor that cannot be written never blocks a run or a replay
        from checks.base import reraise_soft_limit
        reraise_soft_limit(e)
        logger.warning("ledger anchor not written: %s", e)


def engine_version() -> str | None:
    p = Path("/app/VERSION")
    return p.read_text().strip() if p.exists() else None


def record_original(session, tenant_id: str, version_id: str) -> str | None:
    """The digests of the run as stored, the ledger position at that moment, and the engine that ran it. Reads
    findings and finding_records with server-side cursors; writes nothing to object storage."""
    from api.config import settings
    if not settings.replay:
        return None
    tenant_id, version_id = str(tenant_id), str(version_id)
    meta = session.execute(text(
        "SELECT metadata FROM analysis_versions WHERE id = CAST(:v AS uuid) AND tenant_id = CAST(:t AS uuid)"),
        {"v": version_id, "t": tenant_id}).scalar()
    if meta is None:
        return None
    bundle = meta.get("input_bundle")
    modules = _run_modules(session, tenant_id, meta, bundle)
    seq = _ledger_head_seq(session, tenant_id)  # the position the work list is derived at
    fs = _Sink().write(canonical_findings(original_findings(session, tenant_id, version_id)))
    rs = _Sink().write(canonical_records(original_records(session, tenant_id, version_id), presorted=True))
    f_sha, r_sha = fs.close(), rs.close()
    w_sha = _worklist_digest(session, tenant_id, version_id, meta, seq)
    manifest_sha = _manifest_sha(session, tenant_id, version_id)
    rule_set = meta.get("rule_set") or _bundle_rule_set(session, tenant_id, bundle)
    eng = _bundle_engine(session, tenant_id, bundle) or engine_version()
    counts = {"findings": fs.n, "failing_records": rs.n}
    vals = {"t": tenant_id, "v": version_id, "b": bundle, "rs": rule_set, "ev": eng, "m": manifest_sha, "seq": seq,
            "mods": modules, "f": f_sha, "r": r_sha, "w": w_sha, "res": result_digest(f_sha, r_sha, w_sha),
            "c": json.dumps(counts)}
    rid = session.execute(text("""
        SELECT id::text FROM replay_runs WHERE tenant_id = CAST(:t AS uuid) AND version_id = CAST(:v AS uuid)
           AND kind = 'original' AND bundle_sha256 IS NOT DISTINCT FROM :b"""), vals).scalar()
    if rid:
        session.execute(text("""
            UPDATE replay_runs SET rule_set = :rs, engine_version = :ev, manifest_sha256 = :m, ledger_seq = :seq,
                   modules = :mods, findings_sha256 = :f, records_sha256 = :r, worklist_sha256 = :w,
                   result_sha256 = :res, counts = CAST(:c AS jsonb), status = 'done', finished_at = now(),
                   created_at = now() WHERE id = CAST(:id AS uuid)"""), {**vals, "id": rid})
    else:
        rid = session.execute(text("""
            INSERT INTO replay_runs (tenant_id, version_id, kind, rules, bundle_sha256, rule_set, engine_version,
                                     manifest_sha256, ledger_seq, modules, status, findings_sha256, records_sha256,
                                     worklist_sha256, result_sha256, counts, guarantee, finished_at)
            VALUES (CAST(:t AS uuid), CAST(:v AS uuid), 'original', 'as_run', :b, :rs, :ev, :m, :seq, :mods, 'done',
                    :f, :r, :w, :res, CAST(:c AS jsonb), '{}'::jsonb, now()) RETURNING id::text"""), vals).scalar()
    _anchor(session, tenant_id)
    return rid


def _worklist_digest(session, tenant_id, version_id, meta, seq) -> str:
    from api.services import ledger
    sink = _Sink()
    sink.write(_worklist_lines(original_records(session, tenant_id, version_id),
                               ledger.as_of(session, tenant_id, _scope(meta), seq)))
    return sink.close()


def _worklist_lines(records: Iterable[dict], decisions: Iterable[dict]) -> Iterator[bytes]:
    """Records (in canonical order) joined to the decision standing for each. The decisions fit in memory: one per
    decided record, not one per failing record."""
    standing = {(d["check_id"], d["record_key"]): d for d in decisions if d.get("record_key") is not None}
    for rec in records:
        yield _line(worklist_obj(rec, standing.get((rec["check_id"], rec["record_key"]))))


def _run_modules(session, tenant_id, meta, bundle) -> list[str]:
    if bundle:
        try:
            from api.services import replay_inputs
            return list(replay_inputs.load(session, tenant_id, bundle).modules)
        except Exception as e:
            from checks.base import reraise_soft_limit
            reraise_soft_limit(e)
            logger.warning("bundle %s modules not read: %s", bundle[:12], e)
    only = (meta.get("analysis_options") or {}).get("modules")
    return [m for m in meta.get("modules", []) if not only or m in only]


def _bundle_row(session, tenant_id, bundle) -> dict:
    if not bundle:
        return {}
    r = session.execute(text("SELECT rule_set, engine_version FROM run_input_bundles "
                             "WHERE tenant_id = CAST(:t AS uuid) AND sha256 = :s"), {"t": tenant_id, "s": bundle}).mappings().first()
    return dict(r) if r else {}


def _bundle_rule_set(session, tenant_id, bundle) -> str | None:
    return _bundle_row(session, tenant_id, bundle).get("rule_set")


def _bundle_engine(session, tenant_id, bundle) -> str | None:
    return _bundle_row(session, tenant_id, bundle).get("engine_version")


def _manifest_sha(session, tenant_id, version_id) -> str | None:
    from api.services import snapshot_store
    m = snapshot_store.manifest(session, tenant_id, version_id)
    return (m or {}).get("manifest_sha256")


# --- request -----------------------------------------------------------------------------------------------

def _original(session, tenant_id: str, version_id: str) -> dict | None:
    r = session.execute(text("""
        SELECT id::text AS id, bundle_sha256, ledger_seq, modules, engine_version, manifest_sha256, result_sha256,
               rule_set, created_at
          FROM replay_runs WHERE tenant_id = CAST(:t AS uuid) AND version_id = CAST(:v AS uuid) AND kind = 'original'
         ORDER BY created_at DESC LIMIT 1"""), {"t": tenant_id, "v": version_id}).mappings().first()
    return dict(r) if r else None


def request(session, tenant_id: str, version_id: str, *, rules: str = "as_run", ledger_seq: int | None = None,
            modules: list[str] | None = None, actor=None) -> dict:
    """Creates the row and queues the job after the caller's commit. Raises ReplayError (404, 409, 410)."""
    from api.config import settings
    from api.services import snapshot_store
    if not settings.replay:
        raise ReplayError(409, "Replay is turned off on this installation.")
    if rules not in ("as_run", "current"):
        raise ReplayError(422, "rules must be as_run or current.")
    tenant_id, version_id = str(tenant_id), str(version_id)
    meta = session.execute(text(
        "SELECT metadata FROM analysis_versions WHERE id = CAST(:v AS uuid) AND tenant_id = CAST(:t AS uuid)"),
        {"v": version_id, "t": tenant_id}).scalar()
    if meta is None:
        raise ReplayError(404, "No such run.")
    man = snapshot_store.manifest(session, tenant_id, version_id)
    if man is None:
        raise ReplayError(409, "This run has no sealed snapshot to replay.")
    if man.get("purged"):
        raise ReplayError(410, "The data of this run has been purged and cannot be replayed.")
    orig = _original(session, tenant_id, version_id)
    if rules == "as_run" and not (orig and orig["bundle_sha256"]):
        raise ReplayError(409, "This run kept no record of its rules, so only today's rules can be replayed.")
    run_modules = list((orig or {}).get("modules") or _run_modules(session, tenant_id, meta, None))
    if modules:
        unknown = sorted(set(modules) - set(run_modules))
        if unknown:
            raise ReplayError(422, f"Not part of that run: {', '.join(unknown)}")
        run_modules = [m for m in run_modules if m in modules]
    seq = ledger_seq if ledger_seq is not None else (orig["ledger_seq"] if orig else _ledger_head_seq(session, tenant_id))
    _anchor(session, tenant_id)
    rid = session.execute(text("""
        INSERT INTO replay_runs (tenant_id, version_id, kind, rules, bundle_sha256, rule_set, manifest_sha256,
                                 ledger_seq, modules, status, original_id, requested_by, requested_by_label, guarantee)
        VALUES (CAST(:t AS uuid), CAST(:v AS uuid), 'replay', :rules, :b, :rs, :m, :seq, :mods, 'queued',
                CAST(:oid AS uuid), CAST(:u AS uuid), :ul, '{}'::jsonb) RETURNING id::text"""),
        {"t": tenant_id, "v": version_id, "rules": rules, "b": (orig or {}).get("bundle_sha256"),
         "rs": (orig or {}).get("rule_set"), "m": man.get("manifest_sha256"), "seq": int(seq), "mods": run_modules,
         "oid": (orig or {}).get("id"), "u": getattr(actor, "user_id", None), "ul": getattr(actor, "email", None)}).scalar()
    job_id = str(uuid.uuid4())

    def send(_session) -> None:  # after the caller's commit: the worker must find the row
        from workers.celery_app import celery_app
        celery_app.send_task("workers.tasks.replay.run_replay", args=[tenant_id, rid], task_id=job_id)

    event.listen(session, "after_commit", send, once=True)
    return {"id": rid, "job_id": job_id}


# --- execution ---------------------------------------------------------------------------------------------

@contextmanager
def checks_slot(engine) -> Iterator[str | None]:
    """One of the run_checks slots (same advisory locks), or None when every slot is taken: a replay and an
    analysis never share the worker's memory."""
    from workers.tasks.run_checks import _CHECKS_SLOTS, _SLOT_KEY
    lock = engine.connect()
    slot = None
    try:
        slot = next((k for k in (f"{_SLOT_KEY}{i}" for i in range(_CHECKS_SLOTS))
                     if lock.execute(text("SELECT pg_try_advisory_lock(hashtext(:k))"), {"k": k}).scalar()), None)
        yield slot
    finally:
        try:
            lock.execute(text("SELECT pg_advisory_unlock_all()"))
        finally:
            lock.close()


def _set(session, replay_id: str, **cols) -> None:
    sets = ", ".join(f"{k} = {'CAST(:' + k + ' AS jsonb)' if k in ('counts', 'diff', 'guarantee') else ':' + k}" for k in cols)
    vals = {k: (json.dumps(v) if k in ("counts", "diff", "guarantee") else v) for k, v in cols.items()}
    session.execute(text(f"UPDATE replay_runs SET {sets} WHERE id = CAST(:id AS uuid)"), {**vals, "id": replay_id})


def execute(session, tenant_id: str, replay_id: str) -> dict:
    """Runs one queued replay. The caller holds a checks slot. Never writes to the analysis tables."""
    from checks.base import reraise_soft_limit
    tenant_id, replay_id = str(tenant_id), str(replay_id)
    row = session.execute(text("SELECT * FROM replay_runs WHERE id = CAST(:i AS uuid) AND tenant_id = CAST(:t AS uuid)"),
                          {"i": replay_id, "t": tenant_id}).mappings().first()
    if row is None:
        raise LookupError(replay_id)
    row = dict(row)
    _set(session, replay_id, status="running", error=None)
    session.commit()
    try:
        out = _execute(session, tenant_id, row)
        session.commit()
        return out
    except Exception as e:
        reraise_soft_limit(e)
        session.rollback()
        logger.exception("replay %s failed", replay_id)
        msg = e.message if isinstance(e, ReplayError) else f"{type(e).__name__}: {e}"[:500]
        _set(session, replay_id, status="failed", error=msg, finished_at=datetime.now(timezone.utc))
        session.commit()
        return {"status": "failed", "error": msg}


def _guarantee(session, tenant_id: str, row: dict, orig: dict | None, inputs, man: dict) -> dict:
    reasons: list[str] = []
    if row["rules"] == "current":
        reasons.append("current_rules")
    if row["bundle_sha256"] is None:
        reasons.append("inputs_reconstructed")
    if orig and (orig["engine_version"] or None) != engine_version():
        reasons.append("engine_version")
    since = orig["created_at"] if orig else None
    if since is not None and any(
            e.get("event") in ("tombstone", "compacted") and _as_dt(e.get("at")) and _as_dt(e["at"]) > since
            for e in (man.get("events") or [])):
        reasons.append("erasure_applied")
    if inputs is not None and row["rules"] == "as_run" and _shared_differ(inputs):
        reasons.append("shared_files")
    return {"byte_exact": not reasons, "reasons": reasons}


def _as_dt(v: Any) -> datetime | None:
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def _shared_differ(inputs) -> bool:
    """The value lexicon and population tables are read from the installed files, not from the bundle."""
    root = Path(__file__).resolve().parents[2]
    here = {"value_lexicon.yaml": root / "checks" / "rules" / "value_lexicon.yaml",
            "populations.yaml": root / "sap" / "dictionaries" / "populations.yaml"}
    for name, content in (inputs.shared_files or {}).items():
        p = here.get(Path(name).name)
        if p is not None and p.exists() and p.read_bytes() != content:
            return True
    return False


def _execute(session, tenant_id: str, row: dict) -> dict:
    from api.config import settings
    from api.services import columnar, ledger, replay_inputs, snapshot_store, storage
    version_id, replay_id = str(row["version_id"]), str(row["id"])
    man = snapshot_store.manifest(session, tenant_id, version_id)
    if man is None:
        raise ReplayError(409, "This run has no sealed snapshot to replay.")
    if man.get("purged"):
        raise ReplayError(410, "The data of this run has been purged and cannot be replayed.")
    meta = session.execute(text("SELECT metadata FROM analysis_versions WHERE id = CAST(:v AS uuid)"),
                           {"v": version_id}).scalar() or {}
    inputs = replay_inputs.load(session, tenant_id, row["bundle_sha256"]) if row["bundle_sha256"] else None
    orig = _original(session, tenant_id, version_id)
    key = ledger.tenant_key(session, tenant_id)
    session.commit()  # the engine below holds no transaction open for hours

    with tempfile.TemporaryDirectory(prefix="meridian-replay-") as tmp_s:
        tmp = Path(tmp_s)
        findings, records_dir = _run_engine(session, tenant_id, version_id, meta, inputs, row["rules"],
                                            list(row["modules"]), tmp, key)
        sinks = {"findings": _Sink(tmp / PARTS["findings"]).write(canonical_findings(findings))}
        with columnar.connect() as con:
            glob = str(records_dir / "*.parquet")
            sql = ("SELECT module, check_id, grain, record_key, input_hash FROM read_parquet(?) "
                   "ORDER BY check_id, record_key")

            def sorted_records() -> Iterator[dict]:
                prev = None
                for batch in columnar.stream(con, sql, [glob]):
                    for r in batch.to_pylist():
                        k = (r["check_id"], r["record_key"])
                        if k != prev:  # a key reported twice by one check is one failing record
                            prev = k
                            yield r

            sinks["records"] = _Sink(tmp / PARTS["records"]).write(canonical_records(sorted_records(), presorted=True))
            standing = {(d["check_id"], d["record_key"]): d
                        for d in ledger.as_of(session, tenant_id, _scope(meta), int(row["ledger_seq"]))
                        if d.get("record_key") is not None}
            states: dict[str, int] = {}

            def wl() -> Iterator[bytes]:
                for r in sorted_records():
                    o = worklist_obj(r, standing.get((r["check_id"], r["record_key"])))
                    states[o["state"]] = states.get(o["state"], 0) + 1
                    yield _line(o)

            sinks["worklist"] = _Sink(tmp / PARTS["worklist"]).write(wl())
        sha = {p: s.close() for p, s in sinks.items()}
        result = result_digest(sha["findings"], sha["records"], sha["worklist"])
        prefix = f"replays/{tenant_id}/{replay_id}/"
        client = storage.get_minio_client()
        for part, name in PARTS.items():
            client.fput_object(settings.minio_bucket_reports, prefix + name, str(tmp / name), "application/x-ndjson")
        diff = _diff_counts(session, tenant_id, version_id, tmp)
    guarantee = _guarantee(session, tenant_id, row, orig, inputs, man)
    _set(session, replay_id, status="done", result_prefix=prefix, findings_sha256=sha["findings"],
         records_sha256=sha["records"], worklist_sha256=sha["worklist"], result_sha256=result,
         counts={"findings": sinks["findings"].n, "failing_records": sinks["records"].n, "worklist": states},
         original_id=orig["id"] if orig else None,
         matches_original=(result == orig["result_sha256"]) if orig and orig["result_sha256"] else None,
         diff=diff, guarantee=guarantee, manifest_sha256=man.get("manifest_sha256"),
         engine_version=engine_version(), finished_at=datetime.now(timezone.utc))
    return {"status": "done", "id": replay_id, "result_sha256": result, "guarantee": guarantee}


# --- the engine --------------------------------------------------------------------------------------------

class _Spool:
    """Failing records written to Parquet parts as they stream out of the rules, so no run holds them all."""

    def __init__(self, directory: Path):
        directory.mkdir(parents=True, exist_ok=True)
        self.dir, self.parts = directory, 0
        self.cols: dict[str, list] = {k: [] for k in ("module", "check_id", "grain", "record_key", "input_hash")}

    def add(self, module: str, check_id: str, grain: str | None, keys: list[str], hashes: list[str | None]) -> None:
        n = len(keys)
        self.cols["module"] += [module] * n
        self.cols["check_id"] += [check_id] * n
        self.cols["grain"] += [grain or None] * n
        self.cols["record_key"] += keys
        self.cols["input_hash"] += hashes
        if len(self.cols["record_key"]) >= _BATCH:
            self.flush()

    def flush(self) -> None:
        import pyarrow as pa
        import pyarrow.parquet as pq
        if self.cols["record_key"]:
            pq.write_table(pa.table({k: pa.array(v, pa.string()) for k, v in self.cols.items()}),
                           self.dir / f"part-{self.parts:06d}.parquet")
            self.parts += 1
            self.cols = {k: [] for k in self.cols}


@contextmanager
def _rules_from(inputs, tmp: Path) -> Iterator[None]:
    """Point the rule loader at the run's own rule files, in this process, for the duration."""
    from checks import runner
    root = tmp / "rules"
    for rel, content in inputs.rule_files.items():
        p = (root / rel).resolve()
        if root.resolve() not in p.parents:
            raise ValueError(f"rule file path leaves the rules directory: {rel}")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content)
    old = runner.RULES_DIR
    runner.RULES_DIR = root
    runner.generated_rule_ids.cache_clear()
    runner.is_overlay.cache_clear()
    try:
        yield
    finally:
        runner.RULES_DIR = old
        runner.generated_rule_ids.cache_clear()
        runner.is_overlay.cache_clear()


def finding_row(r) -> dict:
    d = r.details or {}
    return {"module": r.module, "check_id": r.check_id, "field": d.get("field_checked"), "severity": r.severity,
            "dimension": r.dimension, "affected_count": r.affected_count, "total_count": r.total_count,
            "pass_rate": r.pass_rate, "rule_hash": d.get("rule_hash"), "error": r.error}


def _run_engine(session, tenant_id: str, version_id: str, meta: dict, inputs, rules: str, modules: list[str],
                tmp: Path, hkey: bytes) -> tuple[list[dict], Path]:
    """The rules of the run, on the snapshot's own data. Returns the finding rows and the directory of spooled
    failing records. Mirrors workers/tasks/run_checks._run_checks for what decides a result: the same dataset
    loader, frames, reference values, overrides, generated rules, as-of date, the Z-table pass and the DDIC
    conformance pass. Writes nothing to the database."""
    import pandas as pd
    from api.services import ledger
    from api.services.source_design import dictionary_for
    from checks import runner
    from checks.field_status_rules import load_config, suppressed_fields
    from sap.field_status_config import conversion_maps, resolve_all, resolve_material
    from workers import dataset
    from workers.tasks import run_checks as rc

    tid = str(tenant_id)
    system_id = meta.get("system_id")
    as_run = rules == "as_run" and inputs is not None
    dictionary = dictionary_for(session, system_id)
    # ponytail: the field-status customizing is read as it stands now (the bundle keeps the rules generated from
    # it, not the table); a change there since the run shows up as a diff, not as a claim of identity.
    fs_config = load_config(session, system_id)
    fs_suppressed = suppressed_fields(resolve_all(fs_config), resolve_material(fs_config, dictionary))
    fs_rules = list(inputs.generated_rules) if inputs else []
    extra = {f for r in fs_rules for f in [r.get("field"), *(r.get("fields") or [])] if f and "." in f}
    path = meta.get("dataset_path")
    if not path:
        raise ReplayError(409, "This run does not say where its data was read from.")
    frames, _df, _rows, _cols = dataset.load_dataset(path, dictionary, modules or None, extra=extra,
                                                     conversions=conversion_maps(fs_config), lazy=True)
    frames.incomplete = {c["table"] for c in meta.get("coverage") or [] if c.get("complete") is False or c.get("truncated")}
    frames.partial = {c["table"] for c in meta.get("coverage") or [] if c.get("partial")}
    engine = session.get_bind()
    if inputs is not None:
        live_refs = {k: set(v) for k, v in inputs.reference_values.items()}
        frames.config = {t: pd.DataFrame(rows) for t, rows in inputs.config_frames.items()}  # type: ignore[attr-defined]
        as_of, offset, cost_model = inputs.as_of, inputs.sap_utc_offset_seconds, inputs.cost_model
    else:  # a run from before wave 1: today's rules over the live references the source system holds now
        live_refs = rc._live_reference_values(engine, tid, meta)
        from checks.population import lookup_tables
        frames.config = rc._live_config_frames(engine, tid, meta, lookup_tables() - set(frames.frames))  # type: ignore[attr-defined]
        as_of, offset = rc.snapshot_as_of(session, meta), meta.get("sap_utc_offset_seconds")
        cost_model = session.execute(text("SELECT cost_model FROM tenants WHERE id = CAST(:t AS uuid)"), {"t": tid}).scalar() or {}
    frames.as_of = as_of
    if as_run:
        overrides = inputs.overrides
    else:
        from checks.overrides import load_overrides
        overrides = load_overrides(session)
    session.commit()

    spool = _Spool(tmp / "records")
    findings: list[dict] = []
    reported: dict[str, set[str]] = {}
    rule_fields = {r["id"]: r["fields"] for r in fs_rules if r.get("id") and r.get("fields")}
    from api.config import settings
    with_hashes = settings.ledger_input_hash

    def feed(r, report: bool = True) -> None:
        keys = r.failing_record_keys
        if not keys:
            return
        digests = getattr(r, "_input_digests", None) if with_hashes else None
        hashes = [(ledger.keyed(hkey, d).hex() if d is not None else None) for d in digests] if digests else [None] * len(keys)
        spool.add(r.module, r.check_id, r.grain, [str(k) for k in keys], hashes)
        if report:
            for col in rule_fields.get(r.check_id) or ([r.field] if r.field and "." in r.field else []):
                reported.setdefault(col, set()).update(keys)

    with (_rules_from(inputs, tmp) if as_run else nullcontext()):
        for module in modules:
            results = runner.run_checks(module, frames, tid, reference_values=live_refs, overrides=overrides,
                                        extra_rules=fs_rules, suppressed=fs_suppressed, cost_model=cost_model,
                                        as_of=as_of, sap_utc_offset_seconds=offset, on_result=feed)
            findings += [finding_row(r) for r in results]
            frames.clear_cache()
        findings += _post_passes(frames, dictionary, modules, fs_rules, live_refs, reported, tid, as_of, offset, feed,
                                 finding_row)
    spool.flush()
    return findings, spool.dir


def _post_passes(frames, dictionary, modules, fs_rules, live_refs, reported, tid, as_of, offset, feed, row) -> list[dict]:
    """The Z-table rules and the DDIC conformance pass, as the analysis runs them after the modules."""
    import yaml  # type: ignore[import-untyped]
    from checks.base import reraise_soft_limit
    from checks import runner
    out: list[dict] = []
    frames.clear_cache()
    try:
        from checks.ztables import discover_ztable_rules
        for rule in discover_ztable_rules(tenant_id=tid):
            if as_of:
                rule = {**rule, "_as_of": as_of}
            if offset is not None:
                rule = {**rule, "_sap_utc_offset_seconds": offset}
            cls = runner.REGISTRY.get(rule.get("check_class", ""))
            if cls is None:
                continue
            try:
                built = frames.frame_for(runner.rule_columns(rule), grain=rule.get("grain"),
                                         optional=cls(rule).optional_columns())
                res = cls(rule).run(built[0], key_cols=built[2], grain=built[1]) if built else None
                if res is not None:
                    feed(res)
                    out.append(row(res))
            except Exception as e:
                reraise_soft_limit(e)
                logger.warning("Z-table rule %s failed in replay: %s", rule.get("id"), e)
    except Exception as e:
        reraise_soft_limit(e)
        logger.warning("Z-table pass failed in replay: %s", e)
    frames.clear_cache()
    try:
        from checks.ddic_conformance import run_conformance
        from checks.frames import tables_of
        owner: dict[str, str] = {}
        value_checked = {r["field"] for r in fs_rules if r.get("field")
                         and r.get("check_class") in ("referential_check", "domain_value_check")}
        for m in modules:
            try:
                for t in tables_of(runner.get_required_columns(m)):
                    owner.setdefault(t, m)
                value_checked |= {r["field"] for r in yaml.safe_load(runner._find_module_yaml(m).read_text()).get("rules", [])
                                  if r.get("field") and r.get("check_class") in ("referential_check", "domain_value_check")}
            except FileNotFoundError:
                continue
        table_frames = dict(frames.frames)
        if frames.flat is not None:
            for t in frames.unsplittable:
                table_frames[t] = frames.flat[[c for c in frames.flat.columns if c.startswith(t + ".")]]
        for table, tdf in table_frames.items():
            keys = [f"{table}.{k}" for k in dictionary.keys(table)]
            for res in run_conformance(table, tdf, dictionary, owner.get(table, modules[0] if modules else ""),
                                       keys, live_refs, value_checked, reported):
                feed(res, report=False)
                out.append(row(res))
    except Exception as e:
        reraise_soft_limit(e)
        logger.warning("DDIC conformance pass failed in replay: %s", e)
    return out


# --- diff --------------------------------------------------------------------------------------------------

def _file_objs(path: Path) -> Iterator[dict]:
    with open(path, "rb") as f:
        for ln in f:
            yield json.loads(ln)


def merge_diff(orig: Iterator[dict], new: Iterator[dict], key: Callable[[dict], tuple]) -> Iterator[tuple[str, dict | None, dict | None]]:
    """Two key-ordered streams -> ('gone' | 'new' | 'changed', original, replay) for each difference."""
    o, n = next(orig, None), next(new, None)
    while o is not None or n is not None:
        if n is None or (o is not None and key(o) < key(n)):
            yield "gone", o, None
            o = next(orig, None)
        elif o is None or key(n) < key(o):
            yield "new", None, n
            n = next(new, None)
        else:
            if o != n:
                yield "changed", o, n
            o, n = next(orig, None), next(new, None)


_FKEY = lambda o: (o["module"], o["check_id"])  # noqa: E731
_RKEY = lambda o: (o["check_id"], o["record_key"])  # noqa: E731


def _diff_counts(session, tenant_id: str, version_id: str, tmp: Path) -> dict:
    out = {"findings_new": 0, "findings_gone": 0, "findings_changed": 0,
           "records_new": 0, "records_gone": 0, "records_changed": 0}
    for kind, orig, new, key, name in (
            ("findings", (finding_obj(r) for r in original_findings(session, tenant_id, version_id)),
             _file_objs(tmp / PARTS["findings"]), _FKEY, "findings"),
            ("records", (record_obj(r) for r in original_records(session, tenant_id, version_id)),
             _file_objs(tmp / PARTS["records"]), _RKEY, "records")):
        for change, _o, _n in merge_diff(iter(orig), new, key):
            out[f"{name}_{change}"] += 1
    return out


def _remote_objs(replay: dict, part: str) -> Iterator[dict]:
    for ln in _remote_lines(replay, part):
        yield json.loads(ln)


def _remote_lines(replay: dict, part: str) -> Iterator[bytes]:
    from api.config import settings
    from api.services import storage
    resp = storage.get_minio_client().get_object(settings.minio_bucket_reports, replay["result_prefix"] + PARTS[part])
    try:
        buf = b""
        for chunk in resp.stream(1 << 20):
            buf += chunk
            *lines, buf = buf.split(b"\n")
            yield from lines
        if buf:
            yield buf
    finally:
        resp.close()
        resp.release_conn()


def _get(session, tenant_id: str, replay_id: str) -> dict:
    r = session.execute(text("SELECT * FROM replay_runs WHERE id = CAST(:i AS uuid) AND tenant_id = CAST(:t AS uuid)"),
                        {"i": str(replay_id), "t": str(tenant_id)}).mappings().first()
    if r is None:
        raise LookupError(replay_id)
    return dict(r)


def diff_page(session, tenant_id: str, replay_id: str, kind: str, change: str, limit: int,
              after: str | None) -> dict:
    """One page of what differs between the replay and the stored run: {items: [{change, key, original, replay}],
    next}. Cursor: the last item's key, ``\\x1f``-joined."""
    if kind not in ("findings", "records") or change not in ("new", "gone", "changed"):
        raise ValueError("kind is findings or records; change is new, gone or changed")
    r = _get(session, tenant_id, replay_id)
    if r["kind"] != "replay" or r["status"] != "done" or not r["result_prefix"]:
        return {"items": [], "next": None}
    limit = max(1, min(int(limit), 500))
    cur = tuple(after.split("\x1f", 1)) if after and "\x1f" in after else None
    key = _FKEY if kind == "findings" else _RKEY
    orig = (finding_obj(x) for x in original_findings(session, tenant_id, str(r["version_id"]))) if kind == "findings" \
        else (record_obj(x) for x in original_records(session, tenant_id, str(r["version_id"]), cur))  # type: ignore[arg-type]
    new = _remote_objs(r, kind)
    if cur and kind == "records":
        new = (o for o in new if key(o) > cur)
    elif cur:
        orig, new = (o for o in orig if key(o) > cur), (o for o in new if key(o) > cur)
    items: list[dict] = []
    more = False
    for ch, o, n in merge_diff(iter(orig), iter(new), key):
        if ch != change:
            continue
        if len(items) == limit:
            more = True
            break
        items.append({"change": ch, "key": list(key(n or o)), "original": o, "replay": n})
    return {"items": items, "next": "\x1f".join(items[-1]["key"]) if more and items else None}


def open_part(session, tenant_id: str, replay_id: str, part: str) -> Iterator[bytes]:
    """The stored canonical file in chunks. The row is checked now; the returned iterator touches no session."""
    from api.config import settings
    from api.services import storage
    if part not in PARTS:
        raise ValueError("part is findings, records or worklist")
    r = _get(session, tenant_id, replay_id)
    if r["kind"] != "replay" or r["status"] != "done" or not r["result_prefix"]:
        raise LookupError(replay_id)
    key = r["result_prefix"] + PARTS[part]

    def chunks() -> Iterator[bytes]:
        resp = storage.get_minio_client().get_object(settings.minio_bucket_reports, key)
        try:
            yield from resp.stream(1 << 20)
        finally:
            resp.close()
            resp.release_conn()

    return chunks()


_PUBLIC = ("id", "version_id", "kind", "rules", "status", "ledger_seq", "modules", "rule_set", "engine_version",
           "manifest_sha256", "result_sha256", "findings_sha256", "records_sha256", "worklist_sha256", "counts",
           "matches_original", "diff", "guarantee", "error", "requested_by_label", "created_at", "finished_at")


def _public(r: dict) -> dict:
    return {k: (str(r[k]) if k in ("id", "version_id") else r[k]) for k in _PUBLIC}


def get_replay(session, tenant_id: str, replay_id: str) -> dict:
    return _public(_get(session, tenant_id, replay_id))


def list_replays(session, tenant_id: str, version_id: str | None, limit: int = 50) -> list[dict]:
    rows = session.execute(text("""
        SELECT * FROM replay_runs WHERE tenant_id = CAST(:t AS uuid)
           AND (CAST(:v AS uuid) IS NULL OR version_id = CAST(:v AS uuid)) ORDER BY created_at DESC LIMIT :n"""),
        {"t": str(tenant_id), "v": version_id, "n": max(1, min(int(limit), 500))}).mappings().all()
    return [_public(dict(r)) for r in rows]
