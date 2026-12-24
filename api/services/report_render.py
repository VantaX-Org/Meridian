"""Deterministic report rendering, and the rebuild check for a stored report (docs/phase2/W6 section 2).

A render is deterministic when it reads one clock (``render_clock``), writes no file metadata that moves
(``normalise_xlsx``), renders in a stable order, records a digest of its inputs (``inputs_digest``) and names the
renderer (``renderer``). ``rebuild`` renders a stored report again under its recorded clock and compares digests.
No LLM, no network.
"""

from __future__ import annotations

import dataclasses
import hashlib
import io
import json
import logging
import os
import re
import threading
import time
import zipfile
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterator, Optional

from sqlalchemy import text

logger = logging.getLogger("meridian.report_render")

REBUILDABLE = ("board", "workbook", "executive", "analysis", "extraction", "cleaning", "trend", "owners", "object",
               "cleaning_workbook", "compare", "record")
_ZIP_LEVEL = 6
_MODIFIED = re.compile(rb"(<dcterms:modified[^>]*>)[^<]*(</dcterms:modified>)")

_pinned: ContextVar[Optional[datetime]] = ContextVar("report_render_pinned", default=None)
_current: ContextVar[Optional["Recording"]] = ContextVar("report_render_recording", default=None)


# ── the clock ────────────────────────────────────────────────────────────────

def whole(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).replace(microsecond=0)


_EPOCH_LOCK = threading.Lock()


@contextmanager
def fixed_epoch(at: datetime) -> Iterator[None]:
    """SOURCE_DATE_EPOCH set to ``at`` while a PDF is written. fontTools stamps the time of day into every font it
    subsets (the head table's modified field) unless this is set, so two renders a second apart differed on Linux.
    # ponytail: the variable is process wide, so PDF writes are serialised by one lock; they hold the GIL anyway.
    Move to a per-call option if WeasyPrint grows one."""
    with _EPOCH_LOCK:
        old = os.environ.get("SOURCE_DATE_EPOCH")
        os.environ["SOURCE_DATE_EPOCH"] = str(int(at.timestamp()))
        try:
            yield
        finally:
            if old is None:
                os.environ.pop("SOURCE_DATE_EPOCH", None)
            else:
                os.environ["SOURCE_DATE_EPOCH"] = old


def render_clock() -> datetime:
    """The render time: UTC, whole seconds. The pinned time (a rebuild), else the clock of the recording in
    progress (so every builder of one request agrees), else now."""
    pinned, rec = _pinned.get(), _current.get()
    return pinned or (rec.at if rec else whole(datetime.now(timezone.utc)))


@contextmanager
def pinned(at: datetime) -> Iterator[None]:
    token = _pinned.set(whole(at))
    try:
        yield
    finally:
        _pinned.reset(token)


# ── the per-render record ────────────────────────────────────────────────────

class Recording:
    """What one request or schedule slot rendered. A mutable object held in a context variable: copying the
    context into a worker thread or a greenlet shares the object, so the builder's writes reach the caller."""

    def __init__(self) -> None:
        self.at = _pinned.get() or whole(datetime.now(timezone.utc))
        self.inputs: list[dict] = []
        self.args: Optional[dict] = None
        self.bundle = False

    def fields(self) -> Optional[dict]:
        """``render_at``, ``render_inputs`` and ``renderer`` for store_report_file; None when nothing rendered or
        the record could not be made (a report is never lost for this)."""
        if not self.inputs:
            return None
        try:
            one = self.inputs[0]
            merged: dict[str, Any] = {"template": one["template"], "keys": dict(one["keys"])}
            for i, extra in enumerate(self.inputs[1:], start=1):
                merged["keys"].update({f"{i}.{k}": v for k, v in extra["keys"].items()})
            merged["sha256"] = one["sha256"] if len(self.inputs) == 1 else _sha(json.dumps(
                [x["sha256"] for x in self.inputs]).encode())
            merged["args"], merged["bundle"] = self.args, self.bundle
            return {"render_at": self.at, "render_inputs": merged, "renderer": renderer()}
        except Exception as e:
            logger.warning("render record not made: %s", e)
            return None


