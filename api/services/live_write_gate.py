"""The live-write gate: the one place every write to a customer's SAP system passes through.

Meridian writes to SAP ECC and S/4HANA (BAPIs, SQL into the Migration Cockpit's remote SAP HANA staging schema and
the legacy staging load function), S/4HANA Cloud and SAP BTP (OData, and the same staging schema SQL),
SuccessFactors (OData upsert, insert, function imports and actions), Ariba, Concur and Fieldglass. Each write path
enters this module twice:

* in the request, ``admit`` (the server flag and the sandbox) and the path's own approval check, so a refusal is
  answered at once and in the path's words;
* at send time, ``opened``: a context manager that yields the connected target only after every check has passed
  again on data read now, in one place and in this order:

  1. MERIDIAN_LIVE_WRITEBACK_ENABLED (``require_enabled``), read at send time, so a worker obeys a switch turned off
     after its task was queued;
  2. the sandbox hold (api/services/sandbox.py), recorded as a skipped delivery;
  3. the target, read from sap_systems now: refused when its kind's policy refuses production and its environment
     reads as production (``is_production``: PRD, PROD, Production, live, any case), and, for a migration load, when
     it is the source system or not flagged as a migration target (``check_safety``); and refused when it has no
     write credential (system_write_credentials, api/services/write_credential.py: a separate SAP user for writes,
     never the extraction user; for SQL into the staging schema, its staging user), code ``credential``;
  4. four eyes (``approval_refusal``): an approved decision by a user other than the one starting the write, on this
     content (the sha256 the approver saw) and this target as it was when approved (``fingerprint``: the system id,
     type, environment, every endpoint field and the write user's name). A target edited after the approval voids it;
  5. a per-subject lock (``run_lock``, a Postgres advisory lock on a connection of its own), so two loads of the same
     run, plan, request or batch never send at the same time;
  6. the connection, logged on with the write credential (opened only now), and one authentication ping
     (``auth_preflight``), never retried: a wrong password tried again locks the SAP user.

Refusals raise ``LiveWriteRefused`` (an HTTP status and the reason), never ``HTTPException``: a worker records the
reason on its run, and a route maps it to the HTTP answer with the same status and detail (the ``refused_as_http``
decorator of api/server_error.py, and an app-wide handler in api/main.py).

Which checks apply is a per-kind policy (``POLICIES``), stated once. The write-back kinds correct records in the
system of record, which is usually production: they write to a production system only when an administrator has
opened that system to writes (sap_systems.production_writes_allowed, part of the fingerprint, so opening or closing it
voids every approval given before). A migration load refuses production outright. A SuccessFactors instance move may
load a production instance (loading the customer's live SuccessFactors is what a move is for) on the same opening.

One hand-off is no write by Meridian and still passes here: the Migration Cockpit's own template file, filled from an
approved workbook, which a person uploads in the Cockpit (``check_handoff``: the same four eyes on the same bytes and
the same target binding, without the switch, the sandbox or a connection, because nothing is sent).

tests/test_live_write_gate.py proves the checks; tests/test_live_write_gate_coverage.py proves that every SAP write
call in api/ and workers/ is reached only inside ``opened`` (``SENDERS`` lists the functions that send on a
connection handed to them).
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import re
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator, Optional

from sqlalchemy import text

REFUSED = "credentials refused"
UNREACHABLE = "target not reachable or credentials refused"
LIVE_OFF = "Live write-back is off on this server."
WRITEBACK_OFF = ("Live SAP write-back is off on this deployment (setting MERIDIAN_LIVE_WRITEBACK_ENABLED). Until an "
                 "administrator turns it on, deliver the fixes with the export (LSMW / BAPI file).")
SANDBOX = "Sandbox mode is on: nothing is written to SAP."
PRODUCTION = "The target is a production system; Meridian fills staging tables in non-production systems only."
PRODUCTION_NOT_OPENED = ("The target is a production system and no administrator has opened it to writes from "
                         "Meridian (Systems, production writes); nothing was sent.")
BUSY = "Another send of this {what} is running; nothing was sent. Wait for it to finish."
NOT_BOUND = ("This approval does not name the target system as it was when approved (it was given before Meridian "
             "bound approvals to the target); nothing was sent. A second user approves it again.")
TARGET_CHANGED = ("The target system was changed after the approval (its id, type, environment, host, client, "
                  "system number, router, URL, company, token URL, authentication, user or production-write "
                  "setting); nothing was sent. A second user approves it again.")
CONTENT_CHANGED = "What is sent differs from what was approved; nothing was sent. A second user approves it again."

ENVIRONMENTS = ("PRD", "QAS", "DEV")
# What reads as production, whatever the case: the stored label of older systems may be any of these, because
# the update request once stored any text (api/routes/systems.py now normalises to ENVIRONMENTS on create and update).
_PRODUCTION_RE = re.compile(r"^\s*(prd|prod|production|live|productive|prod[-_ ]?system)\s*$", re.IGNORECASE)
# The endpoint and identity of a target: a change to any of these after an approval voids the approval.
FINGERPRINT_FIELDS = ("id", "system_type", "environment", "host", "client", "sysnr", "saprouter", "base_url",
                      "company_id", "token_url", "auth_type", "username", "production_writes_allowed")
# The Migration Cockpit's staging schema (sap_systems.staging_db: host, port, user, schema, TLS; never the password)
# joins the fingerprint only when one is set, so a system without one keeps the fingerprint it had before.
STAGING_DB_FIELDS = ("host", "port", "user", "schema", "encrypt", "validate_certificate")
# The write credential (system_write_credentials, api/services/write_credential.py) joins it by its user names only,
# and only when one is set: rotating its password keeps approvals, naming another write user voids them.
_SYSTEM_SQL = ("SELECT s.id, s.name, s.system_type, s.environment, s.host, s.client, s.sysnr, s.saprouter, s.base_url, "
               "s.company_id, s.token_url, s.auth_type, s.username, s.migration_target, s.production_writes_allowed, "
               "s.staging_db, w.id IS NOT NULL AS write_credential, w.username AS write_username, "
               "w.staging_user AS write_staging_user FROM sap_systems s "
               "LEFT JOIN system_write_credentials w ON w.system_id = s.id AND w.tenant_id = s.tenant_id "
               "WHERE s.id = CAST(:s AS uuid) AND s.tenant_id = CAST(:t AS uuid)")


class LiveWriteRefused(Exception):
    """A write that must not go: the HTTP status a route answers with, the reason in the user's words, and a short
    code (off, sandbox, target, approval, busy, preflight) for a worker that records it."""

    def __init__(self, status: int, detail: str, code: str = "refused") -> None:
        super().__init__(detail)
        self.status, self.detail, self.code = status, detail, code


@dataclass(frozen=True)
class Policy:
    """What the gate checks for one kind of write."""

    sandbox_kind: str            # skipped_deliveries.kind when the sandbox holds it back
    refuse_production: bool      # a target whose environment reads as production is refused outright; otherwise a
                                 # production target needs sap_systems.production_writes_allowed, set by an admin
    migration_load: bool         # check_safety: source and target differ and the target is a migration target
    four_eyes: bool              # an approval by a second user, bound to the content and the target
    binds_content: bool          # the approval names the sha256 of what is sent
    off_status: int = 403
    off_detail: str = LIVE_OFF


POLICIES: dict[str, Policy] = {
    # Migration loads into a non-production target
    "staging_testrun": Policy("staging", True, True, four_eyes=False, binds_content=False),
    # the run's cleaned tables as sent: the approval names staging_load.rows_sha256 of the dry run; a filled
    # workbook (staging_workbook) names its bytes
    "staging_load": Policy("staging", True, True, four_eyes=True, binds_content=True),
    "staging_workbook": Policy("staging", True, True, four_eyes=True, binds_content=True),
    "s4_load": Policy("s4_load", True, True, four_eyes=True, binds_content=True),
    "cloud_load": Policy("cloud_load", True, True, four_eyes=True, binds_content=True),
    "fieldglass_upload": Policy("fieldglass_upload", True, True, four_eyes=True, binds_content=True),
    # A SuccessFactors move may load a production instance an administrator opened to writes; the approval binds
    # that instance (and the opening) and the plan
    "instance_move": Policy("instance_move", False, True, four_eyes=True, binds_content=True),
    # Write-backs correct the system of record (usually production): only one an administrator opened to writes.
    # No check_safety: the system of record is the source by design, not a migration target.
    "bapi_fix": Policy("bapi", False, False, four_eyes=True, binds_content=True, off_status=409,
                       off_detail=WRITEBACK_OFF),
    "batch_writeback": Policy("bapi", False, False, four_eyes=True, binds_content=True, off_status=409,
                              off_detail=WRITEBACK_OFF),
    "golden_record": Policy("golden_record", False, False, four_eyes=True, binds_content=True, off_status=409,
                            off_detail="Live SAP write-back is disabled on this deployment "
                                       "(MERIDIAN_LIVE_WRITEBACK_ENABLED). Nothing was written."),
    "change_request": Policy("change_request", False, False, four_eyes=True, binds_content=True, off_status=409,
                             off_detail=WRITEBACK_OFF),
}

# The functions that send on a connection handed to them. Each is called only inside ``opened`` (or from another
# sender), or with no connection at all (a dry run); tests/test_live_write_gate_coverage.py holds the code to this.
SENDERS = frozenset({
    "api.routes.writeback.apply_records",
    "api.services.golden_writeback.write_target",
    "api.services.change_requests.run_in_sap",
    "api.services.migration.instance_move.load",
    "api.services.migration.sf_module_api.send",
    "api.services.migration.sf_module_api._upsert_group",
    "api.services.migration.sf_module_api._insert_goal",
    "api.services.migration.staging_load.FunctionModuleWriter.write",
    "api.services.migration.staging_hana.HanaSqlWriter.write",
})


# ── targets ───────────────────────────────────────────────────────────────────────────────────────────────────


def is_production(environment: Any) -> bool:
    """True when an environment label reads as production, whatever its case or spacing."""
    return bool(_PRODUCTION_RE.match(str(environment or "")))


def normalise_environment(value: Optional[str]) -> Optional[str]:
    """PRD, QAS or DEV from any case; ValueError otherwise. None stays None (an update that leaves it alone)."""
    if value is None:
        return None
    v = value.strip().upper()
    if v not in ENVIRONMENTS:
        raise ValueError(f"environment must be one of {', '.join(ENVIRONMENTS)}")
    return v


def _norm_url(u: Optional[str]) -> str:
    return (u or "").strip().lower().rstrip("/")


def fingerprint(system: dict) -> str:
    """sha256 of a target's identity and endpoint (FINGERPRINT_FIELDS), normalised so that case, spacing and a
    trailing slash do not count as a change and everything else does."""
    def norm(k: str, v: Any) -> str:
        s = "" if v is None else str(v).strip()
        if k == "base_url" or k == "token_url":
            return _norm_url(s)
        if k in ("host", "saprouter", "company_id", "system_type", "auth_type", "id"):
            return s.lower()
        if k == "environment":
            return "PRD" if is_production(s) else s.upper()
        if k == "production_writes_allowed":
            return "1" if v else ""
        return s
    doc: dict[str, Any] = {k: norm(k, system.get(k)) for k in FINGERPRINT_FIELDS}
    stg = system.get("staging_db") or {}
    if stg.get("host"):
        doc["staging_db"] = {k: str(stg.get(k, "")).strip().lower() for k in STAGING_DB_FIELDS}
    if system.get("write_credential"):
        doc["write"] = {"username": str(system.get("write_username") or "").strip(),
                        "staging_user": str(system.get("write_staging_user") or "").strip()}
    return hashlib.sha256(json.dumps(doc, sort_keys=True).encode()).hexdigest()


def target_row(session: Any, tenant_id: str, system_id: Any) -> Optional[dict]:
    """The sap_systems row the gate judges, read now; None when the tenant has no such system."""
    import uuid

    try:
        uuid.UUID(str(system_id))
    except ValueError:
        return None  # a scope that is no registered system (an upload, a sandbox copy) is no target
    row = session.execute(text(_SYSTEM_SQL), {"s": str(system_id), "t": str(tenant_id)}).mappings().first()
    return dict(row) if row else None


def bound_targets(session: Any, tenant_id: str, system_ids: Any) -> dict[str, Optional[str]]:
    """{system id: fingerprint} of the targets an approval covers, taken when it is given (None: not registered)."""
    out: dict[str, Optional[str]] = {}
    for sid in sorted({str(s) for s in system_ids if s}):
        row = target_row(session, tenant_id, sid)
        out[sid] = fingerprint(row) if row else None
    return out


async def bound_targets_async(db: Any, tenant_id: str, system_ids: Any) -> dict[str, Optional[str]]:
    ids = list(system_ids)
    return await db.run_sync(lambda s: bound_targets(s, tenant_id, ids))


def same_system(a: dict, b: dict) -> bool:
    """True when ``a`` and ``b`` reach the same data. Cloud systems compare base URL and company id (one host
    may serve several companies); RFC systems compare host, client and system number."""
    if a.get("id") and str(a.get("id")) == str(b.get("id")):
        return True
    if a.get("base_url") or b.get("base_url"):
        return _norm_url(a.get("base_url")) == _norm_url(b.get("base_url")) and \
            str(a.get("company_id") or "").strip().lower() == str(b.get("company_id") or "").strip().lower()
    return all(str(a.get(k) or "").strip().lower() == str(b.get(k) or "").strip().lower()
               for k in ("host", "client", "sysnr"))


def check_safety(source: dict, target: dict, dry_run: bool) -> Optional[str]:
    """The refusal, or None. A live run needs a target flagged as a migration target; source and target must
    differ for every run."""
    if same_system(source, target):
        return "Source and target are the same system; a move needs two different systems."
    if not dry_run and not target.get("migration_target"):
        return "The target system is not flagged as a migration target; flag it before a live load."
    return None


def target_refusal(source: dict, target: dict, write: bool) -> Optional[str]:
    """Why a migration load into ``target`` is refused, or None. Every mode: source and target differ
    (check_safety) and the target is not a production system (``is_production``). A write (test run or load) also
    needs the target flagged as a migration target."""
    if is_production(target.get("environment")):
        return PRODUCTION
    return check_safety(source, target, dry_run=not write)


def _target_refusal(policy: Policy, source: Optional[dict], target: dict) -> Optional[str]:
    if is_production(target.get("environment")):
        if policy.refuse_production:
            return PRODUCTION
        if not target.get("production_writes_allowed"):
            return PRODUCTION_NOT_OPENED
    if policy.migration_load:
        return check_safety(source or {}, target, dry_run=False)
    return None


# ── four eyes ─────────────────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Approval:
    """A recorded decision as the gate reads it. ``content_sha256``: what the approver saw; ``targets``: {system id:
    fingerprint} when the decision was taken; ``content_at`` / ``decided_at``: a decision older than the content it
    names (a workbook uploaded again with the same name) does not count."""

    decision: Optional[str]
    decided_by: Optional[str]
    content_sha256: Optional[str] = None
    targets: Optional[dict] = field(default=None)
    decided_at: Optional[_dt.datetime] = None
    content_at: Optional[_dt.datetime] = None


def check_live_approval(approval: Optional[dict], starter: Optional[str]) -> Optional[tuple[int, str]]:
    """Four-eyes rule for starting a live run: (status, detail) when refused, else None. ``approval`` is the
    decision recorded for the plan's current hash; the approver must not be the user starting the run."""
    if not approval:
        return 409, "A live move needs approval by a second user for this plan and its current pre-flight first."
    if approval["decision"] != "approved":
        return 409, "The approver rejected this plan; it needs a new pre-flight and a new approval."
    if not starter or str(approval["decided_by"]) == str(starter):
        return 403, "A different user from the one starting the live move must have approved it."
    return None


