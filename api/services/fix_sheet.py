"""The fix sheet in business words: a record's key split into SAP-named columns (Material number, Plant), its name
under the object's own heading (Material name), the field's description beside its SAP name (Base unit of measure, MARA-MEINS) and the values the
rule accepts, with their meanings. The technical ids stay in grey columns at the end, under the headers the import
reads (api/routes/work.py import_sheet), so a filled-in sheet still imports.
"""
from __future__ import annotations

import os
from typing import Iterable, Optional

from sap.data_dictionary import DATA_DICTIONARY, get_field_description

POSSIBLE_VALUES_SHOWN = 20
OPTIONS_SHOWN = 500  # values a fix grid's picker or a sheet's dropdown offers

# Key fields the data dictionary does not describe, and the heading of each key field's record name.
_KEY_LABELS = {
    "KOSTL": "Cost centre", "AUFNR": "Order", "PSPNR": "WBS element", "PSPHI": "Project", "VBELN": "Sales document",
    "PRCTR": "Profit centre", "SAKNR": "G/L account", "LIFNR": "Vendor number", "KUNNR": "Customer number",
}
_NAME_HEADERS = {
    "MATNR": "Material name", "LIFNR": "Vendor name", "KUNNR": "Customer name", "PARTNER": "Business partner name",
    "SAKNR": "G/L account name", "ANLN1": "Asset name", "KOSTL": "Cost centre name", "PRCTR": "Profit centre name",
    "AUFNR": "Order name", "EQUNR": "Equipment name", "TPLNR": "Functional location name",
    "PSPNR": "WBS element name", "PSPHI": "Project name", "EBELN": "Vendor", "VBELN": "Customer",
    "WERKS": "Plant name", "BUKRS": "Company code name", "CHARG": "Material",
}


def split_key(record_key: str) -> list[tuple[str, str]]:
    """``MATNR=101|WERKS=3000`` as [(MATNR, 101), (WERKS, 3000)]; a bare key is one unnamed part."""
    if "=" not in record_key:
        return [("", record_key)]
    return [tuple(p.split("=", 1)) for p in record_key.split("|") if "=" in p]  # type: ignore[misc]


def key_label(field: str) -> str:
    """A key field's business name: Material number, Plant, Company code."""
    if not field:
        return "Record"
    if field in _KEY_LABELS:
        return _KEY_LABELS[field]
    for table in DATA_DICTIONARY.values():
        if field in table and table[field].get("description"):
            return str(table[field]["description"])
    return field


def key_header(field: str) -> str:
    """A key column's heading: its description and SAP name, "Material number (MATNR)"."""
    label = key_label(field)
    return f"{label} ({field})" if field and label != field else label


def sap_field(field: Optional[str]) -> Optional[str]:
    """``MARA.MEINS`` written the way SAP shows it: MARA-MEINS."""
    return field.replace(".", "-", 1) if field else None


def field_label(field: Optional[str]) -> Optional[str]:
    """``MARA.MEINS`` as "Base unit of measure"; a field the dictionary does not know keeps its SAP name."""
    if not field:
        return None
    table, _, name = field.rpartition(".")
    if table:
        desc = get_field_description(table, name)
        if desc and desc != field:
            return desc
        from sap.ddic import get_dictionary  # canonical views (SuccessFactors, Concur, Ariba) describe their fields
        f = get_dictionary().field(table.upper(), name.upper())
        if f and f.description:
            return f.description
    return key_label(name) if name in _KEY_LABELS else field


def name_header(keys: Iterable[str]) -> str:
    """The heading of the records' name: the first key field that has one (Material name), else Name."""
    return next((_NAME_HEADERS[k] for k in keys if k in _NAME_HEADERS), "Name")


def with_meaning(value: object, allowed: Optional[list[dict]]) -> Optional[str]:
    """A value with its meaning where the rule gives one: "EA (each)"."""
    if value is None or value == "":
        return None
    label = next((a["label"] for a in allowed or [] if a["value"] == str(value) and a["label"]), None)
    return f"{value} ({label})" if label else str(value)


def possible_values(allowed: Optional[list[dict]]) -> Optional[str]:
    """The values the rule accepts, with meanings, the first POSSIBLE_VALUES_SHOWN and how many more."""
    if not allowed:
        return None
    shown = ", ".join(with_meaning(a["value"], allowed) or "(blank)" for a in allowed[:POSSIBLE_VALUES_SHOWN])
    more = len(allowed) - POSSIBLE_VALUES_SHOWN
    return f"{shown} and {more} more" if more > 0 else shown


def options(suggested: Optional[str], allowed: Optional[list[dict]]) -> Optional[list[str]]:
    """A New value drop-down's codes: the suggested value first, then every allowed value, up to OPTIONS_SHOWN."""
    codes = [str(a["value"]) for a in allowed or [] if a["value"] not in (None, "")]
    if suggested not in (None, ""):
        codes = [str(suggested)] + [c for c in codes if c != str(suggested)]
    return codes[:OPTIONS_SHOWN] or None


