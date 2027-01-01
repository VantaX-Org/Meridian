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


CALLS = {"initiateOnboardingForUser": onboarding_call}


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
