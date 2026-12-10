"""Per-record context snapshot: the classification codes a flagged record carried.

checks/self_tune.py can only propose an exclusion on a column whose value it knows
for each reviewed issue. The record key gives it the key parts (WERKS, BUKRS); this
snapshot gives it the low-cardinality codes around the record (material type,
account group, employee class) so a false-positive cluster on MARA.MTART=DIEN can be
excluded too.

What is kept is deliberately narrow. Codes only, never free text, names, amounts,
dates, IDs or personal data:

* ``CODES`` lists, per module, classification code columns that the module's own
  shipped rules already read (tests/test_record_context.py proves each one against
  the YAML). Nothing here is a new SAP field.
* A rule's own ``applies_when`` / ``field`` / ``fields`` columns are kept only when
  they are one of these known code columns, so an amount or text field the rule
  checks never lands in the snapshot.
* ``checks.profiling.is_sensitive`` drops anything on an HR/personal table or with a
  personal field name, whatever the list says.
* At most ``MAX_FIELDS`` columns and ``MAX_CHARS`` characters per value.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Iterable

import pandas as pd

MAX_FIELDS = 8
MAX_CHARS = 40

# Module -> classification code columns used by that module's shipped rules.
# SuccessFactors: organisational codes only; gender, nationality, address/bank
# country, pay grade, event reason, absence type and assessments are left out.
CODES: dict[str, tuple[str, ...]] = {
    "material_master": ("MARA.MTART", "MARA.MATKL", "MARA.MBRSH", "MARA.SPART", "MARC.BESKZ",
                        "MARC.DISMM", "MBEW.VPRSV", "MARA.MSTAE"),
    "sd_customer_master": ("KNA1.KTOKD", "KNA1.LAND1", "KNVV.KDGRP", "KNVV.VTWEG", "KNVV.SPART",
                           "KNVP.PARVW"),
    "accounts_payable": ("LFA1.KTOKK", "LFA1.LAND1", "LFB1.AKONT", "LFB1.ZWELS", "BSIK.UMSKZ"),
    "accounts_receivable": ("KNA1.KTOKD", "KNA1.LAND1", "KNB1.AKONT", "BSID.UMSKZ"),
    "business_partner": ("BUT000.TYPE", "BUT000.BU_GROUP", "BUT100.RLTYP"),
    "fi_gl": ("BKPF.BSTAT", "BSEG.KOART", "BKPF.AWTYP", "CSKB.KATYP", "SKB1.MITKZ"),
    "controlling": ("AUFK.AUTYP", "CSKB.KATYP", "CSLA.LATYP"),
    "mm_purchasing": ("EKKO.BSTYP", "EKPO.PSTYP", "EKPO.KNTTP", "EKBE.VGABE"),
    "sd_sales_orders": ("VBAK.VBTYP", "VBAP.PSTYV", "KONH.KAPPL", "VBPA.PARVW"),
    "production_planning": ("PLPO.PLNTY", "CRHD.OBJTY", "STPO.POSTP", "STKO.STLTY", "MARC.BESKZ",
                            "MARC.SOBSL"),
    "plant_maintenance": ("PLPO.PLNTY", "QMEL.QMART", "STPO.STLTY", "MPLA.STRAT"),
    "quality_management": ("QMEL.QMART", "PLMK.PLNTY", "PLKO.PLNTY", "QALS.ART"),
    "asset_accounting": ("ANLB.AFASL", "ANLA.ANLKL", "ANKB.AFASL"),
    "project_system": ("AUFK.AUTYP", "COBRB.KONTY"),
    "hcm": ("HRP1000.OTYPE", "HRP1000.ISTAT", "HRP1000.PLVAR", "HRP1001.RELAT"),
    "interface_health": ("EDIDC.DIRECT", "EDIDC.STATUS", "EDIDC.MESTYP"),
    "cross_system_integration": ("XSYS.OBJECT_TYPE",),
    # EMPEMPLOYMENT is a sensitive table (checks.profiling), so its codes are read from EMPJOBHIST.
    "employee_central": ("EMPJOBHIST.COUNTRY_OF_COMPANY", "FOCOMPANY.COUNTRY", "FO_LEGAL_ENTITY_LOCAL.COUNTRY",
                         "EMPJOBHIST.STATUS", "EMPJOBHIST.COMPANY", "EMPJOBHIST.EMPLOYEE_CLASS",
                         "EMPJOBHIST.EMPLOYMENT_TYPE", "POSITION.EFFECTIVE_STATUS"),
    "compensation": ("COMPINFO.PAY_SCALE_AREA", "COMPINFO.PAY_COMPONENT_TYPE", "COMPINFO.PAY_TYPE", "COMPINFO.PAY_SCALE_TYPE",
                     "COMPINFO.COMP_FREQUENCY"),
    "learning_management": ("LEARNINGASSIGNMENT.STATUS", "LEARNINGASSIGNMENT.ITEM_TYPE",
                            "LEARNINGASSIGNMENT.REQUIRED"),
    "performance_goals": ("PMREVIEWRESULT.FORM_STATUS", "GOALPLAN.GOAL_STATUS"),
    "recruiting_onboarding": ("JOBREQUISITION.STATUS",),
    "time_attendance": ("TIMESHEET.APPROVAL_STATUS", "TIMESHEET.TIME_ACCOUNT_TYPE"),
    "ariba_contracts": ("ARIBA_CONTRACT.STATUS",),
    "concur_expense": ("CONCUR_REPORT.APPROVAL_STATUS_CODE",),
    "fleet_management": ("FLEET.FLEET_CAT",),
    "transport_management": ("VTTK.STTRG",),
    "mdg_master_data": ("USMD120C.USMD_CREQ_STATUS",),
}
_ALL = frozenset(c for cols in CODES.values() for c in cols)


def _allowed(column: str) -> bool:
    from checks.profiling import is_sensitive  # profiling imports checks.base
    table, _, field = column.rpartition(".")
    return column in _ALL and not is_sensitive(table, field)


# --- Active / inactive state of a flagged record ----------------------------------------------
# The record's lifecycle flags travel with its codes, so every exception sheet can say whether the
# record is still in use. The flags are the SAP-standard ones sap/dictionaries/populations.yaml
# already names (deletion flag, asset deactivation, voided or superseded result, lock), plus the
# vendor and customer block fields the shipped accounts payable and receivable rules read.
# A one-time account or customer equipment is a kind of record, not a state, so it is not here.
_STATE_OF_EXCLUSION = {"deleted": "Inactive", "deactivated": "Inactive", "inactive": "Inactive",
                       "voided": "Inactive", "superseded": "Inactive", "rejected": "Inactive",
                       "locked": "Locked"}
# State fields beyond the population flags: (field, label, values that mean set or None for any
# non-blank value, state). SAP block fields block on any value (AUFSD, LIFSD, FAKSD hold a block
# reason code). A material status (MSTAE, MMSTA, VMSTA) restricts what may be done with the material
# as its T141 / TVMS entry defines, so it reads "Restricted", not blocked. SuccessFactors foundation
# objects, positions and user accounts carry an A / I effective status.
_SF_INACTIVE = ("I", "INACTIVE", "F")
STATE_FIELDS: dict[str, tuple[tuple[str, str, tuple[str, ...] | None, str], ...]] = {
    "LFA1": (("SPERR", "posting block", None, "Blocked"), ("SPERM", "purchasing block", None, "Blocked"),
             ("SPERQ", "quality block", None, "Blocked")),
    "LFB1": (("SPERR", "posting block in the company code", None, "Blocked"),
             ("ZAHLS", "payment block in the company code", None, "Blocked")),
    "LFM1": (("SPERM", "purchasing block in the purchasing organisation", None, "Blocked"),),
    "KNA1": (("SPERR", "posting block", None, "Blocked"), ("AUFSD", "sales order block", None, "Blocked"),
             ("LIFSD", "delivery block", None, "Blocked"), ("FAKSD", "billing block", None, "Blocked"),
             ("CASSD", "sales support block", None, "Blocked")),
    "KNB1": (("SPERR", "posting block in the company code", None, "Blocked"),
             ("ZAHLS", "payment block in the company code", None, "Blocked")),
    "KNVV": (("AUFSD", "sales order block in the sales area", None, "Blocked"),
             ("LIFSD", "delivery block in the sales area", None, "Blocked"),
             ("FAKSD", "billing block in the sales area", None, "Blocked"),
             ("CASSD", "sales support block in the sales area", None, "Blocked")),
    "MARA": (("MSTAE", "cross-plant material status (T141)", None, "Restricted"),
             ("MSTAV", "cross-distribution-chain status (TVMS)", None, "Restricted")),
    "MARC": (("MMSTA", "plant-specific material status (T141)", None, "Restricted"),),
    "MVKE": (("VMSTA", "distribution-chain status (TVMS)", None, "Restricted"),),
    **{t: (("EFFECTIVE_STATUS", "effective status inactive", _SF_INACTIVE, "Inactive"),)
       for t in ("POSITION", "FOJOBFUNCTION", "FOPAYGROUP")},
    **{t: (("STATUS", "status inactive", _SF_INACTIVE, "Inactive"),)
       for t in ("FOCOMPANY", "FODEPARTMENT", "FODIVISION", "FOBUSINESSUNIT", "FOCOSTCENTER", "FOLOCATION",
                 "FOJOBCODE", "FOEVENTREASON", "FOGEOZONE", "FOPAYGRADE", "FOPAYCOMPONENT", "FOPAYCOMPONENTGROUP",
                 "FOPAYRANGE", "FO_LEGAL_ENTITY_LOCAL", "FO_JOB_CLASS_LOCAL", "USERACCOUNT")},
}
# Most severe first: the state a record with several set flags reads as.
STATES = ("Inactive", "Locked", "Blocked", "Restricted")


@lru_cache(maxsize=1)
def status_flags() -> dict[str, tuple[tuple[str, ...] | None, str, str]]:
    """TABLE.FIELD -> (values that mean set, or None for any non-blank value; label; state)."""
    from checks.population import policy
    out: dict[str, tuple[tuple[str, ...] | None, str, str]] = {}
    for xs in policy().values():
        for x in xs:
            state = _STATE_OF_EXCLUSION.get(x.get("id", ""))
            if state and not x.get("in_table") and not x.get("fields"):
                out.setdefault(x["field"], (tuple(str(v) for v in x["values"]) if x.get("values") else None,
                                            str(x.get("label") or x["id"]), state))
    for table, fields in STATE_FIELDS.items():
        for f, label, values, st in fields:
            out.setdefault(f"{table}.{f}", (values, label, st))
    return out


def status_columns(tables) -> list[str]:
    """State flag columns to read with a rule evaluated at ``tables``: the population flags of those
    tables (including the header flag a line inherits, LFA1.LOEVM on LFB1) and their block fields."""
    from checks.population import policy
    from checks.profiling import is_sensitive
    flags = status_flags()
    cols = [x["field"] for t in tables for x in policy().get(t, []) if x["field"] in flags]
    cols += [f"{t}.{f}" for t in tables for f, *_ in STATE_FIELDS.get(t, ())]
    return [c for c in dict.fromkeys(cols) if not is_sensitive(*c.split(".", 1))]


def columns(rule: dict) -> list[str]:
    """Context columns of a rule, before checking what the frame holds: the rule's own
    code columns first, then its module's, capped later at MAX_FIELDS."""
    refs = [*(rule.get("applies_when") or {}), *([rule["field"]] if rule.get("field") else []),
            *(rule.get("fields") or [])]
    return [c for c in dict.fromkeys([*refs, *CODES.get(rule.get("module") or "", ())])
            if isinstance(c, str) and _allowed(c)]


