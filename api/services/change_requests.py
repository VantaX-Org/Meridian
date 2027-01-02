"""Master data change requests (migration 120): propose, check, approve and create or change a record in SAP.

Lifecycle:

  draft         the requester edits the proposal: SAP fields with values (``payload``, TABLE.FIELD: value), for a
                create, or for a change of the record ``object_key`` (MATNR=...|WERKS=...)
  (validate)    Meridian's own rules run on the proposal as a one-row frame (checks/runner.py run_checks, the tenant's
                rule governance applied), and the master records are searched for likely duplicates
                (api/services/merge_explain.py explain_pair, with the tenant's match rules). Nothing is blocked: the
                requester and the approvers see what the record would fail and what it may duplicate, and a
                workflow condition may test it (rule_failures, critical_failures, duplicates).
  submitted     validated again and handed to the tenant's change request workflow (api/services/workflow.py)
  in_approval   the workflow runs; approved or rejected when it ends
  approved      every step approved. With live write-back on (MERIDIAN_LIVE_WRITEBACK_ENABLED), outside sandbox mode,
                and a registered ABAP system with stored credentials, it moves to creating and a worker creates it;
                otherwise it stays approved with an export load file and the reason (``delivery`` = export)
  creating      workers/tasks/change_requests.py: simulate, then create (sap/bapi_create.py) or change
                (sap/bapi_writeback.py), commit only on no E or A message; the phase reached is stored before the
                commit is sent, so a retry never creates twice
  created       SAP committed it; ``sap_key`` is the created key, ``sap_result`` SAP's RETURN messages
  failed        SAP refused it or the connection failed after the retries; the messages say why. A failure before
                the commit may be retried; one during the commit is not retried (check SAP first)
  rejected, cancelled

Every transition is a workflow_events row (and audit_log), a ``change_request.*`` webhook event and, for the
requester, an inbox notification. Synchronous (a Session, app.tenant_id set by the caller, who commits).
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import text

from api.services import workflow
from sap.bapi_create import MODULE_OF, OBJECTS, plan_create

logger = logging.getLogger("meridian.change_requests")

KIND = "change_request"
STATUSES = ("draft", "submitted", "in_approval", "approved", "rejected", "creating", "created", "failed", "cancelled")
EDITABLE = ("draft",)
CANCELLABLE = ("draft", "submitted", "in_approval", "approved", "failed")
OBJECT_TABLES: dict[str, set[str]] = {
    "material": {"MARA", "MARC", "MBEW", "MVKE", "MAKT", "MARM"},
    "business_partner": {"BUT000", "BUT100", "ADRC"},
    "customer": {"KNA1", "KNVV", "KNB1", "BUT000", "BUT100", "ADRC"},
    "vendor": {"LFA1", "LFB1", "LFM1", "LFBK", "BUT000", "BUT100", "ADRC"},
}
# The record key field of each object and the table it lives in (placeholders while a record is not created yet).
KEY_FIELD = {"material": ("MARA", "MATNR"), "business_partner": ("BUT000", "PARTNER"), "customer": ("KNA1", "KUNNR"),
             "vendor": ("LFA1", "LIFNR")}
NEW_KEY = "NEW"
# Master record domains searched for duplicates, and how the proposal's fields read in each domain.
DUPLICATE_DOMAINS: dict[str, tuple[str, ...]] = {
    "material": ("material_master",), "business_partner": ("business_partner",),
    "customer": ("business_partner", "sd_customer_master"), "vendor": ("business_partner", "accounts_payable"),
}
MAX_CANDIDATES = 5000
MAX_DUPLICATES = 10
MAX_MASS_RECORDS = 10000
EXPORT_FORMAT = "meridian.change_request.v1"
MASS_EXPORT = "A mass change goes to SAP with the export load file; Meridian does not write it back"
LIVE_OFF = ("Live SAP write-back is off on this deployment (MERIDIAN_LIVE_WRITEBACK_ENABLED); the approved record "
            "goes to SAP with the export load file")
SANDBOX = "Sandbox mode is on: nothing is written to SAP; the approved record goes with the export load file"
NO_SYSTEM = ("No registered ABAP system with stored credentials is the target of this request; the approved record "
             "goes with the export load file")


class RequestError(Exception):
    def __init__(self, status: int, detail: Any) -> None:
        super().__init__(str(detail))
        self.status = status
        self.detail = detail


# ── the proposal ──────────────────────────────────────────────────────────────


def normalise(payload: dict[str, Any]) -> dict[str, Any]:
    return {str(k).strip().upper(): v for k, v in payload.items()}


def check_payload(obj: str, kind: str, payload: dict[str, Any], object_key: Optional[str],
                  record_keys: Optional[list[str]] = None) -> list[str]:
    """Problems with a proposal, as sentences: fields of another object, fields SAP does not have, values longer than
    the field, values that are not plain text or numbers, a change without its record key."""
    from sap.ddic import get_dictionary

    if obj not in OBJECTS:
        return [f"Unknown object {obj}."]
    d = get_dictionary("ecc")
    out: list[str] = []
    for f, v in normalise(payload).items():
        table = f.split(".")[0] if "." in f else ""
        if table not in OBJECT_TABLES[obj]:
            out.append(f"{f}: not a field of a {obj.replace('_', ' ')} (tables {', '.join(sorted(OBJECT_TABLES[obj]))}).")
            continue
        meta = d.resolve(f)
        if meta is None:
            out.append(f"{f}: SAP has no such field.")
            continue
        if v is not None and not isinstance(v, (str, int, float, bool)):
            out.append(f"{f}: give a single value.")
            continue
        length = getattr(meta, "length", None)
        if meta.type == "CHAR" and length and v is not None and len(str(v)) > int(length) and f != "BUT100.RLTYP":
            out.append(f"{f}: at most {length} characters.")
    if kind == "change" and not (object_key or "").strip():
        out.append("A change names the record it changes (object_key).")
    if kind == "mass_change":
        from sap.bapi_writeback import parse_key

        kf = KEY_FIELD[obj][1]
        if not record_keys:
            out.append("A mass change names the records it changes (record_keys).")
        elif len(record_keys) > MAX_MASS_RECORDS:
            out.append(f"At most {MAX_MASS_RECORDS} records in one mass change.")
        else:
            bad = [k for k in record_keys if not parse_key(k).get(kf)]
            if bad:
                out.append(f"{len(bad)} record key(s) lack {kf}, e.g. {bad[0][:60]}.")
        if any(v is None or str(v).strip() == "" for v in payload.values()):
            out.append("Give every field a new value; a mass change does not blank fields.")
    if not payload:
        out.append("Propose at least one field.")
    return out


def _frame(obj: str, payload: dict[str, Any], object_key: Optional[str]):
    """The proposal as a one-row TABLE.FIELD frame, with the record key in every table that has its fields."""
    import pandas as pd

    from sap.bapi_writeback import parse_key
    from sap.ddic import get_dictionary

    d = get_dictionary("ecc")
    row = {f: ("" if v is None else str(v)) for f, v in normalise(payload).items()}
    keys = parse_key(object_key or "")
    table, kf = KEY_FIELD[obj]
    keys.setdefault(kf, str(row.get(f"{table}.{kf}") or NEW_KEY))
    placeholders = set()
    for t in sorted({f.split(".")[0] for f in row} | {table}):
        for k, v in keys.items():
            col = f"{t}.{k}"
            if col not in row and d.resolve(col) is not None:
                row[col] = v
                if v == NEW_KEY:
                    placeholders.add(col)
    return pd.DataFrame([row]), placeholders


FORM_MAX_VALUES = 500  # a check table longer than this is typed, not picked


def form_fields(obj: str, live_values: Optional[dict[str, set[str]]] = None) -> list[dict[str, Any]]:
    """The data collection form of an object: every field the object's rules read (and the create BAPI needs) in
    the object's tables, as SAP's dictionary describes it. A field the dictionary does not know is left out, never
    guessed. Allowed values come from the domain's fixed values, else the check table's values in the system's live
    configuration (``live_values``: CHECKTABLE.FIELD -> values), else the values the object's rules accept."""
    from api.services.dq_firewall import module_fields
    from checks.runner import module_rules
    from sap.bapi_create import BP_FIELDS, CVI_ALIASES, MATERIAL_REQUIRED
    from sap.ddic import get_dictionary

    if obj not in OBJECTS:
        return []
    rules = module_rules(MODULE_OF[obj])
    wanted = set(module_fields(MODULE_OF[obj])) | set(MATERIAL_REQUIRED if obj == "material" else ())
    wanted |= set(BP_FIELDS) if obj in ("business_partner", "customer", "vendor") else set()
    wanted |= set(CVI_ALIASES.get(obj, {}))
    required = set(MATERIAL_REQUIRED if obj == "material" else ())
    required |= {r["field"] for r in rules if r.get("check_class") == "null_check" and r.get("severity") == "critical"
                 and isinstance(r.get("field"), str) and not r.get("condition")}
    key = ".".join(KEY_FIELD[obj])
    required.discard(key)  # a new record's number is assigned by SAP or its number range
    by_field: dict[str, list[dict]] = {}
    for r in rules:
        if isinstance(r.get("field"), str):
            by_field.setdefault(r["field"].upper(), []).append(r)
    d = get_dictionary("ecc")
    live_values = live_values or {}
    out: list[dict[str, Any]] = []
    for qf in sorted(wanted):
        table, _, name = qf.partition(".")
        if table not in OBJECT_TABLES[obj] or not name:
            continue
        f = d.field(table, name)
        if f is None:
            continue
        values: list[dict[str, Optional[str]]] = []
        source = None
        fixed = [{"value": v.low, "label": v.text or None} for v in f.fixed_values if not v.high]
        live = sorted(live_values.get(f.check_ref or "", ()))
        if fixed and not any(v.high for v in f.fixed_values):
            values, source = fixed, "domain"
        elif live and len(live) <= FORM_MAX_VALUES:
            values, source = [{"value": v, "label": None} for v in live], "check_table"
        else:
            for r in by_field.get(qf, ()):
                src = r.get("valid_values_with_labels") or r.get("allowed_values")
                if isinstance(src, dict) and src:
                    values = [{"value": str(k), "label": None if v is None else str(v)} for k, v in src.items()]
                elif isinstance(src, (list, tuple)) and src:
                    values = [{"value": "" if v is None else str(v), "label": None} for v in src]
                if values:
                    source = "rule"
                    break
        ct = d.table(f.check_table) if f.check_table else None
        out.append({
            "field": qf, "table": table, "name": name, "label": f.description or qf,
            "table_label": ((tb.description if (tb := d.table(table)) else None) or table),
            "type": f.type, "length": f.length, "decimals": f.decimals, "key": bool(f.key) or qf == key,
            "required": qf in required, "check_table": f.check_table,
            "check_table_label": ct.description if ct else None,
            "values": values, "values_source": source, "rules": len(by_field.get(qf, ())),
        })
    out.sort(key=lambda x: (not x["required"], x["table"], x["name"]))
    return out