def key_columns(rows: list[dict]) -> list[str]:
    """The key fields of these rows, in first-seen order: one column each when every row has the same key shape,
    else none (a mixed sheet keeps the record as one readable text)."""
    shapes = {tuple(f for f, _ in split_key(r["record_key"])) for r in rows}
    return list(next(iter(shapes))) if len(shapes) == 1 else []


def readable_key(record_key: str) -> str:
    """``MATNR=101|WERKS=3000`` as "Material number 101, Plant 3000"."""
    return ", ".join(f"{key_label(f)} {v}" if f else v for f, v in split_key(record_key))


# Country and employee status beside every flagged record (checks.record_context.resolve), in rows and in the
# Instructions sheet (a column's help is its line there).
CONTEXT_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("country", "Country", "The record's country code: its own country field, else its employee's company country "
     "(EmpJob, FOCompany, or the location's legal entity), else its pay scale code. Blank when none of these is "
     "in the extract; Country source then says country unknown. Never defaulted."),
    ("country_source", "Country source", "Where the country was read from, or country unknown."),
    ("status_code", "Employee status code", "The employee's status code (EmpJob emplStatus) on the latest job "
     "record. SuccessFactors employee records only."),
    ("status_text", "Employee status", "The employee status code's meaning (Active, Terminated, Paid leave). "
     "Blank for a code without a known label."),
    ("active", "Active?", "Active, Inactive, Locked, Blocked or Restricted: from the employee status, or from the record's "
     "deletion, lock and block flags as extracted. Blank when neither was in the extract."),
    ("status_reason", "Why active or inactive", "The flag or status the Active? column was read from, or status "
     "unknown."),
    ("currency", "Currency", "The record's currency: its own currency field, else its employee's company currency, "
     "else the currency SAP customising gives its company code, plant or sales organisation. Never defaulted."),
    ("currency_source", "Currency source", "Where the currency was read from, or currency unknown."),
)
# Where a steward edits each SuccessFactors table: the standard Employee Central People Profile section, or the
# Admin Center tool for foundation objects (mmbatho 2026-12-03). Standard section names only; a tenant may rename
# them. Tables not listed get no location rather than a guess.
_EC = "People Profile › "
SF_LOCATIONS: dict[str, str] = {
    "EMPEMPLOYMENT": _EC + "Employment Information › Job Information (job fields) or Employment Details",
    "EMPJOBHIST": _EC + "Employment Information › Job Information › History",
    "COMPINFO": _EC + "Employment Information › Compensation Information",
    "PAYCOMPNONREC": _EC + "Employment Information › Spot Bonus / One Time Payment (non-recurring pay)",
    "PAYMENTINFO": _EC + "Employment Information › Payment Information",
    "EMPJOBRELATIONSHIPS": _EC + "Employment Information › Job Relationships",
    "EMPWORKPERMIT": _EC + "Personal Information › Work Permit Info",
    "EMPGLOBALASSIGNMENT": _EC + "Employment Information › Global Assignment Details",
    "PERINFO": _EC + "Personal Information › Personal Information, Biographical Information or National ID",
    "PERADDRESS": _EC + "Personal Information › Addresses",
    "PEREMAIL": _EC + "Personal Information › Contact Information (email)",
    "PERPHONE": _EC + "Personal Information › Contact Information (phone)",
    "PEREMERGENCY": _EC + "Personal Information › Emergency Contacts",
    "DEPENDENT": _EC + "Personal Information › Dependents",
    "POSITION": "Position Org Chart, or Admin Center › Manage Data › Position",
    "USERACCOUNT": "Admin Center › Manage Employees › Update User Information",
}


def sf_location(field: Optional[str]) -> Optional[str]:
    """The SuccessFactors screen to fix a ``TABLE.FIELD`` in; Manage Organization, Pay and Job Structures for
    foundation objects (FO*); None for any other table."""
    table = str(field or "").split(".", 1)[0].upper()
    if table in SF_LOCATIONS:
        where = SF_LOCATIONS[table]
    elif table.startswith("FO"):
        where = "Admin Center › Manage Organization, Pay and Job Structures"
    else:
        return None
    label = field_label(field) if "." in str(field) else None
    # name the field itself: a steward on the profile looks for "Extension", not PERPHONE.EXTENSION (mmbatho 2026-12-03)
    return f"{where} › field \"{label}\" (open the record's edit dialog if the field is not on the summary view)" \
        if label and label != field else where


