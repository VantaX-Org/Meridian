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
- **Succession nominations (slice L10e).** Successor, NominationTarget and NomineeHistory are Query only in V2
  (p.3088, p.3081, p.3068). The OData V4 service NominationService.svc (``/odatav4/talent/succession/
  NominationService.svc/v1/``, p.3137) creates and updates successor nominations and talent pool nominations
  (p.3136); it cannot manage nomination history (p.3136). ``upsertNomination`` is a POST (p.3137) with
  ``nominationTarget``, ``userId``, ``readiness``, ``rank``, ``note`` and ``emergencyCover`` (sample payload p.3138);
  a talent pool member adds ``isPoolNomination=true`` (p.3137). The parameter list and types (readiness Edm.Double,
  rank Edm.Int32, isPoolNomination a Boolean parameter of the action) were read from the service's own $metadata on
  a test tenant (GET only); the parameters go in the JSON body, as OData V4 sends an unbound action's parameters.
  It answers ``{"action": "add"|"update", "value": true}`` (p.3138-3139). Errors, p.3137: 400 for an empty target
  or user, an invalid readiness or rank; 404 for an unknown target or user; 501 when the nomination method is not
  MDF position-based. So only MDF positions (NominationTarget.nominationType 5) and MDF talent pools (6) are sent;
  a legacy position, role or legacy pool nomination goes to the archive file. The guide's sample does not say
  which code ``nominationTarget`` carries: Meridian sends the position code, or the pool code for a pool, as the
  extract reads them (Position__successorNav, TalentPool__successorNav: sap/sf_children link tables) or as a
  template's ``nominationTarget`` column holds them (a written gap until a live call confirms it).
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Optional

from api.services.migration.move_order import GOAL_INSERT, GOAL_OWNER, GOAL_SETS, V4_ACTIONS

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
# nominationType of NominationTarget: 5 an MDF (EC) position, 6 an MDF talent pool; the service is MDF only (p.3137)
MDF_POSITION, MDF_POOL = "5", "6"
# link tables of the extract (sap/sf_children: <Parent>__<navigation>, the parent key as <ParentType>_<key>):
# {table: (column holding the target code, is a pool)}
NOMINATION_LINKS = {"Position__successorNav": ("Position_code", False),
                    "TalentPool__successorNav": ("TalentPool_code", True)}
_TRUE = ("true", "1", "yes", "y", "x")
# the template columns of a nomination: upsertNomination's parameters, as the service's $metadata names them
NOMINATION_PARAMS = {
    "nominationTarget": "upsertNomination parameter, mandatory: the MDF position code, or the talent pool code "
                        "(API guide p.3137-3138)",
    "isPoolNomination": "true for a talent pool member, blank for a position successor (API guide p.3137)",
    "userId": "upsertNomination parameter, mandatory: the nominee's user id (API guide p.3138)",
    "readiness": "readiness, a number as the target's readiness scale holds it (API guide p.3138)",
    "rank": "rank of the nominee, a whole number (API guide p.3138)",
    "note": "note on the nomination (API guide p.3138)",
    "emergencyCover": "true when the nominee is the emergency cover (API guide p.3138)",
}


def _flag(v: Any) -> Optional[bool]:
    if v is None or v == "" or (isinstance(v, float) and v != v):
        return None
    return v if isinstance(v, bool) else str(v).strip().lower() in _TRUE


def _num(v: Any, kind: type) -> Any:
    """``v`` as ``kind`` (float readiness, int rank), None when blank; a value that is not a number raises."""
    if v is None or v == "" or (isinstance(v, float) and v != v):
        return None
    return kind(float(v)) if kind is int else kind(v)


def nomination_call(rec: dict) -> tuple[Optional[dict], str, str]:
    """(payload, kind, why) of one nomination: kind ``call`` with the upsertNomination payload, ``archive`` (not an
    MDF position or MDF pool nomination, the service answers 501) or ``error`` (a parameter is blank or not a number).
    The record is a Successor row with its target: ``nominationTarget`` (a template column) or the link table's
    ``Position_code`` / ``TalentPool_code``; ``isPoolNomination`` or ``nominationType`` 6 marks a pool."""
    ntype = str(rec.get("nominationType") or "").split(".")[0]
    pool_code = rec.get("TalentPool_code")
    target = rec.get("nominationTarget") or rec.get("Position_code") or pool_code
    pool = bool(_flag(rec.get("isPoolNomination")) or pool_code or ntype == MDF_POOL)
    if ntype and ntype not in (MDF_POSITION, MDF_POOL):
        return None, "archive", (f"nominationType {ntype}: NominationService takes MDF position and MDF talent pool "
                                 "nominations only (501, API guide p.3137); archived")
    if rec.get("LegacyPositionEntity_positionId") not in (None, ""):
        return None, "archive", "a legacy position nomination: NominationService is MDF only (501, p.3137); archived"
    user = rec.get("nomineeUserId") or rec.get("userId")
    missing = [k for k, v in (("nominationTarget", target), ("userId", user)) if v in (None, "")]
    if missing:
        return None, "error", (f"upsertNomination needs {', '.join(missing)} (400, API guide p.3137); fill it in the "
                               "template")
    try:
        readiness, rank = _num(rec.get("readiness"), float), _num(rec.get("rank"), int)
    except (TypeError, ValueError):
        return None, "error", "readiness must be a number and rank a whole number (400, API guide p.3137)"
    payload: dict[str, Any] = {"nominationTarget": str(target), "userId": str(user)}
    for k, v in (("readiness", readiness), ("rank", rank), ("note", rec.get("note")),
                 ("emergencyCover", _flag(rec.get("isEmergencyCover", rec.get("emergencyCover"))))):
        if v is not None and v != "":
            payload[k] = v
    if pool:
        payload["isPoolNomination"] = True
    return payload, "call", ""