def rule_results(tid: str, obj: str, payload: dict[str, Any], object_key: Optional[str],
                 overrides: dict | None, extra_rules: list[dict] | None) -> dict:
    """Meridian's rules on the proposal: {rules_run, failures: [{check_id, severity, dimension, field, message}]}.
    CPU only (no database): the route runs it on a worker thread."""
    from checks.runner import run_checks

    df, placeholders = _frame(obj, payload, object_key)
    results = run_checks(MODULE_OF[obj], df, tid, overrides=overrides, extra_rules=extra_rules)
    failures = []
    for r in results:
        if r.passed or r.error or not r.affected_count:
            continue
        if r.field in placeholders:
            continue  # a rule on the number SAP has not given yet
        failures.append({"check_id": r.check_id, "severity": r.severity, "dimension": r.dimension, "field": r.field,
                         "message": r.message})
    order = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    failures.sort(key=lambda x: (order.get(x["severity"], 9), x["check_id"]))
    return {"rules_run": len(results), "failures": failures}


def governance(session) -> tuple[dict, list[dict]]:
    """The tenant's rule overrides and authored rules, as a run applies them (workers/tasks/run_checks.py)."""
    from checks import lifecycle
    from checks.overrides import load_overrides

    overrides = load_overrides(session)
    authored = lifecycle.authored_rules({rid: o["body"] for rid, o in overrides.items() if "body" in o})
    return overrides, authored