# Where a steward edits each customer master table: the ECC transaction and its standard screen tab, with the S/4
# Business Partner equivalent (BP, role FLCU00 for company code data, FLCU01 for sales data). Standard SAP screen
# names only; a client's screen layout may move a field. Tables not listed get no location rather than a guess.
_XD = "XD02 (S/4: BP) › "
_XD_GEN, _XD_CC, _XD_SA = _XD + "General data › ", _XD + "Company code data › ", "VD02 or " + _XD + "Sales area data › "
CUSTOMER_LOCATIONS: dict[str, str] = {
    "KNA1": _XD_GEN + "Address or Control data",
    "KNB1": _XD_CC + "Account management or Payment transactions",
    "KNB5": _XD_CC + "Correspondence (dunning data)",
    "KNBW": _XD_CC + "Withholding tax",
    "KNB4": _XD_CC + "Payment history (kept by SAP; check open items in FBL5N)",
    "KNVV": _XD_SA + "Sales, Shipping or Billing documents",
    "KNVP": _XD_SA + "Partner functions",
    "KNVI": _XD_SA + "Billing documents › Taxes",
    "KNVD": _XD_SA + "Extras › Documents (output)",
    "KNVK": _XD_GEN + "Contact persons (S/4: BP relationship)",
    "KNVA": _XD_GEN + "Unloading points",
    "KNAS": _XD_GEN + "Control data › Other (EU VAT numbers)",
    "KNBK": _XD_GEN + "Payment transactions (bank details)",
    "TIBAN": _XD_GEN + "Payment transactions › IBAN",
    "KNKK": "FD32 (S/4: UKM_BP) › Credit control area data",
    "KNKA": "FD32 (S/4: UKM_BP) › Central credit data",
    "UKMBP_CMS": "UKM_BP › Credit profile",
    "UKMBP_CMS_SGM": "UKM_BP › Credit segment data",
    "CVI_CUST_LINK": "BP (customer role) › run CVI synchronisation (MDS_LOAD_COCKPIT) for the unlinked customer",
}
# Fields whose tab differs from their table's default. Blocks and deletion flags have their own transactions.
CUSTOMER_FIELD_LOCATIONS: dict[str, str] = {
    **{f"KNA1.{f}": _XD_GEN + "Address" for f in
       ("NAME1", "NAME2", "NAME3", "NAME4", "SORTL", "STRAS", "ORT01", "ORT02", "PSTLZ", "PFACH", "PSTL2", "LAND1",
        "REGIO", "TELF1", "TELF2", "TELFX", "ADRNR", "SPRAS", "ANRED")},
    **{f"KNA1.{f}": _XD_GEN + "Control data" for f in
       ("STCD1", "STCD2", "STCD3", "STCD4", "STCEG", "STKZU", "STKZA", "LIFNR", "KNRZA", "BRSCH", "FISKN", "BEGRU",
        "VBUND", "KONZS", "J_1KFTIND", "STCDT", "FITYP")},
    **{f"KNA1.{f}": _XD_GEN + "Marketing" for f in ("NIELS", "BRAN1", "BRAN2", "KUKLA", "UMSAT", "JMZAH", "UMJAH")},
    **{f"KNA1.{f}": "XD05 (S/4: BP › Status) › Blocked data" for f in ("SPERR", "AUFSD", "LIFSD", "FAKSD", "CASSD")},
    **{f"KNA1.{f}": "XD06 (S/4: BP › Status) › Deletion flags" for f in ("LOEVM", "NODEL")},
    **{f"KNB1.{f}": _XD_CC + "Payment transactions" for f in
       ("ZTERM", "ZWELS", "XZVER", "KNRZB", "HBKID", "TOGRU", "XPORE", "ZAHLS", "XAUSZ", "XVERR")},
    **{f"KNB1.{f}": _XD_CC + "Correspondence" for f in ("BUSAB", "XDEZV", "PERNR", "EIKTO", "ZSABE", "KVERM", "TLFXS")},
    **{f"KNB1.{f}": "XD05 (S/4: BP › Status) › Blocked data" for f in ("SPERR",)},
    **{f"KNB1.{f}": "XD06 (S/4: BP › Status) › Deletion flags" for f in ("LOEVM", "NODEL")},
    **{f"KNVV.{f}": _XD_SA + "Sales" for f in
       ("BZIRK", "VKBUR", "VKGRP", "KDGRP", "WAERS", "KALKS", "KONDA", "PLTYP", "AWAHR", "VERSG", "KURST", "PRFRE")},
    **{f"KNVV.{f}": _XD_SA + "Shipping" for f in
       ("VSBED", "VWERK", "LPRIO", "KZAZU", "ANTLF", "KZTLF", "PODKZ", "PODTG", "UEBTO", "UNTTO", "UEBTK", "AUTLF")},
    **{f"KNVV.{f}": _XD_SA + "Billing documents" for f in
       ("INCO1", "INCO2", "ZTERM", "KTGRD", "PERFK", "PERRL", "KKBER", "BOKRE", "PRAT1")},
    **{f"KNVV.{f}": "VD05 (S/4: BP › Status) › Sales area blocks" for f in ("AUFSD", "LIFSD", "FAKSD", "CASSD")},
    **{f"KNVV.{f}": "VD06 (S/4: BP › Status) › Deletion flags" for f in ("LOEVM",)},
}
_CUSTOMER_ADDRESS = {"ADRC": "Address", "ADR2": "Address › Communication (telephone)",
                     "ADR3": "Address › Communication (fax)", "ADR6": "Address › Communication (e-mail)"}


