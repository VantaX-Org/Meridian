"""Signed evidence pack per load (docs/phase2/W4-programme-spec.md section 8).

A pack is a canonical JSON manifest (counts, value totals and hash totals per object and organisational unit, the
decisions applied, the rule versions, the source snapshot), its SHA-256, an Ed25519 signature over that hash and a row
in the audit chain that names the same hash and the ledger head. It never holds a load file. Numbers that are totals
or rates are written as decimal strings, so a stored and re-read manifest hashes the same.

Storage (the two JSON Lines attachments, the export's parquet copy) goes through ``_put``, ``_get`` and ``_list`` so a
test can replace it.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import uuid
import zipfile
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, cast
from urllib.parse import unquote

from sqlalchemy import text

FORMAT = "meridian-evidence/1"
TAG = b"meridian-evidence/1\n"
MIGRATION_DIR = Path(__file__).resolve().parents[2] / "sap" / "dictionaries" / "migration"
BUILT_LATE_AFTER = 3600  # seconds after the export; a pack built later says so
FIX_STATUSES = ("approved", "awaiting_load", "exported")


def canonical(obj: Any) -> bytes:
    from api.services.readiness_certificate import canonical as c

    return c(obj)


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ── storage ──────────────────────────────────────────────────────────────────────────────────────────────────────


def _bucket() -> str:
    from api.config import settings

    return settings.minio_bucket_uploads


def _put(key: str, data: bytes) -> None:
    from api.services import storage

    storage.upload_file(_bucket(), key, data, "application/x-ndjson", suppress=False)


def _get(key: str) -> bytes:
    from api.services import storage

    return storage.download_file(_bucket(), key)


def _list(prefix: str) -> list[tuple[str, int]]:
    from api.services import storage

    return storage.list_prefix(_bucket(), prefix)


def _key(tenant_id: str, pack_id: str, name: str) -> str:
    return f"evidence/{tenant_id}/{pack_id}/{name}"


# ── adapters over earlier waves ──────────────────────────────────────────────────────────────────────────────────


def source_snapshot(session: Any, tenant_id: str, version_id: str) -> str | None:
    """The W1 snapshot manifest digest of the source version, or None when it was never sealed."""
    from api.services import snapshot_store

    m = snapshot_store.manifest(session, str(tenant_id), str(version_id))
    return m["manifest_sha256"] if m else None


def rule_versions(session: Any, tenant_id: str, version_id: str) -> Iterator[dict]:
    """The W2 rule identity of the run's findings: ``check_id``, ``rule_revision``, ``rule_hash`` (None before the
    back-fill) and ``advisory``. The only function that names these columns."""
    rows = session.execute(text(
        "SELECT DISTINCT check_id, rule_revision, rule_hash, advisory FROM findings "
        "WHERE tenant_id = CAST(:t AS uuid) AND version_id = CAST(:v AS uuid) "
        "ORDER BY check_id, rule_revision NULLS FIRST, rule_hash NULLS FIRST"),
        {"t": str(tenant_id), "v": str(version_id)}).mappings().all()
    for r in rows:
        yield {"check_id": r["check_id"], "rule_revision": r["rule_revision"], "rule_hash": r["rule_hash"],
               "advisory": bool(r["advisory"])}


def _rule_line(r: dict) -> str:
    return f"{r['check_id']}:{'' if r['rule_revision'] is None else r['rule_revision']}:{r['rule_hash'] or ''}"


def _scope(run: Any) -> str:
    return str(run.source_system_id) if run.source_system_id else "upload"


def decisions_applied(session: Any, tenant_id: str, run: Any, load_keys: Any) -> Iterator[dict]:
    """The ledger rows whose value reached this load, by ledger sequence: approved remediation items of the run's
    modules and system (found by ``source_table = 'remediation_items'``), and the ``reject`` or ``waive`` decisions
    of its records. ``load_keys`` is the set of source records the load carried (None: no filter). A record is named
    by its keyed hash, never its key."""
    p = {"t": str(tenant_id), "mods": list(run.modules or []), "scope": _scope(run)}
    fixes = session.execute(text(
        "SELECT l.ledger_seq, l.row_hash, l.decision, l.module, l.check_id, l.field, l.record_key, "
        "encode(l.key_hash, 'hex') AS key_hash FROM remediation_items i "
        "JOIN remediation_batches b ON b.id = i.batch_id AND b.tenant_id = i.tenant_id "
        "JOIN decision_ledger l ON l.tenant_id = i.tenant_id AND l.source_table = 'remediation_items' "
        "AND (l.source_id = i.id OR (l.batch_id = i.batch_id AND l.check_id = i.check_id "  # re-approval: derived id
        "AND l.record_key = i.record_key)) "
        "JOIN decision_current c ON c.tenant_id = l.tenant_id AND c.ledger_id = l.id "  # the standing decision only
        "WHERE i.tenant_id = CAST(:t AS uuid) AND b.status = ANY(:st) AND i.field IS NOT NULL "
        "AND i.record_key IS NOT NULL AND i.proposed_value IS NOT NULL AND i.module = ANY(:mods) "
        "AND i.scope = :scope"), {**p, "st": list(FIX_STATUSES)}).mappings().all()
    waived = session.execute(text(
        "SELECT l.ledger_seq, l.row_hash, l.decision, l.module, l.check_id, l.field, l.record_key, "
        "encode(l.key_hash, 'hex') AS key_hash FROM decision_current c "
        "JOIN decision_ledger l ON l.tenant_id = c.tenant_id AND l.id = c.ledger_id "
        "WHERE c.tenant_id = CAST(:t AS uuid) AND c.decision IN ('reject', 'waive') AND c.module = ANY(:mods) "
        "AND c.scope = :scope"), p).mappings().all()
    seen: set[int] = set()
    out = []
    for kind, rows in (("approved_fix", fixes), ("exception", waived)):
        for r in rows:
            if r["ledger_seq"] in seen or (load_keys is not None and (r["record_key"] or "").strip() not in load_keys):
                continue
            seen.add(r["ledger_seq"])
            out.append({"seq": int(r["ledger_seq"]), "row_hash": r["row_hash"], "decision": r["decision"],
                        "kind": kind, "module": r["module"], "check_id": r["check_id"], "field": r["field"],
                        "key_hash": r["key_hash"]})
    yield from sorted(out, key=lambda d: d["seq"])


# ── building ─────────────────────────────────────────────────────────────────────────────────────────────────────


def _jsonl(rows: list[dict]) -> bytes:
    return b"".join(canonical(r) + b"\n" for r in rows)


def _label(session: Any, user_id: Any) -> str | None:
    if not user_id:
        return None
    return session.execute(text("SELECT coalesce(name, email) FROM users WHERE id = :u"), {"u": user_id}).scalar()


def _context(session: Any, tenant_id: str, export_id: str):
    e = session.execute(text(
        "SELECT * FROM migration_export_files WHERE id = CAST(:e AS uuid) AND tenant_id = CAST(:t AS uuid)"),
        {"e": str(export_id), "t": str(tenant_id)}).fetchone()
    if e is None:
        raise LookupError("export not found")
    run = session.execute(text("SELECT * FROM migration_runs WHERE id = :r"), {"r": e.run_id}).fetchone()
    if run is None:
        raise LookupError("run not found")
    return e, run


def _read_snapshot(tenant_id: str, export: Any):
    """``(load, held, parts)``: both sides of the export's stored copy and ``[{name, sha256, bytes}]``, after the
    tenant and digest checks ``snapshot.read`` makes."""
    import pandas as pd

    from api.services.migration import snapshot

    pre, want = export.snapshot_prefix, export.snapshot_sha256
    if not pre:
        raise LookupError("the stored copy of this load file is gone, so a pack cannot be built from it")
    if not pre.startswith(f"{snapshot.ROOT}/{tenant_id}/"):
        raise ValueError("snapshot belongs to another tenant")
    blobs = {n: _get(n) for n, _ in _list(pre)}
    if snapshot.digest(blobs) != want:
        raise ValueError("snapshot digest mismatch")
    sides: dict[str, dict] = {s: {} for s in snapshot.SIDES}
    parts = []
    for name in sorted(blobs):
        side, _, file = name[len(pre):].partition("/")
        sides[side][unquote(file[: -len(".parquet")])] = pd.read_parquet(io.BytesIO(blobs[name]))
        parts.append({"name": name[len(pre):], "sha256": _sha(blobs[name]), "bytes": len(blobs[name])})
    return sides["load"], sides["held"], parts


def _module_of(table: str) -> str:
    from api.services.migration.load_plan import EC_LOAD_ORDER, OWNED_TABLES

    for m, tables in OWNED_TABLES.items():
        if table in tables:
            return m
    return "employee_central" if table in EC_LOAD_ORDER else ""


def _fields(df: Any, table: str, dictionary: Any) -> list[str]:
    """Loaded fields in dictionary order, then any the dictionary does not know, in file order."""
    t = dictionary.table(table)
    cols = [c for c in df.columns if c != "SOURCE_RECORD"]
    known = [f for f in (t.fields if t else []) if f in cols]
    return known + [c for c in cols if c not in known]


def _objects(load: dict, dictionary: Any) -> list[dict]:
    import duckdb

    from api.services import evidence_totals as T

    con = duckdb.connect()
    out: list[dict] = []
    try:
        for i, table in enumerate(sorted(load)):
            df = load[table]
            view = f"t{i}"
            con.register(view, df)
            org, _ = T.org_unit_column(table)
            org = org if org in df.columns else None
            rows = T.row_hash_total(con, view, _fields(df, table, dictionary), org)
            keys = T.key_hash_total(con, view, table, dictionary, org)
            vals = T.value_totals(con, view, table, dictionary, org)
            for unit in sorted(rows):
                n, rh = rows[unit]
                out.append({"module": _module_of(table), "table": table, "org_unit": unit, "records": n,
                            "key_hash_total": keys.get(unit), "row_hash_total": rh,
                            "value_totals": vals.get(unit, [])})
    finally:
        con.close()
    return out


def _held_back(session: Any, run_id: Any, held: dict) -> list[dict]:
    causes: dict[str, dict[str, int]] = {}
    for tbl, gap, n in session.execute(text(
            "SELECT dest_table, gap_type, count(DISTINCT record_key) FROM migration_gap_findings "
            "WHERE run_id = :r AND severity IN ('critical', 'high') AND record_key IS NOT NULL "
            "GROUP BY dest_table, gap_type"), {"r": run_id}):
        causes.setdefault(tbl, {})[gap] = int(n)
    return [{"module": _module_of(t), "table": t, "records": int(len(df)), "by_cause": dict(sorted(causes.get(t, {}).items()))}
            for t, df in sorted(held.items())]


def _file_sha(name: str) -> str:
    return _sha((MIGRATION_DIR / name).read_bytes())


def _map_hashes(session: Any, tenant_id: str, run: Any) -> tuple[str, str]:
    mods = list(run.modules or [])
    ttype = run.target_release or session.execute(text("SELECT system_type FROM sap_systems WHERE id = :s"),
                                                  {"s": run.dest_system_id}).scalar()
    fm = session.execute(text(
        "SELECT module, source_field, dest_table, dest_field, value_map, is_confirmed FROM transfer_field_mappings "
        "WHERE tenant_id = CAST(:t AS uuid) AND module = ANY(:m) AND dest_system_type = :d "
        "ORDER BY module, source_field, dest_table, dest_field"), {"t": str(tenant_id), "m": mods, "d": ttype}).all()
    vm = session.execute(text(
        "SELECT module, target_field, source_value, target_value FROM transfer_value_mappings "
        "WHERE tenant_id = CAST(:t AS uuid) AND module = ANY(:m) ORDER BY module, target_field, source_value"),
        {"t": str(tenant_id), "m": mods}).all()
    return _sha(canonical([list(r) for r in fm])), _sha(canonical([list(r) for r in vm]))


def _shadow(session: Any, run_id: Any) -> dict | None:
    try:
        with session.begin_nested():
            r = session.execute(text(
                "SELECT predicted_fail, predicted_provisional, sha256 FROM load_shadow_runs WHERE run_id = :r"),
                {"r": run_id}).fetchone()
    except Exception:  # noqa: BLE001 - a deployment without the shadow load tables has no prediction
        return None
    return None if r is None else {"predicted_fail": int(r[0]), "predicted_provisional": int(r[1]),
                                   "predicted_sha256": r[2]}


def _approval(session: Any, tenant_id: str, run: Any) -> tuple[str | None, str | None]:
    r = session.execute(text(
        "SELECT b.approved_by_label, b.approved_at FROM remediation_batches b WHERE b.tenant_id = CAST(:t AS uuid) "
        "AND b.status = ANY(:st) AND b.approved_at IS NOT NULL AND EXISTS (SELECT 1 FROM remediation_items i "
        "WHERE i.batch_id = b.id AND i.module = ANY(:m) AND i.scope = :sc) ORDER BY b.approved_at DESC LIMIT 1"),
        {"t": str(tenant_id), "st": list(FIX_STATUSES), "m": list(run.modules or []), "sc": _scope(run)}).fetchone()
    return (r[0], r[1].isoformat()) if r else (None, None)


def build_handover(session: Any, tenant_id: str, export_id: str) -> tuple[dict, list[tuple[str, bytes]]]:
    """The manifest of the load file handed over and its attachments (``rules.jsonl``, ``decisions.jsonl``).
    Needs the export's stored copy: the totals are computed over it."""
    from api.config import settings
    from api.services import ledger
    from api.services.migration.export import target_dictionary

    tid = str(tenant_id)
    export, run = _context(session, tid, export_id)
    load, held, parts = _read_snapshot(tid, export)
    dictionary = target_dictionary(session, run)
    objects = _objects(load, dictionary)

    keys = {str(v).strip() for df in load.values() if "SOURCE_RECORD" in df.columns for v in df["SOURCE_RECORD"].dropna()}
    decisions = list(decisions_applied(session, tid, run, keys))
    head = ledger.head(session, tid)
    by_decision: dict[str, int] = {}
    for d in decisions:
        by_decision[d["decision"]] = by_decision.get(d["decision"], 0) + 1
    rules = list(rule_versions(session, tid, str(run.source_version_id))) if run.source_version_id else []
    lines = sorted(_rule_line(r) for r in rules)
    meta = session.execute(text("SELECT metadata FROM analysis_versions WHERE id = :v"),
                           {"v": run.source_version_id}).scalar() or {}
    wave = session.execute(text("SELECT name, stage FROM migration_waves WHERE id = :w"), {"w": run.wave_id}).fetchone() \
        if run.wave_id else None
    fmap, vmap = _map_hashes(session, tid, run)
    approved_by, approved_at = _approval(session, tid, run)
    exported_at = export.created_at
    manifest: dict[str, Any] = {
        "format": FORMAT, "edition": "handover", "pack_id": str(uuid.uuid4()), "supersedes": None,
        "tenant": {"id": tid, "name": session.execute(text("SELECT name FROM tenants WHERE id = CAST(:t AS uuid)"),
                                                      {"t": tid}).scalar()},
        "load": {"run_id": str(run.id), "export_id": str(export.id), "export_format": export.export_format,
                 "filename": export.filename, "wave_id": str(run.wave_id) if run.wave_id else None,
                 "wave": wave[0] if wave else None, "stage": run.stage or (wave[1] if wave else None),
                 "exported_at": exported_at.isoformat() if exported_at else None,
                 "exported_by": _label(session, export.exported_by), "approved_by": approved_by,
                 "approved_at": approved_at},
        "source": {"system_id": str(run.source_system_id) if run.source_system_id else None,
                   "version_id": str(run.source_version_id) if run.source_version_id else None,
                   "snapshot_manifest_sha256": source_snapshot(session, tid, str(run.source_version_id))
                   if run.source_version_id else None},
        "target": {"system_id": str(run.dest_system_id) if run.dest_system_id else None,
                   "release": run.target_release, "config_basis": "system" if run.dest_system_id else "standard"},
        "files": {"snapshot_sha256": export.snapshot_sha256, "objects": parts},
        "objects": objects,
        "held_back": _held_back(session, run.id, held),
        "decisions": {"ledger_through_seq": head["last_seq"], "ledger_through_hash": head["last_hash"],
                      "applied": len(decisions), "by_decision": dict(sorted(by_decision.items())),
                      "applied_sha256": _sha("\n".join(f"{d['seq']}:{d['row_hash']}" for d in decisions).encode()),
                      "first_seq": decisions[0]["seq"] if decisions else None,
                      "last_seq": decisions[-1]["seq"] if decisions else None},
        "rules": {"rule_set": meta.get("rule_set") if isinstance(meta, dict) else None,
                  "versions_sha256": _sha("\n".join(lines).encode()), "count": len(rules),
                  "unversioned": sum(1 for r in rules if not r["rule_hash"]),
                  "s4_load_rules_sha256": _file_sha("s4_load_rules.yaml"),
                  "load_predictors_sha256": _file_sha("load_predictors.yaml"),
                  "field_map_sha256": fmap, "value_map_sha256": vmap},
        "shadow": _shadow(session, run.id),
        "engine_version": os.environ.get("MERIDIAN_VERSION") or getattr(settings, "app_version", None) or "unversioned",
        "built_at": _now().isoformat(),
    }
    if exported_at and (_now() - exported_at).total_seconds() > BUILT_LATE_AFTER:
        manifest["built_late"] = True
    return manifest, [("rules.jsonl", _jsonl(rules)), ("decisions.jsonl", _jsonl(decisions))]