def snapshot(failing_df: pd.DataFrame, rule: dict) -> list[dict]:
    """{column: code} per failing row, parallel to the failing keys; blanks left out, except a
    state flag (status_flags), whose blank is the evidence that the record is active."""
    cols = [c for c in columns(rule) if c in failing_df.columns][:MAX_FIELDS]
    # only the rule's own tables' flags (run_rule sets _status_tables): an eager frame holds every
    # joined table, a lazy one only these, and both must keep the same context
    tables = rule.get("_status_tables")
    allowed = set(status_columns(tables)) if tables is not None else set(status_flags())
    flags = [c for c in status_flags() if c in allowed and c in failing_df.columns and c not in cols]
    if not cols and not flags:
        return [{} for _ in range(len(failing_df))]
    vals = failing_df[cols + flags].astype("string").fillna("")
    for c in cols + flags:
        vals[c] = vals[c].str.strip().str.slice(0, MAX_CHARS)
    keep = set(flags)
    rows = zip(*(vals[c].tolist() for c in cols + flags))  # per column, not to_dict("records"): see base.failing_values
    return [{c: v for c, v in zip(cols + flags, row) if v or c in keep} for row in rows]


# --- Country and employee status of a flagged record -------------------------------------------
# Every exception workbook shows the record's country and, for a SuccessFactors employee, the
# employee's current status. resolve() is the one place both are read from a stored context.
#
# The snapshot above only holds the codes of the rule's own joined frame, so a rule on, say,
# PERPERSONAL never carries EmpJob's company country or status. enrich() adds the employee's
# latest EmpJob row (EMPJOBHIST, by START_DATE then SEQ_NUMBER) under "employee." keys: derived
# values, not SAP fields, and never read by self_tune (they are no rule's context column).