def customer_location(field: Optional[str], module: Optional[str] = None) -> Optional[str]:
    """The SAP transaction and screen tab to fix a customer master ``TABLE.FIELD`` in; addresses (ADRC, ADR2, ADR3,
    ADR6) only when the row is from the customer master, since vendors and plants share them; None otherwise."""
    name = str(field or "").upper()
    table = name.split(".", 1)[0]
    if name in CUSTOMER_FIELD_LOCATIONS:
        return CUSTOMER_FIELD_LOCATIONS[name]
    if table in CUSTOMER_LOCATIONS:
        return CUSTOMER_LOCATIONS[table]
    if table in _CUSTOMER_ADDRESS and module == "sd_customer_master":
        return _XD_GEN + _CUSTOMER_ADDRESS[table]
    return None


# Where a steward edits each material master table in SAP: MM02 and the standard view (tab) that holds the
# field, as SAP delivers it (OMS9 can rename or hide views). Field entries win over the table's default view.
# S/4HANA shows the same views in Manage Product Master Data. Tables not listed get no location.
_MM = "MM02 › "
_MM_TABLES: dict[str, str] = {
    "MARA": "Basic data 1", "MAKT": "Basic data 1 (or Additional data › Descriptions)",
    "MARM": "Additional data › Units of measure", "MEAN": "Additional data › Additional EANs",
    "MLAN": "Sales: sales org. 1 (Tax classification)", "MVKE": "Sales: sales org. 1 / Sales: sales org. 2",
    "MARC": "MRP 1", "MARD": "Plant data / stor. 1", "MBEW": "Accounting 1", "CKMLHD": "Accounting 1",
    "MLGN": "Warehouse mgmt 1", "MLGT": "Warehouse mgmt 2 (storage type data)", "MDMA": "MRP 1 › MRP areas",
    "MKAL": "MRP 4 › Production versions (or C223)", "QMAT": "Quality management › Insp. setup",
    "AUSP": "Classification (or CL20N)", "KSSK": "Classification (or CL20N)", "INOB": "Classification (or CL20N)",
}
_MM_VIEWS = {
    "Purchasing": "MARA.EKWSL MARA.BSTME MARC.EKGRP MARC.KAUTB MARC.KORDB MARC.USEQU MARC.MMSTA MARC.MMSTD "
                  "MARC.WEBAZ MARC.INSMK",
    "Basic data 2": "MARA.NORMT MARA.ZEINR MARA.ZEIAR MARA.ZEIVR MARA.ZEIFO MARA.FERTH MARA.FORMT",
    "Sales: general/plant": "MARA.TRAGR MARC.LADGR MARC.SERNP MARA.MTPOS_MARA",
    "Sales: sales org. 1": "MARA.MSTAV MARA.MSTDV",
    "Plant data / stor. 1": "MARA.MHDRZ MARA.MHDHB MARA.MHDLP MARA.IPRKZ MARA.RDMHD MARA.TEMPB MARA.RAUBE "
                            "MARA.BEHVO MARA.STOFF MARC.XCHPF",
    "Plant data / stor. 2": "MARC.PRCTR",
    "Quality management": "MARA.QMPUR MARC.QMATV MARC.QMATA MARC.SSQSS MARC.QZGTP MARC.QSSYS",
    "MRP 2": "MARC.BESKZ MARC.SOBSL MARC.LGPRO MARC.LGFSB MARC.DZEIT MARC.PLIFZ MARC.FHORI MARC.EISBE MARC.SHZET "
             "MARC.RGEKZ MARC.SCHGT MARC.KZKUP",
    "MRP 3": "MARC.STRGR MARC.VRMOD MARC.VINT1 MARC.VINT2 MARC.MISKZ MARC.PERKZ MARC.PERIV MARC.MTVFP",
    "MRP 4": "MARC.SBDKZ MARC.ALTSL MARC.SAUFT MARC.SFEPR MARC.KZAUS MARC.AUSDT MARC.NFMAT MARD.DISKZ MARD.LSOBS "
             "MARD.LMINB MARD.LBSTF",
    "Work scheduling": "MARC.FEVOR MARC.UNETO MARC.UEETO MARC.UEETK MARC.SFCPF",
    "Foreign trade import": "MARC.STAWN MARC.HERKL MARC.HERKR",
    "Costing 1": "MARC.LOSGR MARC.AWSLS MARC.NCOST MARC.SOBSK MBEW.EKALR MBEW.HKMAT MBEW.HRKFT MBEW.KOSGR",
    "Costing 2": "MBEW.ZPLPR MBEW.ZPLP1 MBEW.ZPLP2 MBEW.ZPLP3 MBEW.ZPLD1 MBEW.ZPLD2 MBEW.ZPLD3 MBEW.ZKPRS MBEW.ZKDAT",
    "Accounting 2": "MBEW.BWPRS MBEW.BWPS1 MBEW.VJBWS MBEW.BWPEI",
    "Warehouse mgmt 2": "MLGN.LGBKZ MLGN.LTKZE MLGN.LTKZA",
}
_MM_FIELDS = {f: v for v, fs in _MM_VIEWS.items() for f in fs.split()}