def _aliases(obj: str) -> dict[str, str]:
    from sap.bapi_create import CVI_ALIASES
    return CVI_ALIASES.get(obj, {})


def duplicates(session, tid: str, obj: str, payload: dict[str, Any], exclude_key: Optional[str] = None) -> list[dict]:
    """Master records the proposal may duplicate: scored with the tenant's match rules of each domain (the shipped
    defaults where it has none), best first, the review band and above. Values shown are masked as the merge
    explanation masks them."""
    from api.services.merge_explain import explain_pair
    from workers.tasks.run_match import DEFAULT_RULES

    values = normalise(payload)
    for src, dst in _aliases(obj).items():
        if src in values:
            values.setdefault(dst, values[src])
    out: list[dict] = []
    for domain in DUPLICATE_DOMAINS[obj]:
        rules = [dict(r._mapping) for r in session.execute(text(
            "SELECT field, match_type, weight, threshold FROM match_rules WHERE tenant_id = CAST(:t AS uuid) "
            "AND domain = :d AND active"), {"t": tid, "d": domain})]
        if not rules:
            rules = [{"field": f, "match_type": m, "weight": w, "threshold": th} for f, m, w, th in
                     DEFAULT_RULES.get(domain, [])]
        if not rules or not any(values.get(r["field"].upper()) for r in rules):
            continue
        a = {r["field"]: values.get(r["field"].upper()) for r in rules}
        rows = session.execute(text(
            "SELECT id::text, sap_object_key, golden_fields FROM master_records WHERE tenant_id = CAST(:t AS uuid) "
            "AND domain = :d AND merged_into IS NULL AND (CAST(:x AS text) IS NULL OR sap_object_key <> :x) "
            "ORDER BY updated_at DESC LIMIT :n"), {"t": tid, "d": domain, "x": exclude_key, "n": MAX_CANDIDATES})
        for rid, key, golden in rows:
            g = golden or {}
            b = {r["field"]: g.get(r["field"], g.get(r["field"].split(".")[-1])) for r in rules}
            ex = explain_pair(rules, a, b)
            if ex["band"] == "auto_dismiss":
                continue
            out.append({"master_record_id": rid, "domain": domain, "sap_object_key": key, "score": ex["total"],
                        "band": ex["band"],
                        "attributes": [{"field": x["field"], "similarity": x["similarity"], "value": x.get("value_b")}
                                       for x in ex["attributes"] if not x["skipped"]]})
    out.sort(key=lambda x: (-x["score"], x["sap_object_key"]))
    return out[:MAX_DUPLICATES]