def check_workbook_approval(wb: Optional[dict], sha256: str, starter: Optional[str]) -> Optional[tuple[int, str]]:
    """Four-eyes rule for loading a filled workbook: (status, detail) when refused, else None. ``wb`` is the run's
    last dry-run workbook with the decision bound to its sha256 (WorkbookApprovalOut); ``sha256`` is the file sent.
    The run's own approval never covers a workbook: the approval names the bytes, as move_plan_approvals does."""
    if not wb or wb["sha256"] != sha256:
        last = f" The last one checked is {wb['name']} ({wb['sha256'][:12]})." if wb else ""
        return 409, (f"This workbook ({sha256[:12]}) is not the one checked and approved for this run.{last} "
                     "Run the dry run on it and have a second user approve that file.")
    if not wb.get("decision"):
        return 409, (f"No one has approved the workbook {wb['name']} ({sha256[:12]}) yet. A second user approves "
                     "the file after its dry run; the run's approval does not cover a workbook.")
    if wb.get("decided_at") and wb["decided_at"] < wb["uploaded_at"]:
        return 409, (f"The approval of {wb['name']} predates its last upload. A second user approves it again.")
    return check_live_approval({"decision": wb["decision"], "decided_by": wb["decided_by"]}, starter)


def approval_refusal(approval: Optional[Approval], *, starter: Optional[str], content_sha256: Optional[str],
                     target: dict, binds_content: bool = True) -> Optional[tuple[int, str]]:
    """The four-eyes refusal at send time, or None: approved, by a user other than ``starter``, on this content
    (when the kind binds content) and on ``target`` as it is now."""
    refused = check_live_approval({"decision": approval.decision, "decided_by": approval.decided_by}
                                  if approval and approval.decision else None, starter)
    if refused or approval is None:
        return refused
    if binds_content and (not content_sha256 or approval.content_sha256 != content_sha256):
        return 409, CONTENT_CHANGED
    if approval.decided_at and approval.content_at and approval.decided_at < approval.content_at:
        return 409, CONTENT_CHANGED
    bound = (approval.targets or {}).get(str(target.get("id")))
    if not bound:
        return 409, NOT_BOUND
    if bound != fingerprint(target):
        return 409, TARGET_CHANGED
    return None