def begin() -> Recording:
    """Start a record in the current context (a route does this before its handler runs)."""
    rec = Recording()
    _current.set(rec)
    return rec


@contextmanager
def recording() -> Iterator[Recording]:
    rec = Recording()
    token = _current.set(rec)
    try:
        yield rec
    finally:
        _current.reset(token)


def record_inputs(name: str, context: dict) -> None:
    """Called by a builder just before it renders. Never raises."""
    rec = _current.get()
    if rec is None:
        return
    try:
        rec.inputs.append(inputs_digest(name, context))
    except Exception as e:
        logger.warning("render inputs of %s not recorded: %s", name, e)


def note_args(builder: str, **args: Any) -> None:
    """The arguments that rebuild this report. A second, different call means a bundle of reports (a zip of runs)."""
    rec = _current.get()
    if rec is None:
        return
    a = {"builder": builder, **{k: (str(v) if v is not None else None) for k, v in args.items()}}
    if rec.args is not None and rec.args != a:
        rec.bundle = True
    rec.args = rec.args or a


# ── digests ──────────────────────────────────────────────────────────────────

def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _default(o: Any) -> Any:
    if isinstance(o, (set, frozenset)):
        return sorted(o, key=lambda x: json.dumps(x, sort_keys=True, default=str))
    if dataclasses.is_dataclass(o) and not isinstance(o, type):
        return {f.name: getattr(o, f.name) for f in dataclasses.fields(o)}
    if isinstance(o, (datetime, Decimal)):
        return str(o)
    s = str(o)
    # an object repr carries a memory address, which differs from one process to the next
    return type(o).__qualname__ if re.search(r"0x[0-9a-fA-F]{6,}", s) else s


def canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=_default).encode()


def inputs_digest(name: str, context: dict) -> dict:
    """One digest per top-level key of the render context, and one over all of them. The render clock is part of
    it."""
    keys = {str(k): _sha(canonical(v)) for k, v in context.items()}
    keys["_render_at"] = _sha(canonical(render_clock().isoformat()))
    return {"template": name, "keys": keys, "sha256": _sha(canonical({"template": name, "keys": keys}))}


@lru_cache(maxsize=1)
def renderer() -> str:
    """The application version, the WeasyPrint and openpyxl versions and a digest of the report templates. A file
    rendered by a different renderer is not expected to match."""
    import openpyxl
    import weasyprint

    from api.services.pdf_reports import TEMPLATE_DIR, _app_version

    h = hashlib.sha256()
    for p in sorted(Path(TEMPLATE_DIR).rglob("*")):
        if p.is_file():
            h.update(p.relative_to(TEMPLATE_DIR).as_posix().encode() + b"\0" + p.read_bytes())
    return f"meridian {_app_version()}; weasyprint {weasyprint.__version__}; openpyxl {openpyxl.__version__}; " \
           f"templates {h.hexdigest()[:16]}"


# ── workbook files ───────────────────────────────────────────────────────────

def normalise_xlsx(data: bytes, at: Optional[datetime] = None) -> bytes:
    """Rewrite an archive so nothing in it depends on when it was written: every member carries the render clock,
    in the order written, with one compression level and one creator system."""
    at = whole(at or render_clock())
    stamp = (max(at.year, 1980), at.month, at.day, at.hour, at.minute, at.second - at.second % 2)
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as src, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED,
                                                                  compresslevel=_ZIP_LEVEL) as dst:
        for info in src.infolist():
            zi = zipfile.ZipInfo(info.filename, date_time=stamp)
            zi.compress_type, zi.create_system, zi.external_attr = zipfile.ZIP_DEFLATED, 3, 0o600 << 16
            body = src.read(info)
            if info.filename == "docProps/core.xml":  # openpyxl stamps "modified" with the wall clock as it saves
                body = _MODIFIED.sub(rb"\g<1>" + at.strftime("%Y-%m-%dT%H:%M:%SZ").encode() + rb"\g<2>", body)
            dst.writestr(zi, body, compresslevel=_ZIP_LEVEL)
    return out.getvalue()


