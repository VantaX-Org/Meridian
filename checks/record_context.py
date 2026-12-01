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


def columns(rule: dict) -> list[str]:
    """Context columns of a rule, before checking what the frame holds: the rule's own
    code columns first, then its module's, capped later at MAX_FIELDS."""
    refs = [*(rule.get("applies_when") or {}), *([rule["field"]] if rule.get("field") else []),
            *(rule.get("fields") or [])]
    return [c for c in dict.fromkeys([*refs, *CODES.get(rule.get("module") or "", ())])
            if isinstance(c, str) and _allowed(c)]


def snapshot(failing_df: pd.DataFrame, rule: dict) -> list[dict]:
    """{column: code} per failing row, parallel to the failing keys; blanks left out."""
    cols = [c for c in columns(rule) if c in failing_df.columns][:MAX_FIELDS]
    if not cols:
        return [{} for _ in range(len(failing_df))]
    vals = failing_df[cols].astype("string").fillna("")
    for c in cols:
        vals[c] = vals[c].str.strip().str.slice(0, MAX_CHARS)
    rows = zip(*(vals[c].tolist() for c in cols))  # per column, not to_dict("records"): see base.failing_values
    return [{c: v for c, v in zip(cols, row) if v} for row in rows]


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


def employee_index(frames) -> dict[str, dict[str, str]]:
    """USERID -> {"employee.status", "employee.country", "employee.country_source"} from the
    employee's latest EmpJob row. Country: EmpJob countryOfCompany, else the company's FOCompany
    country, else the FOCompany country of the location's legal entity. Nothing is defaulted: a
    code the extract does not hold is left out. Empty when the run has no EmpJob."""
    users = _col(frames, "EMPJOBHIST", "USERID")
    if users is None or not len(users):
        return {}
    d = pd.DataFrame({"u": users.to_numpy()})
    for f in ("START_DATE", "SEQ_NUMBER", "STATUS", "COUNTRY_OF_COMPANY", "COMPANY", "LOCATION"):
        s = _col(frames, "EMPJOBHIST", f)
        d[f] = s.to_numpy() if s is not None else ""
    d["_d"] = pd.to_datetime(d["START_DATE"].where(d["START_DATE"] != ""), errors="coerce", utc=True)
    d["_s"] = pd.to_numeric(d["SEQ_NUMBER"].where(d["SEQ_NUMBER"] != ""), errors="coerce")
    latest = d[d["u"] != ""].sort_values(["_d", "_s"], kind="stable", na_position="first").groupby("u").tail(1)

    def lookup(table: str, key: str, value: str) -> dict[str, str]:
        k, v = _col(frames, table, key), _col(frames, table, value)
        if k is None or v is None:
            return {}
        return {a: b for a, b in zip(k, v) if a and b}

    company_country = lookup("FOCOMPANY", "EXTERNAL_CODE", "COUNTRY")
    location_entity = lookup("FOLOCATION", "EXTERNAL_CODE", "LEGAL_ENTITY")
    out: dict[str, dict[str, str]] = {}
    for r in latest.itertuples(index=False):
        e: dict[str, str] = {}
        if r.STATUS:
            e["employee.status"] = r.STATUS[:MAX_CHARS]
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
        k = next((k for k, v in c.items() if v and not k.startswith("employee.") and k.rpartition(".")[2] == f), None)
        if k:
            country, source = str(c[k]), f"Record field {k}"
            break
    if not country and c.get("employee.country"):
        country, source = str(c["employee.country"]), c.get("employee.country_source") or "Employee's company"
    if not country:
        country = next((str(v).split("/", 1)[0] for k, v in c.items()
                        if v and "PAY_SCALE" in k and "/" in str(v) and len(str(v).split("/", 1)[0]) == 3), None)
        source = "Pay scale code" if country else "country unknown"
    status = c.get("employee.status") or c.get("EMPJOBHIST.STATUS") or None
    return {"country": country, "country_source": source,
            "status_code": status, "status_text": EMPLOYEE_STATUS.get(str(status)) if status else None}