# Labels of the SuccessFactors employee-status picklist (EmpJob.emplStatus, decoded to its
# external code at extraction). A, U, P, S, T: SAP SuccessFactors standard picklist (the codes
# api/services/migration/instance_move.py treats as active / terminated); I and R as the shipped
# employee_central rules label them. Any other code shows as its code alone, with no label.
EMPLOYEE_STATUS = {"A": "Active", "U": "Unpaid leave", "P": "Paid leave", "S": "Suspended", "T": "Terminated",
                   "R": "Retired", "I": "Inactive (leave)"}

# Context columns that hold the record's own country, most specific first.
COUNTRY_FIELDS = ("COUNTRY", "LAND1", "COUNTRY_OF_COMPANY")
# Key fields that name a SuccessFactors employee in a record key (checks.base.record_keys).
_USER_KEYS = ("USERID", "USER_ID")
_PERSON_KEYS = ("PERSON_ID", "PERSON_ID_EXTERNAL")


def _col(frames, table: str, field: str):
    """One column of an extracted table as stripped strings, or None when the run lacks it.
    Reads only that column: a lazy frame decodes on access."""
    df = (getattr(frames, "frames", frames) or {}).get(table)
    col = f"{table}.{field}"
    if df is None or col not in df.columns:
        return None
    return df[col].astype("string").fillna("").str.strip()