def _dec(s: Any) -> str:
    return "" if s is None else str(s)


def _value_diffs(expected: list[dict], found: list[dict]) -> list[dict]:
    """Totals that differ after the DDIC decimals; a withheld figure is not compared."""
    f = {(v["field"], v["unit"]): v for v in found}
    out = []
    for v in expected:
        if v.get("sum") is None:
            continue
        o = f.get((v["field"], v["unit"]))
        if o is None or o["sum"] != v["sum"]:
            out.append({"field": v["field"], "unit": v["unit"], "expected": v["sum"], "found": o["sum"] if o else None})
    return out


def build_landed(session: Any, tenant_id: str, export_id: str,
                 reconciliation_id: str) -> tuple[dict, list[tuple[str, bytes]]]:
    """The handover manifest's totals again, with the figures of the target extract beside them: the target rows
    whose key the load carried, counted with the same functions."""
    import duckdb
    import pyarrow as pa

    from api.services import evidence_totals as T
    from api.services.migration.export import target_dictionary
    from workers.dataset import load_dataset

    tid = str(tenant_id)
    manifest, atts = build_handover(session, tid, export_id)
    export, run = _context(session, tid, export_id)
    rec = session.execute(text(
        "SELECT * FROM migration_reconciliations WHERE id = CAST(:r AS uuid) AND tenant_id = CAST(:t AS uuid) "
        "AND run_id = :run AND status = 'done'"), {"r": str(reconciliation_id), "t": tid, "run": run.id}).fetchone()
    if rec is None:
        raise LookupError("reconciliation not found or not finished")
    load, _held, _ = _read_snapshot(tid, export)
    tdict = target_dictionary(session, run)
    meta = session.execute(text("SELECT metadata FROM analysis_versions WHERE id = :v"),
                           {"v": rec.target_version_id}).scalar() or {}
    tables = {t["table"]: t for t in (rec.tables or [])}
    target = load_dataset(meta["dataset_path"], tdict, tables=set(load))[0] if meta.get("dataset_path") else None
    con = duckdb.connect()
    objects: list[dict] = []
    try:
        for i, table in enumerate(sorted(load)):
            mine = [o for o in manifest["objects"] if o["table"] == table]
            frame = target.frames.get(table) if target is not None else None
            comparable = (tables.get(table) or {}).get("comparable") and hasattr(frame, "columns")
            kf = list(tdict.keys(table))
            found: dict[str, tuple[int, str]] = {}
            vals: dict[str, list[dict]] = {}
            if comparable and kf and all(k in load[table].columns for k in kf):
                tf = cast(Any, frame).rename(columns=lambda c, p=f"{table}.": c[len(p):] if c.startswith(p) else c)
                view = f"g{i}"
                con.register(view, tf)
                org, _ = T.org_unit_column(table)
                org = org if org in tf.columns else None
                found = T.key_totals(con, view, table, tdict, org, pa.Table.from_pandas(load[table][kf]))
                vals = T.value_totals(con, view, table, tdict, org)
            else:
                comparable = False
            for o in mine:
                n, kh = found.get(o["org_unit"], (0, None))
                diffs = _value_diffs(o["value_totals"], vals.get(o["org_unit"], []))
                agree = bool(comparable) and n == o["records"] and kh == o["key_hash_total"] and not diffs
                objects.append({
                    "table": table, "org_unit": o["org_unit"], "expected": o["records"],
                    "found": n if comparable else None, "missing": o["records"] - n if comparable else None,
                    "key_hash_total_found": kh if comparable else None,
                    "value_totals_found": vals.get(o["org_unit"], []) if comparable else [],
                    "value_differences": diffs if comparable else [], "comparable": bool(comparable),
                    "totals_agree": agree})
    finally:
        con.close()
    manifest["edition"] = "landed"
    prev = session.execute(text(
        "SELECT id FROM evidence_packs WHERE tenant_id = CAST(:t AS uuid) AND export_id = CAST(:e AS uuid) "
        "AND edition = 'handover'"), {"t": tid, "e": str(export_id)}).scalar()
    manifest["supersedes"] = str(prev) if prev else None
    manifest["landed"] = {
        "reconciliation_id": str(rec.id), "target_version_id": str(rec.target_version_id) if rec.target_version_id else None,
        "target_snapshot_manifest_sha256": source_snapshot(session, tid, str(rec.target_version_id))
        if rec.target_version_id else None,
        "objects": objects,
        "tables": [{"table": t, "comparable": bool(v.get("comparable")), "reason": v.get("reason"),
                    "unexpected": v.get("unexpected"), "expected_differences": v.get("expected_differences"),
                    "real_differences": v.get("real_differences")} for t, v in sorted(tables.items())],
        "totals_agree": bool(objects) and all(o["totals_agree"] for o in objects),
        "accepted_by": _label(session, rec.accepted_by),
        "accepted_at": rec.accepted_at.isoformat() if rec.accepted_at else None,
        "shadow_match": _shadow_match(session, run.id, rec.id)}
    return manifest, atts