def facts(cr: dict, precheck: Optional[dict], classes: list[str]) -> dict:
    """What a workflow condition may test about a change request (workflow.FACTS)."""
    pc = precheck or {}
    failures = pc.get("failures") or []
    fields = sorted(normalise(cr["payload"]))
    return {"title": title_of(cr), "kind": cr["kind"], "object": cr["object"], "modules": [MODULE_OF[cr["object"]]],
            "fields": fields, "policy_classes": classes,
            "target_system_id": str(cr["target_system_id"]) if cr.get("target_system_id") else None,
            "rule_failures": len(failures), "critical_failures": sum(1 for f in failures if f["severity"] == "critical"),
            "duplicates": len(pc.get("duplicates") or []), "records": cr.get("record_count") or 1,
            "critical_fields": cr.get("critical_fields") or []}


def title_of(cr: dict) -> str:
    if cr.get("title"):
        return str(cr["title"])
    what = cr["object"].replace("_", " ")
    if cr["kind"] == "mass_change":
        return f"Mass change of {cr.get('record_count') or 0} {what} records"
    return f"New {what}" if cr["kind"] == "create" else f"Change of {what} {cr.get('object_key') or ''}".strip()


# ── reading and writing ───────────────────────────────────────────────────────


COLS = ("id::text AS id, kind, object, target_system_id::text AS target_system_id, object_key, title, payload, status, "
        "requester_id::text AS requester_id, requester_label, workflow_instance_id::text AS workflow_instance_id, "
        "precheck, validated_at, sap_key, sap_result, sap_phase, sap_attempts, delivery, export IS NOT NULL AS has_export, "
        "reason, created_at, updated_at, submitted_at, decided_at, completed_at, entry_released_at, "
        "COALESCE(jsonb_array_length(record_keys), 0) AS record_count, "
        "(SELECT t.due_at FROM workflow_tasks t WHERE t.tenant_id = change_requests.tenant_id "
        "AND t.instance_id = change_requests.workflow_instance_id AND t.status = 'pending' "
        "ORDER BY t.step_index LIMIT 1) AS due_at, "
        "(SELECT t.step_name FROM workflow_tasks t WHERE t.tenant_id = change_requests.tenant_id "
        "AND t.instance_id = change_requests.workflow_instance_id AND t.status = 'pending' "
        "ORDER BY t.step_index LIMIT 1) AS waiting_step")


def load(session, tid: str, cr_id: str, lock: bool = False) -> dict:
    row = session.execute(text(f"SELECT {COLS} FROM change_requests WHERE id = CAST(:i AS uuid) "
                               f"AND tenant_id = CAST(:t AS uuid){' FOR UPDATE' if lock else ''}"),
                          {"i": cr_id, "t": tid}).mappings().first()
    if row is None:
        raise RequestError(404, "Change request not found.")
    cr = dict(row)
    if cr["kind"] == "mass_change":  # the keys are up to 10,000 strings: not in the list rows (COLS)
        cr["record_keys"] = session.execute(text("SELECT record_keys FROM change_requests WHERE id = CAST(:i AS uuid) "
                                                 "AND tenant_id = CAST(:t AS uuid)"), {"i": cr_id, "t": tid}).scalar() or []
    cr["critical_fields"] = critical_hits(cr, critical_set(session, tid))
    return cr


def webhook_data(cr: dict, status: str) -> dict:
    return {"change_request_id": cr["id"], "kind": cr["kind"], "object": cr["object"], "status": status,
            "title": title_of(cr)[:200], "target_system_id": cr.get("target_system_id")}