# SuccessFactors tables employee_index reads: extracted with any SF object, so every flagged
# record carries its employee's country, currency and status whatever the rule reads.
SF_CONTEXT_TABLES = ("EMPJOBHIST", "EMPEMPLOYMENT", "FOCOMPANY", "FOLOCATION")


def employee_index(frames, as_of=None) -> dict[str, dict[str, str]]:
    """USERID -> {"employee.status", "employee.country", "employee.country_source",
    "employee.currency", "employee.currency_source"} from the
    employee's latest EmpJob row. Country: EmpJob countryOfCompany, else the company's FOCompany
    country, else the FOCompany country of the location's legal entity. Nothing is defaulted: a
    code the extract does not hold is left out. Empty when the run has no EmpJob. An employee whose
    every EmpJob row starts after ``as_of`` (the snapshot date, default now) is a hire not yet started:
    flagged "employee.not_started" and never active (inactive_employee)."""
    users = _col(frames, "EMPJOBHIST", "USERID")
    if users is None or not len(users):
        return {}
    d = pd.DataFrame({"u": users.to_numpy()})
    for f in ("START_DATE", "SEQ_NUMBER", "STATUS", "COUNTRY_OF_COMPANY", "COMPANY", "LOCATION"):
        s = _col(frames, "EMPJOBHIST", f)
        d[f] = s.to_numpy() if s is not None else ""
    d["_d"] = pd.to_datetime(d["START_DATE"].where(d["START_DATE"] != ""), errors="coerce", utc=True)
    d["_s"] = pd.to_numeric(d["SEQ_NUMBER"].where(d["SEQ_NUMBER"] != ""), errors="coerce")
    # Today's row, not the last one: a future-dated termination or transfer is not yet in effect. An
    # employee with only future rows (a hire not yet started) keeps their first future row.
    d = d[d["u"] != ""].sort_values(["_d", "_s"], kind="stable", na_position="first")
    # A termination row often carries no company or country: keep the employee's last known one.
    for f in ("COUNTRY_OF_COMPANY", "COMPANY", "LOCATION"):
        d[f] = d[f].replace("", pd.NA).groupby(d["u"]).ffill().fillna("")
    now = pd.Timestamp.now(tz="UTC") if as_of is None else pd.Timestamp(as_of)
    now = now.tz_localize("UTC") if now.tzinfo is None else now
    current = d[~(d["_d"] > now)].groupby("u").tail(1)
    future = d[~d["u"].isin(current["u"])].groupby("u").head(1)
    latest = pd.concat([current, future])
    future_only = set(future["u"])

    def lookup(table: str, key: str, value: str) -> dict[str, str]:
        k, v = _col(frames, table, key), _col(frames, table, value)
        if k is None or v is None:
            return {}
        return {a: b for a, b in zip(k, v) if a and b}

    company_country = lookup("FOCOMPANY", "EXTERNAL_CODE", "COUNTRY")
    company_currency = lookup("FOCOMPANY", "EXTERNAL_CODE", "CURRENCY")
    location_entity = lookup("FOLOCATION", "EXTERNAL_CODE", "LEGAL_ENTITY")
    out: dict[str, dict[str, str]] = {}
    for r in latest.itertuples(index=False):
        e: dict[str, str] = {}
        if r.STATUS:
            e["employee.status"] = r.STATUS[:MAX_CHARS]
        if r.u in future_only:
            e["employee.not_started"] = "1"
        entity = r.COMPANY or location_entity.get(r.LOCATION, "")
        if company_currency.get(entity):
            e["employee.currency"] = company_currency[entity][:MAX_CHARS]
            e["employee.currency_source"] = ("Company currency (FOCompany)" if r.COMPANY
                                             else "Location's legal entity currency (FOLocation)")
        for country, source in ((r.COUNTRY_OF_COMPANY, "Company country (EmpJob)"),
                                (company_country.get(r.COMPANY, ""), "Company country (FOCompany)"),
                                (company_country.get(location_entity.get(r.LOCATION, ""), ""),
                                 "Location's legal entity (FOLocation)")):
            if country:
                e["employee.country"], e["employee.country_source"] = country[:MAX_CHARS], source
                break
        if e:
            out[r.u] = e
    return out