def nomination_records(frames, id_map: Optional[dict] = None) -> list[tuple[str, dict]]:
    """(key, nomination) for each successor the extract read under an MDF position or an MDF talent pool
    (NOMINATION_LINKS), once per target and nominee: a position read with its history repeats its successors on
    every time slice, the last one wins. ``id_map`` rewrites the nominee's user id (old id -> new id)."""
    import pandas as pd

    out: dict[str, dict] = {}
    for table, (col, pool) in NOMINATION_LINKS.items():
        df = frames.frames.get(table) if frames is not None else None
        if df is None or not len(df):
            continue
        pre = table + "."
        for row in df.rename(columns=lambda c: c[len(pre):] if c.startswith(pre) else c).to_dict("records"):
            rec = {k: v for k, v in row.items() if not k.startswith("__") and not (isinstance(v, float) and pd.isna(v))}
            user = rec.get("nomineeUserId")
            if user not in (None, "") and id_map:
                rec["nomineeUserId"] = id_map.get(str(user), user)
            rec["nominationTarget"] = rec.get(col)
            if pool:
                rec["isPoolNomination"] = True
            out[f"{table}|{rec.get(col)}|{rec.get('nomineeUserId')}"] = rec
    return list(out.items())


def nomination_rows(frames) -> int:
    """How many successor rows the extract holds under an MDF position or pool (before de-duplication)."""
    return sum(len(df) for t in NOMINATION_LINKS if frames is not None and (df := frames.frames.get(t)) is not None)


CALLS = {"initiateOnboardingForUser": onboarding_call, "upsert": group_call, "upsertNomination": nomination_call}


def _build(step: dict, rec: dict) -> tuple[Optional[dict], str, str]:
    return goal_call(step, rec) if step["function"] == GOAL_INSERT else CALLS[step["function"]](rec)


def send(step: dict, batch: list[tuple[str, dict]], connector, dry_run: bool) -> list[dict]:
    """One status per record of a ``module_api`` step: one function call per record on a live run, the payload
    check alone on a dry run (nothing is sent). ``exported``: the record goes to the archive file."""
    fn = step["function"]
    out = []
    for key, rec in batch:
        payload, kind, why = _build(step, rec)
        if kind == "archive":
            out.append({"key": key, "status": "exported", "http_code": None, "message": why})
        elif kind == "error":
            out.append({"key": key, "status": "failed", "http_code": None, "message": why})
        elif dry_run:
            out.append({"key": key, "status": "checked", "http_code": None, "message": f"{fn} would be called"})
        elif fn == GOAL_INSERT:
            out.append({"key": key, **_insert_goal(connector, step, rec, payload or {})})
        elif fn == "upsert":
            out.append({"key": key, **{k: v for k, v in _upsert_group(connector, payload or {}).items()
                                       if k in ("status", "http_code", "message")}})
            continue
        elif fn in V4_ACTIONS:  # an OData V4 action (NominationService): the answer says add or update
            r = connector.call_action(V4_ACTIONS[fn], fn, payload)
            if r["status"] == "ok" and r.get("value") is False:
                r = {**r, "status": "failed", "message": f"{fn} answered false"}
            elif r["status"] == "ok":
                r = {**r, "message": f"{fn}: {r.get('action') or 'done'}"}
            out.append({"key": key, "status": r["status"], "http_code": r.get("http_code"),
                        "message": r.get("message") or ""})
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
        _, kind, why = _build(step, rec)
        if kind != "call":
            out.append({"entity": step["entity"], "field": None, "records": [key],
                        "severity": "error" if kind == "error" else "warning", "reason": why})
    return out


def no_nulls(payloads: list[dict]) -> list[dict]:
    """The payloads without a blank property: a Recruiting set takes no null ([G] p.2955, p.2993)."""
    return [{k: v for k, v in p.items() if v is not None and v != ""} for p in payloads]