def check_handoff(session: Any, tenant_id: str, *, run_id: Any, target_id: Any, content_sha256: str,
                  starter: Optional[str]) -> Optional[dict]:
    """The Migration Cockpit's own template file, filled from a workbook, before Meridian hands it to a person to
    upload in the Cockpit: approved by a user other than ``starter``, on these bytes (the workbook the run last dry-ran,
    load_approval) and, when the run has a target, on that target as it is now (its fingerprint). No switch, no
    sandbox and no connection: nothing is sent to SAP. Returns the target row (None without a target); raises
    LiveWriteRefused. A production target is allowed: the customer's Cockpit, not Meridian, loads it."""
    approval = load_approval(session, tenant_id, run_id, content_sha256)
    target = target_row(session, tenant_id, target_id) if target_id else None
    if target is None:
        refused = check_live_approval({"decision": approval.decision, "decided_by": approval.decided_by}
                                      if approval and approval.decision else None, starter)
        if not refused and approval is not None and approval.content_sha256 != content_sha256:
            refused = (409, CONTENT_CHANGED)
    else:
        refused = approval_refusal(approval, starter=starter, content_sha256=content_sha256, target=target)
    if refused:
        raise LiveWriteRefused(refused[0], refused[1], "approval")
    return target


# ── the checks, one at a time ─────────────────────────────────────────────────────────────────────────────────