def record_countries(frames, anchor: str | None, fields: Iterable[str]) -> dict[tuple, set[str]] | None:
    """Country of every driving-object record, by its key tuple (CleanRecords' key fields): the
    record's own country field (KNA1.LAND1), else its employee's company country (employee_index,
    by USERID), else the country of each plant it is extended to (MARC.WERKS -> T001W.LAND1), so a
    material in plants of two countries is in both. A record the run gives no country is left out
    (it counts as "unknown"); None when the run reads none of these sources."""
    fields = tuple(fields)
    keys = [_col(frames, anchor, f) for f in fields] if anchor and fields else [None]
    if anchor is None or any(k is None for k in keys):
        return None
    tuples = list(zip(*(k.tolist() for k in keys)))
    own = next((c for f in COUNTRY_FIELDS if (c := _col(frames, anchor, f)) is not None), None)
    if own is not None:
        return {t: {c} for t, c in zip(tuples, own.tolist()) if c}
    if "USERID" in fields and (idx := employee_index(frames)):
        i = fields.index("USERID")
        return {t: {idx[t[i]]["employee.country"]} for t in tuples if idx.get(t[i], {}).get("employee.country")}
    marc = [_col(frames, "MARC", f) for f in ("MATNR", "WERKS")] + [_col(frames, "T001W", f) for f in ("WERKS", "LAND1")]
    if fields == ("MATNR",) and all(c is not None for c in marc):
        plant = {w: c for w, c in zip(marc[2], marc[3]) if w and c}
        out: dict[tuple, set[str]] = {}
        for m, w in zip(marc[0], marc[1]):
            if plant.get(w):
                out.setdefault((m,), set()).add(plant[w])
        return out
    return None