# Goals (slice L10e). Goal_<plan> and GoalMilestone_<plan> take Query, Insert, Merge, Replace, Upsert and Delete, with
# no $batch ([G] p.2735, p.2742); DevGoal_<plan> takes Query, Insert, Replace, Merge, Upsert and Delete (p.3044). A
# goal's ``name`` is "the only field that needs to be defined" (p.2736). SF numbers a new goal itself (the insert
# answers its id, p.2740, p.3046) and a milestone points at its goal by ``objId`` (p.2743-2744).
def _milestone(step: dict) -> bool:
    return step["entity"] != step.get("goal_set", step["entity"])


def goal_call(step: dict, rec: dict) -> tuple[Optional[dict], str, str]:
    """(payload, kind, why) of one goal or milestone insert (move_order.goal_insert): the record without its id,
    which SF numbers itself ([G] p.2740, p.2744). A goal needs a name (p.2736) and its owner (userId, p.2740); a
    milestone needs the id of its goal (objId, p.2744), rewritten when it is sent."""
    payload = {k: v for k, v in rec.items() if k != "id" and v is not None and v != ""}
    if _milestone(step):
        if payload.get("objId") in (None, ""):
            return None, "error", "a milestone needs objId, the id of its goal (API guide p.2743-2744)"
        return payload, "call", ""
    missing = [k for k in ("name", "userId") if payload.get(k) in (None, "")]
    if missing:
        return None, "error", (f"a goal insert needs {' and '.join(missing)}: name is the one field SAP requires "
                               "(API guide p.2736) and userId is the goal's owner (p.2740)")
    return payload, "call", ""


def _held_goal(connector, entity: str, payload: dict) -> Optional[str]:
    """The id of a goal of the same owner and name the target already holds (GET, $filter on userId and name)."""
    q = {k: str(payload[k]).replace("'", "''") for k in ("userId", "name")}
    df = connector.read_entity_set(entity, select=["id"], filter_expr=f"userId eq '{q['userId']}' and name eq '{q['name']}'")
    return str(df["id"].iloc[0]) if len(df) and "id" in df else None


def _insert_goal(connector, step: dict, rec: dict, payload: dict) -> dict:
    """One Insert (connector.insert, [G] p.2739-2740, p.2743-2744). The new ids of a run's goals are kept on the
    connector ({(goal set, source id): target id}), so a milestone's objId is sent as its goal's new id. A goal of the
    same owner and name the target holds is not inserted again: its id is kept for its milestones.
    ponytail: the id map lives for one run; a resumed run whose goal batches were checkpointed fails their milestones
    (named per record). Persist the map with the checkpoints if resumes across runs matter."""
    ids = vars(connector).setdefault("goal_ids", {})
    ent, goals = step["entity"], step.get("goal_set", step["entity"])
    if _milestone(step):
        new = ids.get((goals, str(payload["objId"])))
        if new is None:
            return {"status": "failed", "http_code": None,
                    "message": f"objId {payload['objId']}: its goal was not inserted in this run ({goals}), so its new "
                               "id is not known; load the goals first"}
        payload = {**payload, "objId": new}
    else:
        held = _held_goal(connector, ent, payload)
        if held is not None:
            ids[(goals, str(rec.get("id")))] = held
            return {"status": "ok", "http_code": None,
                    "message": f"the target already holds a goal of this owner and name (id {held}); not inserted again"}
    r = connector.insert(ent, payload)
    if r["status"] == "ok" and not _milestone(step):
        ids[(goals, str(rec.get("id")))] = r.get("value")
    return {"status": r["status"], "http_code": r.get("http_code"),
            "message": r.get("message") or f"inserted as id {r.get('value')}"}


def goal_issues(step: dict, records: list[tuple[str, dict]], cat: Optional[dict]) -> list[dict]:
    """Pre-flight issues of a goal upsert step: an ``error`` per goal without a name (p.2736), and one ``warning``
    when the destination's $metadata marks the goal owner not upsertable on the set, so /upsert cannot set it and a
    goal new to the target would have no owner: SAP creates goals by Insert (p.2739-2740), not built (gap)."""
    from api.services.migration.move_order import _match

    ent = step["entity"]
    if not _match(ent, GOAL_SETS):
        return []
    out = [{"entity": ent, "field": "name", "records": [k], "severity": "error",
            "reason": "a goal needs a name, the one field SAP requires (API guide p.2736)"}
           for k, r in records if r.get("name") in (None, "")]
    s = (cat or {}).get("sets", {}).get(ent)
    props = ((cat or {}).get("types", {}).get(s["type"]) or {}).get("properties", {}) if s else {}
    fixed = [p for p in GOAL_OWNER if p in props and not props[p].get("upsertable", True)]
    if fixed and records and step.get("method") != "module_api":  # a goal insert sets the owner (move_order)
        out.append({"entity": ent, "field": ", ".join(fixed), "records": [], "severity": "warning",
                    "reason": f"the target takes no {' or '.join(fixed)} on {ent} by upsert: a goal it does not hold yet "
                              "would load without its owner. SAP creates a goal by Insert, which answers the new id "
                              "(API guide p.2739-2740), which Meridian uses when the destination marks the owner creatable"})
    return out