def mm_location(field: Optional[str]) -> Optional[str]:
    """The SAP material master screen (MM02 view) to fix a ``TABLE.FIELD`` in; None for any other table."""
    f = str(field or "").upper()
    view = _MM_FIELDS.get(f) or _MM_TABLES.get(f.split(".", 1)[0])
    return _MM + view if view else None


_STATUS_KEYS = ("employee.status", "EMPJOBHIST.STATUS")
_COUNTRY_KEYS = ("employee.country", "EMPJOBHIST.COUNTRY_OF_COMPANY")


def context_specs() -> list:
    """The context columns as branded_xlsx ColumnSpecs, help text included."""
    from api.services.branded_xlsx import ColumnSpec

    return [ColumnSpec(key=k, header=h, kind="mono" if k in ("country", "status_code", "currency") else "text", help=hp)
            for k, h, hp in CONTEXT_COLUMNS]


def context_fields(context: object) -> dict:
    """{country, country_source, status_code, status_text, active, status_reason, currency, currency_source}
    of one stored record context."""
    from checks.record_context import resolve

    return resolve(context)


async def record_contexts(db, tenant_id, version_id, record_keys: Iterable[str],
                          contexts: Optional[dict] = None) -> dict[str, dict]:
    """record_key -> context. Reads the run's stored context for keys the caller has none for, then fills runs
    stored before each record carried its employee's status and country (checks.record_context.enrich) from
    another flagged record of the same employee in the same run: its EmpJob row, latest start date first.
    Best effort and read only; a key with nothing found keeps the context it had."""
    from sqlalchemy import text

    from checks.record_context import user_of

    keys = [k for k in dict.fromkeys(record_keys) if k]
    out = dict(contexts or {})
    missing = [k for k in keys if k not in out]
    if missing and version_id:
        res = await db.execute(text(
            "SELECT DISTINCT ON (record_key) record_key, context FROM finding_records "
            "WHERE tenant_id = :t AND version_id = :v AND record_key = ANY(:k) AND context IS NOT NULL "
            "ORDER BY record_key, (context ? 'employee.status') DESC"),
            {"t": str(tenant_id), "v": str(version_id), "k": missing})
        out.update({r[0]: r[1] for r in res.all()})
    need = {k: u for k in keys if (u := user_of(k))
            and not (any((out.get(k) or {}).get(s) for s in _STATUS_KEYS)
                     and any((out.get(k) or {}).get(c) for c in _COUNTRY_KEYS))}
    if need and version_id:
        prefixes = sorted({f"{f}={u}" for u in need.values() for f in ("USERID", "USER_ID")})
        res = await db.execute(text(
            "SELECT DISTINCT ON (split_part(record_key, '|', 1)) split_part(record_key, '|', 1), context "
            "FROM finding_records WHERE tenant_id = :t AND version_id = :v "
            "AND split_part(record_key, '|', 1) = ANY(:p) "
            "AND (context ? 'employee.status' OR context ? 'EMPJOBHIST.STATUS' "
            "OR context ? 'EMPJOBHIST.COUNTRY_OF_COMPANY') "
            "ORDER BY split_part(record_key, '|', 1), (context ? 'employee.status') DESC, record_key DESC"),
            {"t": str(tenant_id), "v": str(version_id), "p": prefixes})
        by_user = {str(r[0]).split("=", 1)[1]: r[1] or {} for r in res.all()}
        for k, u in need.items():
            sib = by_user.get(u)
            if not sib:
                continue
            fill = {"employee.status": sib.get("employee.status")}  # the employee's status, not a job row's own STATUS
            country = next(((sib[c], c) for c in _COUNTRY_KEYS if sib.get(c)), None)
            if country:
                fill["employee.country"] = country[0]
                fill["employee.country_source"] = (sib.get("employee.country_source")
                                                   if country[1] == "employee.country" else "Company country (EmpJob)")
            out[k] = {**{a: b for a, b in fill.items() if b}, **{a: b for a, b in (out.get(k) or {}).items() if b}}
    if version_id:
        prior = [k for k in keys if not out.get(k)]
        if prior:
            # A record this run stored nothing for: its context from the latest earlier run that flagged it.
            res = await db.execute(text(
                "SELECT DISTINCT ON (fr.record_key) fr.record_key, fr.context FROM finding_records fr "
                "JOIN analysis_versions av ON av.id = fr.version_id "
                "WHERE fr.tenant_id = :t AND fr.record_key = ANY(:k) AND fr.version_id <> :v "
                "AND fr.context IS NOT NULL ORDER BY fr.record_key, av.run_at DESC NULLS LAST"),
                {"t": str(tenant_id), "v": str(version_id), "k": prior})
            out.update({r[0]: r[1] for r in res.all() if r[1]})
        org = await org_lookup(db, tenant_id, version_id)
        if org:
            from checks.record_context import org_codes, org_fields

            for k in keys:
                ctx = out.get(k) or {}
                org_fill = org_fields(org_codes(k, ctx), org)
                if org_fill:
                    out[k] = {**org_fill, **ctx}
    return out