def person_users(frames) -> dict[str, str]:
    """PERSON_ID -> USERID from EmpEmployment, for records keyed by the person (key mapping only)."""
    p, u = _col(frames, "EMPEMPLOYMENT", "PERSON_ID"), _col(frames, "EMPEMPLOYMENT", "USERID")
    if p is None or u is None:
        return {}
    return {a: b for a, b in zip(p, u) if a and b}


def user_of(record_key: str, persons: dict[str, str] | None = None) -> str | None:
    """The employee a record key names: its USERID part, else its person mapped to a user."""
    parts = dict(p.split("=", 1) for p in str(record_key or "").split("|") if "=" in p)
    uid = next((parts[k] for k in _USER_KEYS if parts.get(k)), None)
    if uid or not persons:
        return uid
    return next((persons[parts[k]] for k in _PERSON_KEYS if parts.get(k) in persons), None)


def enrich(result, index: dict[str, dict[str, str]], persons: dict[str, str] | None = None) -> None:
    """Add the employee's latest status and country to each failing record's context, in place.
    The record's own codes stay as the snapshot took them."""
    keys = getattr(result, "failing_record_keys", None)
    if not index or not keys:
        return
    ctx = list(getattr(result, "failing_record_context", None) or [])
    ctx += [{} for _ in range(len(keys) - len(ctx))]
    for i, k in enumerate(keys):
        e = index.get(user_of(k, persons) or "")
        if e:
            ctx[i] = {**e, **(ctx[i] or {})}
    result.failing_record_context = ctx


def resolve(context: object) -> dict[str, str | None]:
    """Country and employee status of one record from its stored context.

    country: the record's own country field, else its employee's company country, else the
    country prefix of a SuccessFactors pay scale code (BWA/01). Never defaulted: unresolved
    leaves it blank with country_source "country unknown". status: the employee's latest EmpJob
    status, else the status on the record's own EmpJob row (runs stored before enrich()), with
    its picklist label where known."""
    c = context if isinstance(context, dict) else {}
    country = source = None
    for f in COUNTRY_FIELDS:
        k = next((k for k, v in c.items() if v and not k.startswith(_DERIVED) and k.rpartition(".")[2] == f), None)
        if k:
            country, source = str(c[k]), f"Record field {k}"
            break
    if not country and c.get("employee.country"):
        country, source = str(c["employee.country"]), c.get("employee.country_source") or "Employee's company"
    if not country and c.get("org.country"):
        country, source = str(c["org.country"]), c.get("org.country_source") or "Organisation code"
    if not country:
        country = next((str(v).split("/", 1)[0] for k, v in c.items()
                        if v and "PAY_SCALE" in k and "/" in str(v) and len(str(v).split("/", 1)[0]) == 3), None)
        source = "Pay scale code" if country else "country unknown"
    status = c.get("employee.status") or c.get("EMPJOBHIST.STATUS") or None
    currency = currency_source = None
    for f in CURRENCY_FIELDS:
        k = next((k for k, v in c.items() if v and not k.startswith(_DERIVED) and k.rpartition(".")[2] == f), None)
        if k:
            currency, currency_source = str(c[k]), f"Record field {k}"
            break
    if not currency and c.get("employee.currency"):
        currency, currency_source = str(c["employee.currency"]), c.get("employee.currency_source") or "Employee's company"
    if not currency and c.get("org.currency"):
        currency, currency_source = str(c["org.currency"]), c.get("org.currency_source") or "Organisation code"
    active, reason = state(c, status)
    return {"country": country, "country_source": source,
            "status_code": status, "status_text": EMPLOYEE_STATUS.get(str(status)) if status else None,
            "active": active, "status_reason": reason,
            "currency": currency, "currency_source": currency_source or "currency unknown"}