def transition(session, tid: str, cr: dict, to: str, actor_id: Optional[str], actor_label: Optional[str],
               note: Optional[str] = None, *, event: Optional[str] = None, notify: bool = False,
               **cols: Any) -> dict:
    """Move a request to ``to`` (with any other columns), record it, queue its webhook event and, when asked, tell
    the requester. Returns the request as it now is."""
    sets = ", ".join([f"{k} = :{k}" if k not in ("sap_result", "export", "precheck") else f"{k} = CAST(:{k} AS jsonb)"
                      for k in cols] + ["status = :to", "updated_at = now()"])
    params = {k: (json.dumps(v, default=str) if k in ("sap_result", "export", "precheck") and v is not None else v)
              for k, v in cols.items()}
    session.execute(text(f"UPDATE change_requests SET {sets} WHERE id = CAST(:i AS uuid) AND tenant_id = CAST(:t AS uuid)"),
                    {**params, "to": to, "i": cr["id"], "t": tid})
    workflow.event(session, tid, KIND, cr["id"], event or to, instance_id=cr.get("workflow_instance_id"),
                   from_status=cr["status"], to_status=to, actor_id=actor_id, actor_label=actor_label,
                   detail={"note": note} if note else None)
    name = f"change_request.{to}" if to in ("submitted", "approved", "rejected", "created", "failed", "cancelled") \
        else None
    if name:
        workflow._webhook(session, tid, name, webhook_data(cr, to))
    if notify and cr.get("requester_id") and cr["requester_id"] != actor_id:
        words = {"created": "was created in SAP", "failed": "could not be written to SAP",
                 "approved": "was approved"}.get(to, f"is {to.replace('_', ' ')}")
        workflow._notify(session, tid, cr["requester_id"], f"{title_of(cr)} {words}",
                         note or f"Your change request {words}.", workflow.link_of(KIND, cr["id"]))
    return load(session, tid, cr["id"])


# ── after the approval: SAP or the export ─────────────────────────────────────


def export_file(cr: dict, reason: str) -> dict:
    """The load file of an approved request: its fields, how SAP would take them (the planned calls, or for a change
    the BAPI per field) and why it goes by file."""
    from sap.bapi_writeback import plan_field

    payload = normalise(cr["payload"])
    if cr["kind"] == "mass_change":
        return {"format": EXPORT_FORMAT, "change_request_id": cr["id"], "kind": "mass_change", "object": cr["object"],
                "reason": reason, "fields": [{"field": f, "value": v} for f, v in sorted(payload.items())],
                "record_keys": cr.get("record_keys") or []}
    doc: dict[str, Any] = {"format": EXPORT_FORMAT, "change_request_id": cr["id"], "kind": cr["kind"],
                           "object": cr["object"], "object_key": cr.get("object_key"),
                           "target_system_id": cr.get("target_system_id"), "reason": reason,
                           "fields": [{"field": f, "value": v} for f, v in sorted(payload.items())]}
    if cr["kind"] == "create":
        doc["plan"] = plan_create(cr["object"], payload).as_dict()
    else:
        module = MODULE_OF[cr["object"]]
        doc["plan"] = [{"field": f, "bapi": p.bapi, "supported": p.supported, "reason": p.reason}
                       for f in sorted(payload) for p in [plan_field(module, f, cr.get("object_key") or "")]]
    return doc


def abap_system(session, tid: str, system_id: Optional[str]) -> bool:
    if not system_id:
        return False
    return bool(session.execute(text(
        "SELECT 1 FROM sap_systems s JOIN system_credentials c ON c.system_id = s.id WHERE s.tenant_id = CAST(:t AS uuid) "
        "AND s.id = CAST(:s AS uuid) AND s.system_type IN ('ecc', 's4hana_onprem', 'ewm') LIMIT 1"),
        {"t": tid, "s": system_id}).first())


def after_approval(session, tid: str, cr: dict, actor_id: Optional[str], actor_label: Optional[str],
                   live_enabled: bool) -> dict:
    """An approved request: to SAP (status creating; the caller queues the worker after its commit) or, when live
    write-back is off, the tenant is in sandbox mode or no ABAP system with credentials is its target, approved with
    the export load file and the reason."""
    from api.services.sandbox import held_back_sync

    if cr["kind"] == "mass_change":  # never written to SAP by Meridian: the load file goes, the changes are recorded
        n = record_mass_changes(session, tid, cr, actor_id, actor_label)
        return transition(session, tid, cr, "approved", actor_id, actor_label, MASS_EXPORT, notify=True,
                          decided_at=datetime.now(timezone.utc), delivery="export", reason=MASS_EXPORT,
                          export=export_file(cr, MASS_EXPORT) | {"records_changed": n})
    reason = None
    if not live_enabled:
        reason = LIVE_OFF
    elif held_back_sync(session, tid, "write_back", "change_request", cr["id"]):
        reason = SANDBOX
    elif not abap_system(session, tid, cr.get("target_system_id")):
        reason = NO_SYSTEM
    now = datetime.now(timezone.utc)
    if reason:
        return transition(session, tid, cr, "approved", actor_id, actor_label, reason, notify=True, decided_at=now,
                          delivery="export", reason=reason, export=export_file(cr, reason))
    cr = transition(session, tid, cr, "approved", actor_id, actor_label, notify=False, decided_at=now)
    bind_approval(session, tid, cr, actor_id)
    return transition(session, tid, cr, "creating", actor_id, actor_label, delivery="sap", sap_phase=None)