def active_only(rows: list[dict]) -> list[dict]:
    """HR/SF rows whose employee is Terminated, Retired or Inactive dropped (fixes apply to active employees only,
    as in cleaning). Other modules, and an employee with no status in the context, stay: never assumed."""
    from checks.record_context import _EMPLOYEE_ACTIVE, resolve
    from sap.extraction_plan import MODULES_BY_SYSTEM

    hr = set(MODULES_BY_SYSTEM["successfactors"])
    return [r for r in rows if r.get("module") not in hr
            or _EMPLOYEE_ACTIVE.get(str(resolve(r.get("context"))["status_code"]), True)]


def derived_suggestion(row: dict) -> None:
    """A blank country or currency field with no suggestion takes the value the record's context derives for it
    (its employee's company, or its company code, plant or sales organisation in SAP customising), with that lookup
    as the suggestion's basis. A filled field is never overwritten: a customer may bill in another currency."""
    from checks.record_context import COUNTRY_FIELDS, CURRENCY_FIELDS, resolve

    field = str(row.get("field") or "").rpartition(".")[2]
    if row.get("suggested_value") not in (None, "") or str(row.get("current_value") or "").strip():
        return
    kind = "currency" if field in CURRENCY_FIELDS else "country" if field in COUNTRY_FIELDS else None
    if not kind:
        return
    c = resolve(row.get("context"))
    if c.get(kind):
        row["suggested_value"], row["suggestion_source"] = c[kind], c[f"{kind}_source"]


async def org_lookup(db, tenant_id, version_id) -> dict:
    """checks.record_context.org_index of the run's system: its live T001, T001W, T001K, TVKO, T024E and T005 snapshots.
    Empty when the run names no system or the system has none of them."""
    import json

    from sqlalchemy import text

    from checks.record_context import ORG_TABLES, org_index

    res = await db.execute(text(
        "SELECT cs.config_table, cs.config_data FROM config_snapshots cs JOIN analysis_versions av "
        "ON av.id = CAST(:v AS uuid) AND cs.system_id::text = av.metadata->>'system_id' "
        "WHERE cs.tenant_id = :t AND cs.source = 'live' AND cs.config_table = ANY(:tables)"),
        {"t": str(tenant_id), "v": str(version_id), "tables": list(ORG_TABLES)})
    snaps = [(r[0], json.loads(r[1]) if isinstance(r[1], str) else r[1]) for r in res.all()]
    return org_index(snaps) if snaps else {}


# ── the record's own fields ─────────────────────────────────────────────────
# Every record-level exception sheet carries the flagged record's full extracted row beside the failing field,
# under ``rec:TABLE.FIELD`` row keys (they never collide with a sheet's own columns), in the extracted table's
# column order. Values come from the run's dataset exactly as extracted, sensitive fields masked.
REC = "rec:"


def record_field_header(column: str) -> str:
    """``MARA.MTART (Material type)``: the technical name with its data dictionary description, where it has one."""
    label = field_label(column)
    return f"{column} ({label})" if label and label != column else column


def record_field_of(header: object) -> Optional[str]:
    """``COMPINFO.CURRENCY`` from a record-field heading (record_field_header), else None."""
    import re

    m = re.fullmatch(r"([A-Za-z0-9_/]+\.[A-Za-z0-9_/]+)(?: \(.*\))?", str(header or "").strip())
    return m.group(1) if m else None


def typed_in_record(rec: dict, field: Optional[str], current: object) -> Optional[str]:
    """The value a steward typed into the failing field's own record column, or None when the column is missing,
    blank or still holds what the run extracted."""
    if not field or field not in rec:
        return None
    typed = rec[field]
    return typed if typed and typed != str(current if current is not None else "").strip() else None