def require_enabled(kind: str) -> None:
    """MERIDIAN_LIVE_WRITEBACK_ENABLED, read now."""
    from api.config import settings

    if not settings.live_writeback_enabled:
        p = POLICIES[kind]
        raise LiveWriteRefused(p.off_status, p.off_detail, "off")


async def admit(db: Any, tenant_id: Any, kind: str, subject: str) -> bool:
    """The request-time gate: the switch (raises), then the sandbox. True when the sandbox holds the write back
    (the skip is recorded; the caller commits and answers that nothing was sent)."""
    from api.services import sandbox

    require_enabled(kind)
    return await sandbox.held_back(db, tenant_id, "write_back", POLICIES[kind].sandbox_kind, subject)


def auth_preflight(connector: Any) -> Optional[str]:
    """One request to the target before any load. Returns the stop reason, or None when the target answered.
    Never retried: repeated attempts with wrong credentials lock the account."""
    try:
        ok = connector.ping()
    except Exception:  # noqa: BLE001 - any raise is a refusal, the message may carry the credential
        return REFUSED
    return None if ok else UNREACHABLE


@contextmanager
def run_lock(session: Any, key: str, what: str = "run") -> Iterator[None]:
    """A Postgres advisory lock on ``key`` for the length of the block, on a connection of its own (the session
    commits, and may change connection, while the write runs). A second holder is refused, never queued. A
    connection whose unlock fails is discarded, so the lock never outlives the send."""
    conn = session.get_bind().connect()
    try:
        got = conn.execute(text("SELECT pg_try_advisory_lock(hashtextextended(:k, 0))"),
                           {"k": f"live_write:{key}"}).scalar()
        conn.commit()
        if not got:
            raise LiveWriteRefused(409, BUSY.format(what=what), "busy")
        try:
            yield
        finally:
            try:
                conn.execute(text("SELECT pg_advisory_unlock(hashtextextended(:k, 0))"), {"k": f"live_write:{key}"})
                conn.commit()
            except Exception:  # noqa: BLE001 - never hand a connection that may hold the lock back to the pool
                conn.invalidate()
    finally:
        conn.close()