def _shadow_match(session: Any, run_id: Any, rec_id: Any) -> dict | None:
    try:
        with session.begin_nested():
            r = session.execute(text(
                "SELECT match_rate, precision, recall, tp, fp, fn, tn FROM load_shadow_matches WHERE run_id = :r "
                "ORDER BY (reconciliation_id = :c) DESC NULLS LAST, created_at DESC LIMIT 1"),
                {"r": run_id, "c": rec_id}).fetchone()
    except Exception:  # noqa: BLE001
        return None
    if r is None:
        return None
    return {"match_rate": _dec(r[0]), "precision": _dec(r[1]), "recall": _dec(r[2]),
            "tp": int(r[3]), "fp": int(r[4]), "fn": int(r[5]), "tn": int(r[6])}


# ── sealing ──────────────────────────────────────────────────────────────────────────────────────────────────────


def seal(session: Any, tenant_id: str, manifest: dict, attachments: list[tuple[str, bytes]], actor: Any) -> dict:
    """Hash, sign, anchor and store a pack (section 8.6). One transaction: the caller commits, and any failure
    leaves nothing but, at worst, stored attachment copies no row names."""
    from api.services import ledger, signing
    from api.services.purge import write_audit_row

    tid = str(tenant_id)
    manifest = {**manifest, "attachments": [{"name": n, "sha256": _sha(b), "bytes": len(b)}
                                           for n, b in sorted(attachments)]}
    pid = manifest["pack_id"]
    digest_hex = _sha(canonical(manifest))
    signature, key_id, fp = signing.sign(session, tid, TAG, bytes.fromhex(digest_hex))
    ledger.anchor(session, tid, actor)  # None when nothing is new; the audit row below names the head anyway
    d = manifest["decisions"]
    write_audit_row(session, tid, actor, "evidence.sealed", "evidence_pack", pid, {
        "edition": manifest["edition"], "manifest_sha256": digest_hex, "signature": signature.hex(),
        "key_fingerprint": fp, "ledger_through_seq": d["ledger_through_seq"],
        "ledger_through_hash": d["ledger_through_hash"], "export_id": manifest["load"]["export_id"]})
    seq = session.execute(text(
        "SELECT chain_seq FROM audit_log WHERE tenant_id = CAST(:t AS uuid) AND action = 'evidence.sealed' "
        "AND entity_id = :p ORDER BY chain_seq DESC LIMIT 1"), {"t": tid, "p": pid}).scalar()
    stored = []
    try:
        for name, data in sorted(attachments):
            key = _key(tid, pid, name)
            _put(key, data)
            stored.append({"name": name, "object_key": key, "sha256": _sha(data), "bytes": len(data)})
        landed = manifest.get("landed")
        session.execute(text(
            "INSERT INTO evidence_packs (id, tenant_id, edition, run_id, export_id, wave_id, stage, reconciliation_id, "
            "supersedes, manifest, manifest_sha256, signature, key_id, key_fingerprint, ledger_through_seq, "
            "ledger_through_hash, audit_seq, attachments, totals_agree, built_by_label) "
            "VALUES (CAST(:id AS uuid), CAST(:t AS uuid), :ed, CAST(:run AS uuid), CAST(:ex AS uuid), "
            "CAST(:w AS uuid), :st, CAST(:rc AS uuid), CAST(:sup AS uuid), CAST(:m AS jsonb), :h, :sig, "
            "CAST(:k AS uuid), :fp, :ls, :lh, :aseq, CAST(:att AS jsonb), :ta, :by)"),
            {"id": pid, "t": tid, "ed": manifest["edition"], "run": manifest["load"]["run_id"],
             "ex": manifest["load"]["export_id"], "w": manifest["load"]["wave_id"], "st": manifest["load"]["stage"],
             "rc": landed["reconciliation_id"] if landed else None, "sup": manifest.get("supersedes"),
             "m": canonical(manifest).decode(), "h": digest_hex, "sig": signature, "k": key_id, "fp": fp,
             "ls": d["ledger_through_seq"], "lh": d["ledger_through_hash"], "aseq": seq, "att": json.dumps(stored),
             "ta": landed["totals_agree"] if landed else None, "by": getattr(actor, "email", None) or "system"})
    except BaseException:  # nothing names the stored copies now: take them back, then let the failure through
        from api.services import storage

        try:
            storage.delete_prefix(_bucket(), _key(tid, pid, ""))
        except Exception:  # noqa: BLE001 - best effort; the original failure is the one to report
            pass
        raise
    return get_pack(session, tid, pid)