def payload_sha256(cr: dict) -> str:
    """sha256 of what a request writes: its kind, object, key, target and payload as approved."""
    import hashlib

    return hashlib.sha256(json.dumps({k: cr.get(k) for k in ("kind", "object", "object_key", "target_system_id",
                                                              "payload")}, sort_keys=True, default=str).encode()
                          ).hexdigest()


def bind_approval(session, tid: str, cr: dict, approver: Optional[str]) -> None:
    """Keep the approval as the live-write gate checks it at send time (api/services/live_write_gate.py): the
    approver, the sha256 of the payload and the target system as it is now."""
    from api.services.live_write_gate import bound_targets

    session.execute(text(
        "UPDATE change_requests SET approved_sha256 = :sha, approved_by = CAST(:u AS uuid), "
        "bound_targets = CAST(:b AS jsonb) WHERE id = CAST(:i AS uuid) AND tenant_id = CAST(:t AS uuid)"),
        {"sha": payload_sha256(cr), "u": approver, "i": cr["id"], "t": tid,
         "b": json.dumps(bound_targets(session, tid, [cr.get("target_system_id")]))})


def approval_of(session, tid: str, cr: dict) -> Any:
    """The request's approval as the live-write gate reads it."""
    from api.services.live_write_gate import Approval

    row = session.execute(text(
        "SELECT approved_sha256, approved_by::text AS approved_by, bound_targets FROM change_requests "
        "WHERE id = CAST(:i AS uuid) AND tenant_id = CAST(:t AS uuid)"), {"i": cr["id"], "t": tid}).mappings().first()
    if row is None or not row["approved_by"]:
        return None
    return Approval("approved", row["approved_by"], row["approved_sha256"], row["bound_targets"])


def on_decided(session, tid: str, cr: dict, res: dict, actor_id: Optional[str], actor_label: Optional[str],
               comment: Optional[str], live_enabled: bool) -> dict:
    """Follow the workflow's outcome after a decision."""
    if res["status"] == "approved":
        return after_approval(session, tid, cr, actor_id, actor_label, live_enabled)
    if res["status"] == "rejected":
        return transition(session, tid, cr, "rejected", actor_id, actor_label, comment,
                          decided_at=datetime.now(timezone.utc))
    return load(session, tid, cr["id"])


# ── in SAP (the worker) ───────────────────────────────────────────────────────


def target_gateway(session, tid: str, system_id: Optional[str]) -> tuple[str, Any]:
    """(the target's system type, its SAP Gateway connector or None). An S/4HANA on-premise target with a Gateway URL
    creates through SAP's released APIs (sap/bapi_create.create_released); every other target, and one whose Gateway
    cannot be set up, keeps the RFC connection alone. The Gateway logs on with the write credential. No request is
    sent here."""
    from api.services.connectivity_manager import ConnectivityManager, connect_onprem_odata
    from sap.base import SAPConnectorError

    if not system_id:
        return "", None
    mgr = ConnectivityManager(session, tid)
    try:
        row = mgr._load_system(str(system_id))
    except SAPConnectorError:
        return "", None
    if row.system_type != "s4hana_onprem" or not getattr(row, "base_url", None):
        return row.system_type, None
    # a create is a live write: the Gateway logs on with the write credential, like the RFC connection the live-write
    # gate opened for it (api/services/write_credential.py), never with the extraction user
    from api.services import write_credential
    from api.services.live_write_gate import LiveWriteRefused

    try:
        params = write_credential.write_params(session, tid, str(system_id))
    except LiveWriteRefused:
        return row.system_type, None
    try:
        return row.system_type, connect_onprem_odata(params)
    except SAPConnectorError as e:
        logger.warning("change request: the Gateway of the S/4HANA target could not be set up (%s)", type(e).__name__)
        return row.system_type, None
    finally:
        for key in ("password", "client_secret"):
            params.pop(key, None)