def read_records(path: str, wanted: dict[str, set[str]]) -> tuple[dict[str, list[str]], dict[tuple[str, str], dict]]:
    """For each grain table in ``wanted`` (table -> record keys): the table's extracted columns in file order, and
    each found record's values as {"TABLE.FIELD": value}. A bundle path (ends in "/") holds one object per table;
    a flat upload holds every table's ``TABLE.FIELD`` columns in one object. Only the key columns are decoded for
    the whole table, then only the row groups holding a wanted record.

    ponytail: one table's compressed object is read into memory, as workers/dataset.iter_parquet_chunks does."""
    import io

    import pyarrow.parquet as pq

    from checks.base import failing_values, record_keys
    from workers.dataset import _client, _read, parquet_name

    client = _client()
    bucket = os.getenv("MINIO_BUCKET_UPLOADS", "meridian-uploads")
    flat: Optional[bytes] = None
    columns: dict[str, list[str]] = {}
    found: dict[tuple[str, str], dict] = {}
    for table, keys in wanted.items():
        if path.endswith("/"):
            try:
                data = _read(client, bucket, path + parquet_name(table))
            except Exception:  # table not in this bundle: those records keep the sheet's own columns
                continue
        else:
            flat = data = flat if flat is not None else _read(client, bucket, path)
        pf = pq.ParquetFile(io.BytesIO(data))
        index = set((pf.schema_arrow.pandas_metadata or {}).get("index_columns", []))
        cols = [c for c in pf.schema_arrow.names if c.startswith(table + ".") and c not in index]
        if not cols:
            continue
        columns[table] = cols
        # keys name their fields (MATNR=..|WERKS=..); one read per distinct key shape
        shapes: dict[tuple[str, ...], set[str]] = {}
        for k in keys:
            shapes.setdefault(tuple(f for f, _ in split_key(k)) if "=" in k else (), set()).add(k)
        hits: dict[int, str] = {}
        for shape, ks in shapes.items():
            if not shape:  # row:{i} keys: the row's position in the table
                hits.update({int(k[4:]): k for k in ks if k.startswith("row:") and k[4:].isdigit()})
                continue
            key_cols = [f"{table}.{f}" for f in shape]
            if not all(c in cols for c in key_cols):
                continue
            rk = record_keys(pf.read(columns=key_cols).to_pandas(), key_cols)
            hits.update({i: k for i, k in enumerate(rk) if k in ks})
        start = 0
        for g in range(pf.metadata.num_row_groups):
            n = pf.metadata.row_group(g).num_rows
            local = [i - start for i in hits if start <= i < start + n]
            if local:
                part = pf.read_row_group(g, columns=cols).take(local).to_pandas()
                for at, values in zip(local, failing_values(part, cols)):
                    found[(table, hits[at + start])] = values
            start += n
    return columns, found


def record_specs(rows: list[dict]) -> list:
    """ColumnSpecs of the ``rec:`` fields the rows carry, in the order they were read (extract column order)."""
    from api.services.branded_xlsx import ColumnSpec

    keys = dict.fromkeys(k for r in rows for k in r if str(k).startswith(REC))
    return [ColumnSpec(key=k, header=record_field_header(k[len(REC):]), kind="raw") for k in keys]


async def full_records(db, tenant_id, rows: list[dict], version_key: str, grain_key: str = "grain") -> list:
    """Adds each row's full extracted record (``rec:TABLE.FIELD``) from the run in ``row[version_key]`` and returns
    the ColumnSpecs for them, the grain tables' columns in extract order. The grain is ``row[grain_key]``, or the
    grain the run flagged the record at (finding_records). Best effort and read only: a run without a dataset, or a
    record no longer in it, keeps only the sheet's own columns."""
    import asyncio
    import logging

    from sqlalchemy import text

    by_version: dict[str, list[dict]] = {}
    for r in rows:
        if r.get(version_key) and r.get("record_key"):
            by_version.setdefault(str(r[version_key]), []).append(r)
    for vid, rs in by_version.items():
        path = (await db.execute(text(
            "SELECT COALESCE(metadata->>'dataset_path', metadata->>'parquet_path') FROM analysis_versions "
            "WHERE id = :v AND tenant_id = :t"), {"v": vid, "t": str(tenant_id)})).scalar()
        if not path:
            continue
        grains: dict[str, str] = {}
        if any(not r.get(grain_key) for r in rs):
            res = await db.execute(text(
                "SELECT DISTINCT ON (record_key) record_key, grain FROM finding_records "
                "WHERE tenant_id = :t AND version_id = :v AND record_key = ANY(:k) AND grain IS NOT NULL "
                "ORDER BY record_key"),
                {"t": str(tenant_id), "v": vid, "k": sorted({str(r["record_key"]) for r in rs})})
            grains = {str(a): str(b) for a, b in res.all()}
        grain_of = {id(r): str(r.get(grain_key) or grains.get(str(r["record_key"])) or "") for r in rs}
        wanted: dict[str, set[str]] = {}
        for r in rs:
            if grain_of[id(r)]:
                wanted.setdefault(grain_of[id(r)], set()).add(str(r["record_key"]))
        if not wanted:
            continue
        try:
            _, found = await asyncio.to_thread(read_records, str(path), wanted)
        except Exception as exc:  # the sheet still exports with its own columns
            logging.getLogger(__name__).warning("full record read failed for version %s: %s", vid, exc)
            continue
        for r in rs:
            rec = found.get((grain_of[id(r)], str(r["record_key"])))
            if rec:
                r.update({REC + c: v for c, v in rec.items()})
    return record_specs(rows)