# ── the rebuild ──────────────────────────────────────────────────────────────

class RebuildRefused(Exception):
    """409: ``code`` is ``not_rebuildable`` or ``replay_not_usable``."""

    def __init__(self, code: str, reason: str):
        super().__init__(f"{code}: {reason}")
        self.code, self.reason = code, reason


def _file(session: Any, tenant_id: str, file_id: str) -> dict:
    r = session.execute(text(
        "SELECT id::text AS id, kind, source, version_id::text AS version_id, sha256, params, render_at, "
        "render_inputs, renderer, storage_key IS NOT NULL OR content IS NOT NULL AS stored FROM report_files "
        "WHERE id = CAST(:f AS uuid) AND tenant_id = CAST(:t AS uuid)"), {"f": file_id, "t": tenant_id}).mappings().first()
    if r is None:
        raise LookupError(file_id)
    return dict(r)


def _refusal(f: dict) -> Optional[str]:
    if not f["version_id"]:
        return "no_run"
    if f["render_at"] is None or not f["render_inputs"]:
        return "stored_before_wave_6"
    if f["kind"] not in REBUILDABLE:
        return "kind"
    if f["source"] not in ("download", "schedule", "run_now"):
        return "source"
    ri = f["render_inputs"]
    if ri.get("bundle") or not ri.get("args"):
        return "bundle"
    return None


def rebuildable(f: dict) -> bool:
    return _refusal(f) is None


def _pick_replay(session: Any, tenant_id: str, version_id: str, replay_id: Optional[str]) -> Optional[dict]:
    p = {"t": tenant_id, "v": version_id}
    if replay_id:
        r = session.execute(text("SELECT * FROM replay_runs WHERE id = CAST(:i AS uuid) AND tenant_id = CAST(:t AS uuid)"),
                            {**p, "i": str(replay_id)}).mappings().first()
        if r is None or str(r["version_id"]) != version_id:
            raise RebuildRefused("replay_not_usable", "not_a_replay_of_this_run")
        if r["kind"] != "replay" or r["status"] != "done" or r["rules"] != "as_run":
            raise RebuildRefused("replay_not_usable", "not_a_finished_replay_with_the_rules_as_run")
        return dict(r)
    r = session.execute(text(
        "SELECT * FROM replay_runs WHERE tenant_id = CAST(:t AS uuid) AND version_id = CAST(:v AS uuid) "
        "AND kind = 'replay' AND status = 'done' AND rules = 'as_run' ORDER BY created_at DESC LIMIT 1"), p).mappings().first()
    return dict(r) if r else None


def _stored_findings_sha(session: Any, tenant_id: str, version_id: str) -> str:
    from api.services import replay

    return replay._Sink().write(replay.canonical_findings(replay.original_findings(session, tenant_id, version_id))).close()


def _render_again(session: Any, tenant_id: str, f: dict) -> Optional[bytes]:
    a = ((f["render_inputs"] or {}).get("args")) or {}
    vid = a.get("vid") or f["version_id"]
    if a["builder"] == "pdf":
        from api.services.pdf_reports import build

        return build(session, tenant_id, a["kind"], vid, a.get("vid1"), module=a.get("module"), matnr=a.get("matnr"),
                     runs=int(a.get("runs") or 12))
    if a["builder"] == "workbook":
        from api.services.workbook_report import build as build_workbook

        out = build_workbook(session, tenant_id, vid, a.get("compare"), a.get("module"))
        return out[0] if out else None
    if a["builder"] == "cleaning_workbook":
        from api.services.cleaning_workbook import build as build_cleaning

        out = build_cleaning(session, tenant_id, vid, a["module"])
        return out[0] if out else None
    raise ValueError(f"unknown builder {a['builder']}")