# Keys added to a context by Meridian, not read from the record: never taken as the record's own field.
_DERIVED = ("employee.", "org.")
# Record fields that hold the record's own currency, most specific first.
CURRENCY_FIELDS = ("WAERS", "WAERK", "CURRENCY")
# SuccessFactors employee status: working (paid or not) or gone (EMPLOYEE_STATUS above).
_EMPLOYEE_ACTIVE = {"A": True, "U": True, "P": True, "S": True, "T": False, "R": False, "I": False}


def state(context: dict, employee_status: str | None = None) -> tuple[str | None, str]:
    """("Active" | "Inactive" | "Locked" | "Blocked" | "Restricted" | None, reason) from the record's stored flags.
    A set deletion or deactivation flag wins over a block; all read flags blank means active. None
    when the run read no flag for the record: the state is then unknown, never assumed."""
    flags = status_flags()
    read = [(k, str(v).strip()) for k, v in context.items() if k in flags]
    hits = []
    for k, v in read:
        values, label, st = flags[k]
        if (v in values or v.upper() in values) if values else (v not in ("", "00000000")):
            hits.append((STATES.index(st), st, f"{label} ({k} = {v})"))
    if hits:
        _, st, why = min(hits)
        return st, why
    if context.get("employee.not_started"):
        return "Inactive", "Hire not yet started: every EmpJob row starts after the snapshot date"
    if employee_status and str(employee_status) in _EMPLOYEE_ACTIVE:
        label = EMPLOYEE_STATUS[str(employee_status)]
        return ("Active" if _EMPLOYEE_ACTIVE[str(employee_status)] else "Inactive",
                f"Employee status {employee_status} {label} (EmpJob)")
    if read:
        return "Active", "No deletion, lock, block, status or inactive flag set (" + ", ".join(k for k, _ in read) + ")"
    return None, "status unknown"


# --- Country and currency of an SAP organisation code --------------------------------------------
# A record keyed or classified by company code, plant or sales organisation takes the country and
# currency SAP customising gives that code (T001, T001W, T001K, TVKO, T024E, T005), read from the system's live
# configuration snapshot. Each answer names the lookup it came from; a code not in the snapshot
# gives nothing.
ORG_TABLES = ("T001", "T001W", "T001K", "TVKO", "T024E", "T005")


def inactive_employee(entry: dict[str, str] | None) -> bool:
    """True only when the index says the employee is not active: a status code of Terminated, Retired or
    Inactive, or a hire not yet started. A missing entry or blank status is never assumed inactive."""
    e = entry or {}
    return bool(e.get("employee.not_started")) or _EMPLOYEE_ACTIVE.get(str(e.get("employee.status")), True) is False


def inactive_records(frames, anchor: str | None, fields: Iterable[str], index: dict[str, dict[str, str]],
                     persons: dict[str, str] | None = None) -> tuple[set[tuple], int]:
    """(key tuples of the driving object's inactive-employee records, number of such rows). Only an
    employee-keyed anchor (a USERID or person key field) has any; others return (set(), 0)."""
    fields = tuple(fields)
    cols = [_col(frames, anchor, f) for f in fields] if anchor and fields and index else [None]
    if any(c is None for c in cols):
        return set(), 0
    gone: set[tuple] = set()
    rows = 0
    for t in zip(*(c.tolist() for c in cols)):
        u = user_of("|".join(f"{f}={v}" for f, v in zip(fields, t)), persons)
        if u and inactive_employee(index.get(u)):
            gone.add(t)
            rows += 1
    return gone, rows


def drop_inactive(candidates: list[dict], index: dict[str, dict[str, str]],
                  persons: dict[str, str] | None = None) -> tuple[list[dict], int]:
    """(candidates kept, number dropped). Fixes and clean-up apply to active employees only: a candidate
    whose employee's latest EmpJob status is Terminated, Retired or Inactive is dropped. An employee the
    run holds no status for stays in; the state is never assumed. Findings are untouched."""
    def gone(u: str) -> bool:
        return inactive_employee(index.get(u))

    kept = []
    for c in candidates:
        rk = c.get("record_key") or ""
        u = user_of(rk, persons)
        # cleaning keys are bare ids ("u1") or "a|b" for a duplicate pair
        members = [u] if u else [(persons or {}).get(p, p) for p in rk.split("|") if p]
        if members and all(gone(m) for m in members):
            continue
        kept.append(c)
    return kept, len(candidates) - len(kept)


