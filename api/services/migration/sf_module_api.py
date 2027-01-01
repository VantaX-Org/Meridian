"""Sets that load through a SuccessFactors function import, not /upsert (slice L10b), and the Recruiting no-null rule
(slice L10a). SAP SuccessFactors API Reference Guide (OData V2), 2H 2026 ([G], scratchpad dl/odata.txt):

- **Onboarding.** ONB2Process takes insert, upsert and delete, but SAP does not recommend them: "If you use the
  Insert, Update, and Delete operations for ONB2Process, the Onboarding Process for the new hire will not get
  initiated" (p.2501-2502). The function import ``initiateOnboardingForUser`` starts it and creates ONB2Process
  (p.2527). It is a POST with the parameters as payload (p.2527); ``userId``, ``atsApplicationId`` and ``startDate``
  are mandatory (p.2528); it answers the new processId (p.2529). PerPerson, EmpJob and EmpEmployment must be in
  first (p.2527): the move's waves load them earlier. Error codes, p.2529: a user who is not an external onboarding
  user (NOT_ONB_EXTERNAL_USER), missing EC data, and OPEN_ONBOARDING_PROCESS_EXISTS, which a re-run meets for a
  process an earlier run started, so that one counts as done.
- **Which processes start.** ``processType`` tells onboarding from offboarding and ``processStatus`` is not
  started, open, completed or canceled (p.2502; codes as SF answers them, OPEN and ONBOARDING in the sample on
  p.2504). Only an onboarding still to run (OPEN, NOT_STARTED) is started; a finished or cancelled one is history
  and goes to the archive file with the step's rows. No SAP API that starts an offboarding process was found in [G]
  (6.7.9.3 lists createOnboardee, initiateOnboardingForUser and updateFromExternalHrisONB only): an offboarding row
  goes to the archive file, a written gap.
- **Parameters.** ``userId`` is ONB2Process.user, ``startDate`` its targetDate ("Candidate target hiring date",
  p.2502), ``atsApplicationId`` the process trigger's atsApplicationId (ONB2ProcessTrigger, reached through
  ONB2Process.processTriggerNav) or a template's ``atsApplicationId`` column.
- **Permission groups (slice L10f).** A DynamicGroup upsert replaces or creates a group from a fully expanded
  definition; without groupID it creates one (p.357, p.365). Query cannot expand the definition (p.357, p.359), so
  a flat DynamicGroup row holds no members. Meridian sends only what the guide's create sample sends (p.365-367):
  groupName, groupType (permission or ectworkflow, mandatory, p.357-358) and one include pool whose filter on
  ``std_username`` lists each member with the operator ``eq``. userType is never sent (p.358: the API cannot set it),
  nor groupID (system key). A group with no member is never sent: an empty include pool is not a definition, and
  Meridian never sends a group whose criteria could reach everyone. "Users aren't validated in API calls" (p.365):
  the members are checked against the move's users before the load. A group the target already holds under the same
  name is left as it is (create only).
- **Recruiting no nulls.** "The current design of the Recruiting OData APIs doesn't allow you to update any
  property with a null value" (Candidate p.2955, JobOffer p.2993, JobReqFwdCandidates p.2923, question responses
  p.2929, background checks p.2931): a blank is never sent to a Recruiting set (``no_nulls``).
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Optional

ONBOARDING = "ONBOARDING"  # ONB2Process.processType, [G] p.2502, p.2504
START_STATUSES = ("OPEN", "NOT_STARTED")  # ONB2Process.processStatus still to run, [G] p.2502, p.2504
ATS_PARAM = "atsApplicationId"
ATS_SOURCES = ("processTriggerNav.atsApplicationId", ATS_PARAM)  # the extract's navigation column, a template column
ALREADY_OPEN = "OPEN_ONBOARDING_PROCESS_EXISTS"  # [G] p.2529
_MS_DATE = re.compile(r"/Date\((-?\d+)")


def _iso(v: Any) -> str:
    """A date as the function's sample sends it, ``2019-08-29T00:00:00`` ([G] p.2528)."""
    m = _MS_DATE.match(str(v))
    if m:
        return datetime.fromtimestamp(int(m.group(1)) / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    return str(v)[:10] + "T00:00:00" if re.match(r"^\d{4}-\d{2}-\d{2}", str(v)) else str(v)


def onboarding_call(rec: dict) -> tuple[Optional[dict], str, str]:
    """(payload, kind, why) of one ONB2Process record: kind ``call`` with the initiateOnboardingForUser payload,
    ``archive`` (offboarding, or a finished process) or ``error`` (a mandatory parameter is blank)."""
    ptype = str(rec.get("processType") or ONBOARDING).upper()
    if ptype != ONBOARDING:
        return None, "archive", (f"processType {ptype}: no SAP API starts an offboarding process (API guide 6.7.9.3); "
                                 "archived")
    status = str(rec.get("processStatus") or "").upper()
    if status and status not in START_STATUSES:
        return None, "archive", f"processStatus {status}: a finished onboarding is history, archived, not restarted"
    ats = next((rec[k] for k in ATS_SOURCES if rec.get(k) not in (None, "")), None)
    params = {"userId": rec.get("user"), ATS_PARAM: ats, "startDate": rec.get("targetDate")}
    missing = [k for k, v in params.items() if v in (None, "")]
    if missing:
        return None, "error", (f"initiateOnboardingForUser needs {', '.join(missing)} (API guide p.2528); "
                               "fill it in the template")
    return {**params, "startDate": _iso(params["startDate"])}, "call", ""


GROUP_TYPES = ("permission", "ectworkflow")  # [G] p.358
MEMBERS = "std_username"  # the DGField of the guide's create sample, [G] p.367; std_ prefix for standard elements, p.392
_SPLIT = re.compile(r"[\s,;]+")


def members(rec: dict) -> list[str]:
    """The user names of a group record's ``std_username`` cell (a list, or text split on commas, semicolons or
    white space), in order, without repeats."""
    v = rec.get(MEMBERS)
    items = v if isinstance(v, (list, tuple)) else _SPLIT.split(str(v or ""))
    return list(dict.fromkeys(str(x).strip() for x in items if str(x).strip()))


def _node(uri: str, **kw: Any) -> dict:
    return {"__metadata": {"uri": uri}, **kw}


def group_call(rec: dict) -> tuple[Optional[dict], str, str]:
    """(payload, kind, why) of one DynamicGroup record: kind ``call`` with the upsert payload of a new group, exactly
    the shape of SAP's create sample ([G] p.365-367), ``archive`` (no members: nothing Meridian may send) or ``error``
    (no name, or a group type the API does not take)."""
    name = str(rec.get("groupName") or "").strip()
    gtype = str(rec.get("groupType") or "").strip()
    users = members(rec)
    if not users:
        return None, "archive", (f"no members ({MEMBERS}): the definition of a group cannot be read with a query "
                                 "(API guide p.357) and a group without an include filter is never sent; archived")
    if not name:
        return None, "error", "groupName is blank: the group cannot be named or matched in the target"
    if gtype not in GROUP_TYPES:
        return None, "error", (f"groupType {gtype or 'blank'}: an upsert needs permission or ectworkflow "
                               "(API guide p.357-358)")
    exprs = [_node("DGExpression", operator=_node("DGFieldOperator", token="eq"),
                   values=[_node("DGFieldValue", fieldValue=u)]) for u in users]
    field = _node("DGField", name=MEMBERS, allowedOperators=_node("DGFieldOperator", token="eq"))
    pool = _node("DGPeoplePool", filters=[_node("DGFilter", expressions=exprs, field=field)])
    return _node("DynamicGroup", groupName=name, groupType=gtype, dgIncludePools=[pool]), "call", ""


def member_issues(records: list[tuple[str, dict]], users: set[str]) -> list[dict]:
    """A ``warning`` per group naming a member who is not a user name of the move (User.username): SF does not check
    members (API guide p.365), so a wrong name silently matches no one. None when the move holds no user names."""
    out: list[dict] = []
    for key, rec in records if users else ():
        unknown = [u for u in members(rec) if u not in users]
        if unknown:
            out.append({"entity": "DynamicGroup", "field": MEMBERS, "records": [key], "severity": "warning",
                        "reason": f"{len(unknown)} member(s) are not user names of this move: "
                                  f"{', '.join(unknown[:5])}; SuccessFactors does not check group members "
                                  "(API guide p.365), so each must already be a user in the target"})
    return out


CALLS = {"initiateOnboardingForUser": onboarding_call, "upsert": group_call}


def _held_names(connector, name: str) -> bool:
    """The target already holds a group named ``name`` (GET DynamicGroup, filter on groupName, [G] p.357)."""
    q = name.replace("'", "''")
    df = connector.read_entity_set("DynamicGroup", select=["groupID", "groupName"], filter_expr=f"groupName eq '{q}'")
    return len(df) > 0


def _upsert_group(connector, payload: dict) -> dict:
    """One group, one call (create only): a name the target holds is not sent again."""
    if _held_names(connector, payload["groupName"]):
        return {"status": "ok", "http_code": None,
                "message": "the target already holds a group of this name; it is left as it is (create only)"}
    r = connector.upsert("DynamicGroup", [payload], purge_type="incremental", chunk_size=1, strict_isolate=True)[0]
    return {**r, "message": r.get("message") or ("group created" if r["status"] == "ok" else "")}


def send(step: dict, batch: list[tuple[str, dict]], connector, dry_run: bool) -> list[dict]:
    """One status per record of a ``module_api`` step: one function call per record on a live run, the payload
    check alone on a dry run (nothing is sent). ``exported``: the record goes to the archive file."""
    fn = step["function"]
    build = CALLS[fn]
    out = []
    for key, rec in batch:
        payload, kind, why = build(rec)
        if kind == "archive":
            out.append({"key": key, "status": "exported", "http_code": None, "message": why})
        elif kind == "error":
            out.append({"key": key, "status": "failed", "http_code": None, "message": why})
        elif dry_run:
            out.append({"key": key, "status": "checked", "http_code": None, "message": f"{fn} would be called"})
        elif fn == "upsert":
            out.append({"key": key, **{k: v for k, v in _upsert_group(connector, payload or {}).items()
                                       if k in ("status", "http_code", "message")}})
            continue
        else:
            r = connector.call_function(fn, payload)
            if r["status"] != "ok" and ALREADY_OPEN in (r.get("message") or ""):
                r = {**r, "status": "ok", "message": "the target already holds an open onboarding process for this "
                                                     "user (OPEN_ONBOARDING_PROCESS_EXISTS)"}
            elif r["status"] == "ok":
                r = {**r, "message": f"{fn}: process {r.get('value') or ''} started".replace("  ", " ")}
            out.append({"key": key, "status": r["status"], "http_code": r.get("http_code"),
                        "message": r.get("message") or ""})
    return out


def issues(step: dict, records: list[tuple[str, dict]]) -> list[dict]:
    """Pre-flight issues of a ``module_api`` step: an ``error`` per record whose call lacks a mandatory parameter,
    a ``warning`` per record that goes to the archive file instead (offboarding, a finished process)."""
    out = []
    for key, rec in records:
        _, kind, why = CALLS[step["function"]](rec)
        if kind != "call":
            out.append({"entity": step["entity"], "field": None, "records": [key],
                        "severity": "error" if kind == "error" else "warning", "reason": why})
    return out


def no_nulls(payloads: list[dict]) -> list[dict]:
    """The payloads without a blank property: a Recruiting set takes no null ([G] p.2955, p.2993)."""
    return [{k: v for k, v in p.items() if v is not None and v != ""} for p in payloads]