# The sheet's stamp: a hidden sheet of key/value rows that ties a fix sheet to the runs it was exported from, and a
# per-row check over each row's ids, both signed with a tenant secret. The import (api/routes/work.py import_sheet)
# refuses a stamp that was changed, a sheet from another run and a row whose ids were edited.
META_SHEET = "_meridian"
META_FORMAT = 1
ROW_CHECK = "Row check"
# Hidden column on a row that stands for other checks with the same logic on the same field: "<module>|<check>;...#mac".
ALSO_FIXES = "Also fixes"
# The columns the import reads; the schema hash covers them in sheet order, so a removed or renamed one is caught.
IMPORT_HEADERS = ("New value", "Decision", "Reason", "Object", "Record", "Check", ROW_CHECK)


def _mac(key: bytes, text: str) -> str:
    import hashlib
    import hmac

    return hmac.new(key, text.encode(), hashlib.sha256).hexdigest()


def row_check(key: bytes, run: object, module: object, record_key: object, check_id: object) -> str:
    """A row's signature over its run and ids: a changed Object, Record or Check no longer matches."""
    return _mac(key, f"row|{run}|{module}|{record_key}|{check_id}")[:20]


def also_fixes(key: bytes, row_sig: str, siblings: list[tuple[str, str]]) -> str:
    """The hidden Also fixes cell: the sibling (module, check) pairs, signed over the row's own Row check."""
    body = ";".join(f"{m}|{c}" for m, c in siblings)
    return f"{body}#{_mac(key, f'sib|{row_sig}|{body}')[:20]}" if body else ""


def read_also_fixes(key: bytes, row_sig: str, cell: object) -> Optional[list[tuple[str, str]]]:
    """The sibling pairs of a signed Also fixes cell, [] when empty, None when the cell was changed."""
    text = str(cell or "").strip()
    if not text:
        return []
    body, _, mac = text.rpartition("#")
    if not body or mac != _mac(key, f"sib|{row_sig}|{body}")[:20]:
        return None
    return [tuple(x.split("|", 1)) for x in body.split(";")]  # type: ignore[misc]


def schema_hash(headers: Iterable[object]) -> str:
    """A hash of the import's columns in sheet order."""
    import hashlib

    seen = [str(h or "").strip() for h in headers if str(h or "").strip() in IMPORT_HEADERS]
    return hashlib.sha256("|".join(seen).encode()).hexdigest()[:20]


def stamp(key: bytes, meta: dict) -> list[dict]:
    """The stamp's rows (key, value as JSON), the last one signing all the others."""
    import json

    rows = [{"key": k, "value": json.dumps(v, sort_keys=True, default=str)} for k, v in sorted(meta.items())]
    return rows + [{"key": "sig", "value": _mac(key, "|".join(f"{r['key']}={r['value']}" for r in rows))}]


def read_stamp(key: bytes, wb) -> tuple[Optional[dict], Optional[str]]:
    """(meta, None) for a good stamp, (None, None) when the workbook has none (an older sheet), (None, why) when the
    stamp was changed."""
    import hmac
    import json

    if META_SHEET not in wb.sheetnames:
        return None, None
    rows = [(str(r[0]), "" if len(r) < 2 or r[1] is None else str(r[1]))
            for r in wb[META_SHEET].iter_rows(min_row=2, values_only=True) if r and r[0] is not None]
    sig = dict(rows).get("sig", "")
    body = [r for r in rows if r[0] != "sig"]
    if not hmac.compare_digest(sig, _mac(key, "|".join(f"{k}={v}" for k, v in body))):
        return None, "The sheet's Meridian stamp does not match: it was edited, or the sheet is from another tenant."
    try:
        return {k: json.loads(v) for k, v in body}, None
    except ValueError:
        return None, "The sheet's Meridian stamp could not be read."


def value_check(value: str, allowed: Optional[list[dict]], suggested: Optional[str], authoritative: bool = True) -> str:
    """'ok', 'warn' or 'reject' for a typed New value. The suggestion, and any value when no list is known, is ok.
    Outside the list: 'reject' when the list is authoritative (the rule's own list, the field's domain, or the live
    system's check table), 'warn' when it is only the SAP-standard baseline, which the target system may extend."""
    if not allowed or (suggested not in (None, "") and value == str(suggested)) or value in {str(a["value"]) for a in allowed}:
        return "ok"
    return "reject" if authoritative else "warn"