def org_index(snapshots) -> dict[str, dict[str, dict]]:
    """{"BUKRS": {code: ...}, ...} lookups from (config_table, rows) pairs; rows of the same table
    from several snapshots merge, the fullest row of a code winning."""
    rows: dict[str, dict[str, dict]] = {}
    keys = {"T001": "BUKRS", "T001W": "WERKS", "T001K": "BWKEY", "TVKO": "VKORG", "T024E": "EKORG", "T005": "LAND1"}
    for table, data in snapshots:
        k = keys.get(table)
        for r in (data if isinstance(data, list) else []):
            if isinstance(r, dict) and r.get(k):
                have = rows.setdefault(table, {}).get(r[k]) or {}
                rows[table][r[k]] = {**r, **{a: b for a, b in have.items() if b}}
    return {name: rows.get(name, {}) for name in ORG_TABLES}


def org_fields(codes: dict[str, str], org: dict) -> dict[str, str]:
    """{"org.country", "org.country_source", "org.currency", "org.currency_source"} for a record's
    organisation codes ({"BUKRS": "2000", "WERKS": ...}), most specific code first."""
    t001, t001w, t001k, tvko, t024e, t005 = (org.get(n, {}) for n in ORG_TABLES)
    out: dict[str, str] = {}

    def put(kind: str, value, source: str) -> None:
        if value and f"org.{kind}" not in out:
            out[f"org.{kind}"], out[f"org.{kind}_source"] = str(value)[:MAX_CHARS], source

    if (w := codes.get("WERKS")) and w in t001w:
        put("country", t001w[w].get("LAND1"), f"Plant {w} country (T001W)")
        b = (t001k.get(t001w[w].get("BWKEY") or w) or {}).get("BUKRS")
        if b in t001:
            put("currency", t001[b].get("WAERS"), f"Plant {w} company code {b} currency (T001K, T001)")
    if (v := codes.get("VKORG")) and v in tvko:
        put("currency", tvko[v].get("WAERS"), f"Sales organisation {v} currency (TVKO)")
        b = tvko[v].get("BUKRS")
        if b in t001:
            put("country", t001[b].get("LAND1"), f"Sales organisation {v} company code {b} country (TVKO, T001)")
    if (e := codes.get("EKORG")) and (b := (t024e.get(e) or {}).get("BUKRS")) in t001:
        put("country", t001[b].get("LAND1"), f"Purchasing organisation {e} company code {b} country (T024E, T001)")
        put("currency", t001[b].get("WAERS"), f"Purchasing organisation {e} company code {b} currency (T024E, T001)")
    if (b := codes.get("BUKRS")) and b in t001:
        put("country", t001[b].get("LAND1"), f"Company code {b} country (T001)")
        put("currency", t001[b].get("WAERS"), f"Company code {b} currency (T001)")
    # Last resort for currency: the currency SAP customising gives the country (T005), from the
    # record's own country field or the organisation country found above.
    land = codes.get("LAND1") or out.get("org.country")
    if land in t005:
        put("currency", t005[land].get("WAERS"), f"Country {land} currency (T005)")
    return out


def org_codes(record_key: str, context: dict | None) -> dict[str, str]:
    """BUKRS / WERKS / VKORG / EKORG (and own LAND1) of a record, from its key first, then from its stored context."""
    out: dict[str, str] = {}
    for part in (record_key or "").split("|"):
        f, _, v = part.partition("=")
        if f in ("BUKRS", "WERKS", "VKORG", "EKORG", "BWKEY") and v:
            out.setdefault("WERKS" if f == "BWKEY" else f, v)
    for k, v in (context or {}).items():
        f = k.rpartition(".")[2]
        if f in ("BUKRS", "WERKS", "VKORG", "EKORG", "LAND1") and v and not k.startswith(_DERIVED):
            out.setdefault(f, str(v))
    return out