# ── verifying ────────────────────────────────────────────────────────────────────────────────────────────────────


def _check(name: str, ok: bool, detail: str = "") -> dict:
    return {"name": name, "ok": bool(ok), "detail": detail}


def _files_check(session: Any, tenant_id: str, manifest: dict) -> dict:
    """The export's stored copy: present and the digest the manifest names, or pruned (not a failure)."""
    row = session.execute(text(
        "SELECT snapshot_prefix, snapshot_sha256 FROM migration_export_files WHERE id = CAST(:e AS uuid) "
        "AND tenant_id = CAST(:t AS uuid)"), {"e": manifest["load"]["export_id"], "t": str(tenant_id)}).fetchone()
    if row is None or not row[0]:
        return _check("files", True, "pruned")
    if row[1] != manifest["files"]["snapshot_sha256"]:
        return _check("files", False, "the stored copy is not the one this pack names")
    try:
        gone = not _list(row[0])
    except Exception as e:  # noqa: BLE001
        return _check("files", False, f"storage could not be read: {type(e).__name__}")
    return _check("files", not gone, "missing" if gone else "present")


def verify_pack(session: Any, tenant_id: str, pack_id: str, *, record: bool = True,
                ledger_cache: dict | None = None) -> dict:
    """Recompute the manifest hash, check the signature, the audit row, the ledger head and the attachments, and say
    whether the load file copy is still kept. ``record`` appends the outcome to ``evidence_verifications``."""
    from api.services import ledger, signing

    tid = str(tenant_id)
    p = session.execute(text(
        "SELECT id, manifest, manifest_sha256, signature, key_id, key_fingerprint, ledger_through_seq, "
        "ledger_through_hash, audit_seq, attachments FROM evidence_packs WHERE id = CAST(:i AS uuid) "
        "AND tenant_id = CAST(:t AS uuid)"), {"i": str(pack_id), "t": tid}).mappings().fetchone()
    if p is None:
        raise LookupError("pack not found")
    manifest = p["manifest"]
    actual = _sha(canonical(manifest))
    checks = [_check("manifest_hash", actual == p["manifest_sha256"],
                     "" if actual == p["manifest_sha256"] else "the stored manifest does not hash to the signed value")]
    pub = signing.public_key_of(session, tid, str(p["key_id"]))
    sig_ok = pub is not None and fp_ok(pub, p["key_fingerprint"]) and \
        signing.verify(pub, TAG, bytes.fromhex(p["manifest_sha256"]), bytes(p["signature"]))
    checks.append(_check("signature", sig_ok, "" if sig_ok else "the signature does not verify with the named key"))
    a = session.execute(text(
        "SELECT chain_seq, after_json FROM audit_log WHERE tenant_id = CAST(:t AS uuid) AND action = 'evidence.sealed' "
        "AND entity_id = :p ORDER BY chain_seq DESC LIMIT 1"), {"t": tid, "p": str(pack_id)}).fetchone()
    aj = (a[1] if a else None) or {}
    anchor_ok = bool(a) and a[0] == p["audit_seq"] and aj.get("manifest_sha256") == p["manifest_sha256"] \
        and aj.get("signature") == bytes(p["signature"]).hex()
    checks.append(_check("audit_anchor", anchor_ok, "" if anchor_ok else "the audit chain does not name this pack hash"))
    seq = p["ledger_through_seq"]
    if seq:
        row = session.execute(text("SELECT row_hash FROM decision_ledger WHERE tenant_id = CAST(:t AS uuid) "
                                   "AND ledger_seq = :s"), {"t": tid, "s": seq}).scalar()
        cache = ledger_cache if ledger_cache is not None else {}
        if tid not in cache:
            cache[tid] = ledger.verify(session, tid)
        chain = cache[tid]
        head_ok = row == p["ledger_through_hash"] and chain.get("ok", False)
        checks.append(_check("ledger_head", head_ok, "" if head_ok else (
            "the ledger row the pack names has changed" if row != p["ledger_through_hash"]
            else "the ledger chain no longer verifies: " + "; ".join(chain.get("errors", [])[:2]))))
    else:
        checks.append(_check("ledger_head", True, "no decisions had been recorded"))
    bad = []
    for att in p["attachments"] or []:
        try:
            ok = _sha(_get(att["object_key"])) == att["sha256"]
        except Exception:  # noqa: BLE001
            ok = False
        if not ok:
            bad.append(att["name"])
    named = {x["name"]: x["sha256"] for x in manifest.get("attachments", [])}
    if {a["name"]: a["sha256"] for a in p["attachments"] or []} != named:
        bad.append("(attachment list)")
    checks.append(_check("attachments", not bad, "" if not bad else "changed or missing: " + ", ".join(bad)))
    checks.append(_files_check(session, tid, manifest))
    out = {"ok": all(c["ok"] for c in checks), "checks": checks}
    if record:
        session.execute(text(
            "INSERT INTO evidence_verifications (tenant_id, pack_id, ok, detail) "
            "VALUES (CAST(:t AS uuid), CAST(:p AS uuid), :ok, CAST(:d AS jsonb))"),
            {"t": tid, "p": str(pack_id), "ok": out["ok"], "d": json.dumps({"checks": checks})})
    return out