def rebuild(session: Any, tenant_id: str, file_id: str, *, replay_id: Optional[str] = None,
            actor: Any = None) -> dict:
    """Render the stored report again under its recorded clock and compare. Raises LookupError for an unknown file
    and RebuildRefused for a file or replay that cannot be used. Writes one report_rebuilds row and one audit row;
    the stored file is never changed."""
    from api.services.purge import write_audit_row

    tenant_id = str(tenant_id)
    f = _file(session, tenant_id, str(file_id))
    why = _refusal(f)
    if why:
        raise RebuildRefused("not_rebuildable", why)
    rep = _pick_replay(session, tenant_id, f["version_id"], replay_id)
    started = time.monotonic()
    reasons: list[str] = []
    status, sha, changed, error = "failed", None, [], None
    try:
        with pinned(f["render_at"]), recording() as rec:
            data = _render_again(session, tenant_id, f)
        if data is None:
            raise ValueError("the report could not be built again")
        sha = _sha(data)
        old, new = f["render_inputs"], (rec.fields() or {}).get("render_inputs") or {"keys": {}, "sha256": None}
        changed = sorted(k for k in set(old["keys"]) | set(new["keys"]) if old["keys"].get(k) != new["keys"].get(k))
        if old.get("sha256") != new.get("sha256") or changed:
            status = "inputs_changed"
        elif sha == f["sha256"]:
            status = "match"
        else:
            status = "mismatch"
            if f["renderer"] == renderer():
                logger.error("report %s rebuilt with the same inputs and renderer but different bytes", file_id)
    except Exception as e:
        logger.exception("report rebuild failed")
        error = f"{type(e).__name__}: {e}"[:500]
    findings_match: Optional[bool] = None
    if rep is not None:
        findings_match = _stored_findings_sha(session, tenant_id, f["version_id"]) == rep["findings_sha256"]
    if status == "inputs_changed":
        reasons.append("inputs_changed")
    if status == "mismatch":
        reasons.append("file_differs")
    if status == "failed":
        reasons.append("file_differs")
    if f["renderer"] != renderer():
        reasons.append("renderer_changed")
    if rep is None:
        reasons.append("no_replay")
    else:
        if not rep["matches_original"]:
            reasons.append("replay_differs")
        if not (rep["guarantee"] or {}).get("byte_exact"):
            reasons.append("replay_not_exact")
        if not findings_match:
            reasons.append("findings_differ")
    guarantee = {"byte_exact": status == "match" and not reasons, "reasons": reasons}
    row = session.execute(text("""
        INSERT INTO report_rebuilds (tenant_id, file_id, replay_id, status, original_sha256, sha256, inputs_changed,
                                     findings_match, guarantee, error, duration_s, requested_by, requested_by_label)
        VALUES (CAST(:t AS uuid), CAST(:f AS uuid), CAST(:r AS uuid), :s, :o, :n, :c, :fm, CAST(:g AS jsonb), :e, :d,
                (SELECT u.id FROM users u WHERE u.id::text = :u AND u.tenant_id = CAST(:t AS uuid)), :lbl)
        RETURNING id::text AS id, file_id::text AS file_id, replay_id::text AS replay_id, status, original_sha256,
                  sha256, inputs_changed, findings_match, guarantee, error, duration_s, requested_by_label, created_at
    """), {"t": tenant_id, "f": f["id"], "r": rep["id"] if rep else None, "s": status, "o": f["sha256"], "n": sha,
           "c": changed, "fm": findings_match, "g": json.dumps(guarantee), "e": error,
           "d": round(time.monotonic() - started, 3), "u": getattr(actor, "user_id", None),
           "lbl": getattr(actor, "email", None)}).mappings().one()
    write_audit_row(session, tenant_id, actor, "report.rebuilt", "report_file", f["id"],
                    {"status": status, "replay_id": str(rep["id"]) if rep else None, "sha256": sha})
    return dict(row)