def run_in_sap(session, tid: str, cr: dict, conn: Any, persist_phase) -> dict:
    """Create or change the record on ``conn`` (connected). Returns {status, sap_key, sap_result, reason, export?}
    for the caller to store; never raises a connector error for a refused record (it is in the result)."""
    payload = normalise(cr["payload"])
    if cr["kind"] == "create":
        from sap.bapi_create import create

        system_type, gateway = target_gateway(session, tid, cr.get("target_system_id"))
        try:
            r = create(conn, cr["object"], payload, on_phase=persist_phase, system_type=system_type,
                       odata=gateway).as_dict()
        finally:
            if gateway is not None:
                gateway.close()
        if r["unavailable"]:
            return {"status": "approved", "sap_result": r, "reason": r["unavailable"], "delivery": "export",
                    "export": export_file(cr, r["unavailable"])}
        if r["committed"]:
            return {"status": "created", "sap_key": r["key"], "sap_result": r, "reason": r["note"]}
        return {"status": "failed", "sap_result": r, "reason": r["error"] or "SAP refused the record; see its RETURN "
                                                                            "messages"}
    from sap.bapi_writeback import plan_field, write_record

    module = MODULE_OF[cr["object"]]
    key = cr["object_key"] or ""
    plans = {f: plan_field(module, f, key) for f in payload}
    send = {f: v for f, v in payload.items() if plans[f].supported}
    export = [{"field": f, "reason": p.reason} for f, p in sorted(plans.items()) if not p.supported]
    if not send:
        reason = "No field of this change has a BAPI mapping; it goes with the export load file"
        return {"status": "approved", "sap_result": {"export": export}, "reason": reason, "delivery": "export",
                "export": export_file(cr, reason)}
    persist_phase("committing")  # a change is idempotent, but the phase is kept the same way
    r = write_record(conn, module, key, send, apply=True).as_dict()
    r["export"] = export + r.get("export", [])
    if r["committed"]:
        note = f"{len(r['export'])} field(s) were not sent and go with the export load file" if r["export"] else None
        return {"status": "created", "sap_key": key, "sap_result": r, "reason": note,
                **({"export": export_file(cr, note)} if r["export"] else {})}
    return {"status": "failed", "sap_result": r, "reason": r["error"] or "SAP refused the change; see its RETURN "
                                                                         "messages"}


# ── governance at entry: defaults and the per-field history ──────────────────

OPEN = ("draft", "submitted", "in_approval", "approved", "creating")