def _close(conn: Any) -> None:
    close = getattr(conn, "close", None)
    if close is not None:
        try:
            close()
        except Exception:  # noqa: BLE001 - closing a connection that failed must not hide the failure
            pass


def check(session: Any, kind: str, tenant_id: str, *, target_id: Any, subject: str,
          source: Optional[dict] = None, approval: Optional[Approval] = None, starter: Optional[str] = None,
          content_sha256: Optional[str] = None, credential: str = "sap") -> dict:
    """Steps 1 to 4 of the module docstring on data read now; returns the target row. Raises LiveWriteRefused."""
    from api.services import write_credential as wc

    from api.services.sandbox import held_back_sync

    policy = POLICIES[kind]
    require_enabled(kind)
    if held_back_sync(session, tenant_id, "write_back", policy.sandbox_kind, subject):
        session.commit()  # keep the recorded skip
        raise LiveWriteRefused(409, SANDBOX, "sandbox")
    target = target_row(session, tenant_id, target_id)
    if target is None:
        raise LiveWriteRefused(409, "The target system is not registered for this tenant; nothing was sent.",
                               "target")
    why = _target_refusal(policy, source, target)
    if why:
        raise LiveWriteRefused(409, why, "target")
    if not target.get("write_credential"):
        raise LiveWriteRefused(409, wc.NO_WRITE_CREDENTIAL, "credential")
    if credential == "staging" and not (target.get("write_staging_user") or "").strip():
        raise LiveWriteRefused(409, wc.NO_STAGING_WRITE, "credential")
    if policy.four_eyes:
        refused = approval_refusal(approval, starter=starter, content_sha256=content_sha256, target=target,
                                   binds_content=policy.binds_content)
        if refused:
            raise LiveWriteRefused(refused[0], refused[1], "approval")
    return target