def fp_ok(public_key: bytes, fingerprint: str) -> bool:
    return hashlib.sha256(public_key).hexdigest() == fingerprint


def bundle(session: Any, tenant_id: str, pack_id: str) -> bytes:
    """The zip an auditor verifies off the box: ``manifest.json`` (the exact bytes that were hashed),
    ``signature.json``, ``public_key.pem`` and the attachments."""
    from api.services import signing

    tid = str(tenant_id)
    p = session.execute(text(
        "SELECT id, edition, manifest, manifest_sha256, signature, key_id, key_fingerprint, attachments "
        "FROM evidence_packs WHERE id = CAST(:i AS uuid) AND tenant_id = CAST(:t AS uuid)"),
        {"i": str(pack_id), "t": tid}).mappings().fetchone()
    if p is None:
        raise LookupError("pack not found")
    pub = signing.public_key_of(session, tid, str(p["key_id"]))
    sig = {"format": FORMAT, "pack_id": str(p["id"]), "edition": p["edition"], "algorithm": "ed25519",
           "manifest_sha256": p["manifest_sha256"], "signature": bytes(p["signature"]).hex(),
           "key_id": str(p["key_id"]), "key_fingerprint": p["key_fingerprint"]}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", canonical(p["manifest"]))
        z.writestr("signature.json", json.dumps(sig, indent=2, sort_keys=True))
        z.writestr("public_key.pem", signing.pem(pub or b""))
        for att in p["attachments"] or []:
            z.writestr(att["name"], _get(att["object_key"]))
    return buf.getvalue()