def apply_defaults(session, tid: str, obj: str, payload: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """The payload with the tenant's defaults in every field it leaves empty (absent or blank), and those fields."""
    rows = session.execute(text("SELECT field, value FROM request_defaults WHERE tenant_id = CAST(:t AS uuid) "
                                "AND object = :o ORDER BY field"), {"t": tid, "o": obj}).all()
    out, filled = dict(payload), []
    for f, v in rows:
        if out.get(f) is None or str(out.get(f)).strip() == "":
            out[f] = v
            filled.append(f)
    return out, filled


def apply_derivations(session, tid: str, obj: str, payload: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """The payload with the tenant's derivation rules applied, in the order they were made, each seeing what the ones
    before it set: when ``when_field`` holds one of ``when_values``, ``target_field`` is set to the constant, or to the
    value of ``source_field`` (skipped when that is empty). Returns
    it and the fields a rule set to a value other than the one they had."""
    rows = session.execute(text(
        "SELECT when_field, when_values, target_field, value, source_field FROM request_derivations WHERE tenant_id = CAST(:t AS uuid) "
        "AND object = :o ORDER BY created_at, id"), {"t": tid, "o": obj}).all()
    out, derived = dict(payload), []
    for wf, vals, tf, v, sf in rows:
        cur = out.get(wf)
        if cur is None or str(cur).strip() not in [str(x) for x in vals]:
            continue
        if sf is not None:
            v = out.get(sf)
            if v is None or str(v).strip() == "":
                continue
            v = str(v)
        if str(out.get(tf)) != v:
            out[tf] = v
            if tf not in derived:
                derived.append(tf)
    return out, derived


def critical_set(session, tid: str) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for o, f in session.execute(text("SELECT object, field FROM request_critical_fields "
                                     "WHERE tenant_id = CAST(:t AS uuid)"), {"t": tid}):
        out.setdefault(o, set()).add(f)
    return out


def critical_hits(cr: dict, crit: dict[str, set[str]]) -> list[str]:
    """The critical fields (of the tenant's list for the request's object) the proposal touches, sorted."""
    return sorted(set(normalise(cr.get("payload") or {})) & crit.get(cr["object"], set()))


def record_changes(session, tid: str, cr_id: str, old: dict[str, Any], new: dict[str, Any], actor_id: Optional[str],
                   actor_label: Optional[str], defaulted: tuple[str, ...] | list[str] = (),
                   derived: tuple[str, ...] | list[str] = ()) -> int:
    """One row per field that differs between two payloads (old and new value kept here, never in workflow_events)."""
    n = 0
    for f in sorted(set(old) | set(new)):
        o, v = old.get(f), new.get(f)
        if str(o) == str(v) and (f in old) == (f in new):
            continue
        action = "derived" if f in derived else "defaulted" if f in defaulted else "set" if f not in old else "removed" if f not in new else "changed"
        session.execute(text(
            "INSERT INTO change_request_field_changes (tenant_id, request_id, field, action, old_value, new_value, "
            "actor_id, actor_label) VALUES (CAST(:t AS uuid), CAST(:r AS uuid), :f, :a, :o, :n, CAST(:u AS uuid), :l)"),
            {"t": tid, "r": cr_id, "f": f, "a": action, "o": None if o is None else str(o)[:500],
             "n": None if v is None else str(v)[:500], "u": actor_id, "l": actor_label})
        n += 1
    return n


# ── mass change: one request, the same fields on many records ────────────────

MASS_DOMAIN = {"material": "material_master", "customer": "sd_customer_master", "vendor": "accounts_payable",
               "business_partner": "business_partner"}
MASS_TEXT = {"material": "MAKT.MAKTX", "customer": "KNA1.NAME1", "vendor": "LFA1.NAME1",
             "business_partner": "BUT000.NAME_ORG1"}


def mass_preview(session, tid: str, obj: str, payload: dict[str, Any], keys: list[str]) -> dict:
    """Per record and field the value now (from Meridian's golden records, null where Meridian holds none) and the
    value after, with the record's description: {counts, rows}. One row per key and field, in key order. Reads
    Meridian only, never SAP."""
    from sap.bapi_writeback import parse_key

    kf, new = KEY_FIELD[obj][1], normalise(payload)

    def forms(k: str) -> list[str]:  # the key as written, and with the number padded as SAP stores it
        v = parse_key(k).get(kf, "")
        return [k, f"{kf}={v.zfill(18) if obj == 'material' and v.isdigit() else v}"]

    flat = sorted({c for k in keys for c in forms(k)})
    golden: dict[str, dict] = {}
    for i in range(0, len(flat), 2000):
        for key, g in session.execute(text(
                "SELECT sap_object_key, golden_fields FROM master_records WHERE tenant_id = CAST(:t AS uuid) "
                "AND domain = :d AND merged_into IS NULL AND sap_object_key = ANY(:k)"),
                {"t": tid, "d": MASS_DOMAIN[obj], "k": flat[i:i + 2000]}):
            golden[key] = g or {}

    def get(g: dict, f: str) -> Any:
        return g.get(f, g.get(f.split(".")[-1]))

    rows: list[dict] = []
    found = changing = 0
    for k in keys:
        g = next((golden[c] for c in forms(k) if c in golden), None)
        found += g is not None
        hit = False
        for f, v in sorted(new.items()):
            before = None if g is None else get(g, f)
            same = before is not None and str(before) == str(v)
            hit = hit or not same
            rows.append({"record_key": k, "field": f, "before": None if before is None else str(before),
                         "after": str(v), "unchanged": same, "known": g is not None,
                         "text": None if g is None else (get(g, MASS_TEXT[obj]) or None)})
        changing += hit
    return {"counts": {"records": len(keys), "found": found, "missing": len(keys) - found, "changing": changing,
                       "unchanged": len(keys) - changing, "fields": len(new)}, "rows": rows}


def record_mass_changes(session, tid: str, cr: dict, actor_id: Optional[str], actor_label: Optional[str]) -> int:
    """On approval: one change_request_field_changes row per record and field that changes (old value null where
    Meridian holds none). Returns the number of records that change."""
    pv = mass_preview(session, tid, cr["object"], cr["payload"], cr.get("record_keys") or [])
    todo = [{"t": tid, "r": cr["id"], "k": x["record_key"], "f": x["field"],
             "a": "changed" if x["before"] is not None else "set", "o": x["before"], "n": x["after"][:500],
             "u": actor_id, "l": actor_label} for x in pv["rows"] if not x["unchanged"]]
    if todo:
        session.execute(text(
            "INSERT INTO change_request_field_changes (tenant_id, request_id, record_key, field, action, old_value, "
            "new_value, actor_id, actor_label) VALUES (CAST(:t AS uuid), CAST(:r AS uuid), :k, :f, :a, :o, :n, "
            "CAST(:u AS uuid), :l)"), todo)
    return pv["counts"]["changing"]