@contextmanager
def opened(session: Any, kind: str, tenant_id: str, *, target_id: Any, subject: str,
           source: Optional[dict] = None, approval: Optional[Approval] = None, starter: Optional[str] = None,
           content_sha256: Optional[str] = None, connect: Optional[Callable[[dict], Any]] = None,
           lock_key: Optional[str] = None, credential: str = "sap") -> Iterator[Any]:
    """The connected target, after every check of the module docstring has passed; closed and unlocked after the
    block. The connection always logs on with the target's write credential, never the extraction user
    (``write_credential.write_params``; ``credential="staging"``: the staging schema's write user). ``connect``
    builds the connection from those parameters (default: the extraction dispatch, connect_sap_system); a connector
    error it raises passes through for the caller to record. ``lock_key`` defaults to ``subject``."""
    from api.services import write_credential as wc

    check(session, kind, tenant_id, target_id=target_id, subject=subject, source=source, approval=approval,
          starter=starter, content_sha256=content_sha256, credential=credential)
    with run_lock(session, f"{tenant_id}:{lock_key or subject}", kind.replace("_", " ")):
        params = wc.write_params(session, tenant_id, target_id, credential)
        if connect is None:
            from api.services.connectivity_manager import connect_sap_system

            conn = connect_sap_system(params["system_type"], params)
        else:
            conn = connect(params)
        try:
            why = auth_preflight(conn)
            if why:
                raise LiveWriteRefused(502, why, "preflight")
            yield conn
        finally:
            _close(conn)


# ── approvals as the paths store them ─────────────────────────────────────────────────────────────────────────


def _parse_at(v: Any) -> Optional[_dt.datetime]:
    if v is None or isinstance(v, _dt.datetime):
        return v
    try:
        d = _dt.datetime.fromisoformat(str(v))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=_dt.timezone.utc)


def load_approval(session: Any, tenant_id: str, run_id: Any, workbook_sha256: Optional[str] = None) -> Optional[Approval]:
    """A migration run's load decision (load_approvals) read now: the run's own, or the one on the filled workbook
    or records with ``workbook_sha256`` (the content the run last dry-ran, migration_runs.staging_filled)."""
    a = session.execute(text(
        "SELECT decision, decided_by, decided_at, workbook_sha256, bound_targets FROM load_approvals "
        "WHERE run_id = CAST(:r AS uuid) AND tenant_id = CAST(:t AS uuid) "
        "AND coalesce(workbook_sha256, '') = coalesce(CAST(:w AS text), '')"),
        {"r": str(run_id), "t": str(tenant_id), "w": workbook_sha256}).mappings().first()
    if a is None:
        return None
    content_at = None
    if workbook_sha256:
        filled = session.execute(text("SELECT staging_filled FROM migration_runs WHERE id = CAST(:r AS uuid) "
                                      "AND tenant_id = CAST(:t AS uuid)"),
                                 {"r": str(run_id), "t": str(tenant_id)}).scalar() or {}
        if filled.get("sha256") != workbook_sha256:
            return None  # the approved content is no longer the run's last dry run
        content_at = _parse_at(filled.get("at"))
    return Approval(a["decision"], str(a["decided_by"]) if a["decided_by"] else None, a["workbook_sha256"],
                    a["bound_targets"], a["decided_at"], content_at)