# ── reading ──────────────────────────────────────────────────────────────────────────────────────────────────────

_SUMMARY = (
    "SELECT p.id, p.edition, p.run_id, p.export_id, p.wave_id, w.name AS wave, p.stage, "
    "p.manifest->'load'->>'filename' AS filename, "
    "(SELECT coalesce(sum((o->>'records')::bigint), 0) FROM jsonb_array_elements(p.manifest->'objects') o) AS records, "
    "jsonb_array_length(p.manifest->'objects') AS objects, p.manifest_sha256, p.key_fingerprint, p.signature, "
    "p.ledger_through_seq, p.totals_agree, p.supersedes, p.created_at, "
    "(SELECT v.checked_at FROM evidence_verifications v WHERE v.pack_id = p.id AND v.tenant_id = p.tenant_id "
    " ORDER BY v.checked_at DESC LIMIT 1) AS verified_at, "
    "(SELECT v.ok FROM evidence_verifications v WHERE v.pack_id = p.id AND v.tenant_id = p.tenant_id "
    " ORDER BY v.checked_at DESC LIMIT 1) AS verified_ok, p.manifest, p.attachments "
    "FROM evidence_packs p LEFT JOIN migration_waves w ON w.id = p.wave_id WHERE p.tenant_id = CAST(:t AS uuid)")


def _summary(r: Any) -> dict:
    return {"id": str(r["id"]), "edition": r["edition"], "run_id": str(r["run_id"]), "export_id": str(r["export_id"]),
            "wave_id": str(r["wave_id"]) if r["wave_id"] else None, "wave": r["wave"], "stage": r["stage"],
            "filename": r["filename"], "records": int(r["records"]), "objects": int(r["objects"] or 0),
            "manifest_sha256": r["manifest_sha256"], "key_fingerprint": r["key_fingerprint"],
            "signature": bytes(r["signature"]).hex(), "ledger_through_seq": r["ledger_through_seq"],
            "totals_agree": r["totals_agree"], "supersedes": str(r["supersedes"]) if r["supersedes"] else None,
            "last_verified": {"at": r["verified_at"].isoformat(), "ok": r["verified_ok"]} if r["verified_at"] else None,
            "created_at": r["created_at"].isoformat()}


def get_pack(session: Any, tenant_id: str, pack_id: str) -> dict:
    """PackSummary plus ``manifest`` and ``attachments`` ``[{name, sha256, bytes}]``; LookupError when absent."""
    r = session.execute(text(_SUMMARY + " AND p.id = CAST(:i AS uuid)"),
                        {"t": str(tenant_id), "i": str(pack_id)}).mappings().fetchone()
    if r is None:
        raise LookupError("pack not found")
    return {**_summary(r), "manifest": r["manifest"],
            "attachments": [{k: a[k] for k in ("name", "sha256", "bytes")} for a in r["attachments"] or []]}


def list_packs(session: Any, tenant_id: str, *, wave_id: str | None = None, run_id: str | None = None,
               limit: int = 50, after: str | None = None) -> list[dict]:
    """Newest first; ``after`` is the id of the last pack of the previous page."""
    sql, p = _SUMMARY, {"t": str(tenant_id), "n": max(1, min(int(limit), 200))}
    if wave_id:
        sql, p["w"] = sql + " AND p.wave_id = CAST(:w AS uuid)", str(wave_id)
    if run_id:
        sql, p["r"] = sql + " AND p.run_id = CAST(:r AS uuid)", str(run_id)
    if after:
        sql += (" AND (p.created_at, p.id) < (SELECT a.created_at, a.id FROM evidence_packs a "
                "WHERE a.id = CAST(:a AS uuid) AND a.tenant_id = p.tenant_id)")
        p["a"] = str(after)
    rows = session.execute(text(sql + " ORDER BY p.created_at DESC, p.id DESC LIMIT :n"), p).mappings().all()
    return [_summary(r) for r in rows]
