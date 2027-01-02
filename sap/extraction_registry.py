"""SAP Extraction Registry.

Maps every Meridian module to the exact tables, entity sets, or endpoints
needed for data extraction.  Organised by system type so the extraction
engine can look up targets for any (system_type, module) pair.

Usage::

    from sap.extraction_registry import (
        get_extraction_targets,
        get_available_modules,
        get_table_names,
    )

    targets = get_extraction_targets("ecc", "accounts_payable")
    modules = get_available_modules("successfactors")
    tables  = get_table_names("ecc", "material_master", config_only=True)
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Optional

from sap.process_definitions import flow_config_tables as _flow_config_tables


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

@dataclass
class ExtractionTarget:
    """A single table / entity set / endpoint to extract from an SAP system."""

    source: str              # Table name (RFC), entity set (OData), or endpoint path (REST)
    fields: list[str]
    filter: Optional[str] = None
    max_rows: int = 0
    description: str = ""
    is_config: bool = False
    rename_map: dict = field(default_factory=dict)
    from_date: Optional[str] = None  # OData fromDate for effective-dated entities (cloud SAP only). None = current record only.
    # "verified": the source name is backed by a dictionary in this repo (sap/dictionaries DDIC files,
    # canonical/*.yaml). "preview": it is not, so the name may be wrong on a real system. The API
    # lists it with a Preview badge and extraction reports it as preview, never as a verified read.
    status: str = "verified"
    status_reason: str = ""  # one line: why a preview source is not verified

    @property
    def verified(self) -> bool:
        return self.status != PREVIEW


# ---------------------------------------------------------------------------
# Text and classification filters (tenant settings extract.text_languages, extract.class_types; W6 spec 7.3)
# ---------------------------------------------------------------------------

# SAP stores the language key (SPRAS) as one internal character and RFC_READ_TABLE compares the stored value:
# English is 'E'. The ISO form 'EN' matches no row.
DEFAULT_TEXT_LANGUAGES = ["E"]
DEFAULT_CLASS_TYPES = ["001"]
MAX_CODES = 10
_CODE = {"language": re.compile(r"^[A-Za-z0-9]{1,2}$"), "class type": re.compile(r"^[A-Za-z0-9]{3}$")}


def clean_codes(values: object, kind: str) -> list[str]:
    """Upper-cased, de-duplicated codes. ``kind`` is ``language`` (1 or 2 letters or digits) or ``class type`` (exactly 3).
    At most ten, at least one. ValueError otherwise: a code from a setting is never placed in a WHERE clause unchecked."""
    if not isinstance(values, (list, tuple)) or not values:
        raise ValueError(f"Give at least one {kind}.")
    out: list[str] = []
    for v in values:
        if not isinstance(v, str) or not _CODE[kind].match(v.strip()):
            raise ValueError(f"A {kind} is {'one or two' if kind == 'language' else 'exactly three'} letters or digits.")
        if v.strip().upper() not in out:
            out.append(v.strip().upper())
    if len(out) > MAX_CODES:
        raise ValueError(f"At most {MAX_CODES} values.")
    return out


def _in(field_name: str, codes: list[str]) -> str:
    return f"{field_name} = '{codes[0]}'" if len(codes) == 1 else f"{field_name} IN ({', '.join(repr(c) for c in codes)})"


def text_filters(settings: Optional[dict] = None) -> dict[str, str]:
    """The WHERE text of the tables attribute extraction reads, by source: ``MAKT`` (language) and ``AUSP``, ``KSSK``,
    ``KLAH``, ``INOB`` (class type). ``settings`` may hold ``text_languages`` and ``class_types``; a missing or None
    value is the default, which gives the registry's own filters exactly."""
    s = settings or {}
    langs = clean_codes(s["text_languages"], "language") if s.get("text_languages") is not None else DEFAULT_TEXT_LANGUAGES
    klart = _in("KLART", clean_codes(s["class_types"], "class type") if s.get("class_types") is not None else DEFAULT_CLASS_TYPES)
    return {"MAKT": _in("SPRAS", langs), "AUSP": klart, "KSSK": klart, "KLAH": klart, "INOB": f"{klart} AND OBTAB = 'MARA'"}


_TF = text_filters()


PREVIEW = "preview"
_NO_SF_BACKING = "is not in canonical/successfactors.yaml or any SF entity this repo reads"
_NO_DDIC_BACKING = "is not in the ECC/EWM DDIC dictionaries"
_NO_REST_BACKING = "no SAP API in this repo documents this REST path"


# ============================================================================
# ECC extractions  (also used for s4hana_onprem and s4hana_cloud)
# ============================================================================

ECC_EXTRACTIONS: dict[str, list[ExtractionTarget]] = {
    # ------------------------------------------------------------------
    # Accounts Payable
    # ------------------------------------------------------------------
    "accounts_payable": [
        ExtractionTarget(
            source="LFA1",
            fields=[
                "LIFNR", "LAND1", "NAME1", "NAME2", "ORT01", "PSTLZ",
                "REGIO", "SORTL", "STRAS", "ADRNR", "MCOD1", "KTOKK",
                "LOEVM", "SPERR", "SPERM", "ERDAT", "ERNAM", "STCD1",
                "STCD2",
            ],
            description="Vendor general data",
        ),
        ExtractionTarget(
            source="LFB1",
            fields=[
                "LIFNR", "BUKRS", "AKONT", "ZTERM", "ZWELS", "ZAHLS",
                "FDGRV", "LOEVM", "SPERR", "REPRF", "TOGRU", "HBKID",
            ],
            description="Vendor company code data",
        ),
        ExtractionTarget(
            source="T077Y",
            fields=["KTOKK", "TXT30"],
            description="Vendor account groups",
            is_config=True,
        ),
        ExtractionTarget(
            source="T077K",
            fields=["KTOKK", "NUMKR"],
            description="Vendor account groups and their number ranges",
            is_config=True,
        ),
        ExtractionTarget(
            source="NRIV",
            fields=["OBJECT", "SUBOBJECT", "NRRANGENR", "TOYEAR", "FROMNUMBER", "TONUMBER", "NRLEVEL", "EXTERNIND"],
            filter="OBJECT = 'MATERIALNR' OR OBJECT = 'DEBITOR' OR OBJECT = 'KREDITOR' OR OBJECT = 'BU_PARTNER'",
            description="Number range intervals (key and number collision forecast)",
            is_config=True,
        ),
        ExtractionTarget(
            source="T052",
            fields=["ZTERM", "ZTAGG", "ZTAG1", "ZTAG2", "ZTAG3", "TXT30"],
            description="Payment terms",
            is_config=True,
        ),
        ExtractionTarget(
            source="T042Z",
            fields=["ZLSCH", "TEXT1"],
            description="Payment methods",
            is_config=True,
        ),
    ],

    # ------------------------------------------------------------------
    # Accounts Receivable
    # ------------------------------------------------------------------
    "accounts_receivable": [
        ExtractionTarget(
            source="KNA1",
            fields=[
                "KUNNR", "LAND1", "NAME1", "NAME2", "ORT01", "PSTLZ",
                "REGIO", "SORTL", "STRAS", "ADRNR", "KTOKD", "LOEVM",
                "SPERR", "AUFSD", "ERDAT", "ERNAM", "STCD1",
            ],
            description="Customer general data",
        ),
        ExtractionTarget(
            source="KNB1",
            fields=[
                "KUNNR", "BUKRS", "AKONT", "ZTERM", "ZWELS", "FDGRV",
                "LOEVM", "SPERR",
            ],
            description="Customer company code data",
        ),
        ExtractionTarget(
            source="T077D",
            fields=["KTOKD", "NUMKR", "TXT30"],
            description="Customer account groups",
            is_config=True,
        ),
        ExtractionTarget(
            source="NRIV",
            fields=["OBJECT", "SUBOBJECT", "NRRANGENR", "TOYEAR", "FROMNUMBER", "TONUMBER", "NRLEVEL", "EXTERNIND"],
            filter="OBJECT = 'MATERIALNR' OR OBJECT = 'DEBITOR' OR OBJECT = 'KREDITOR' OR OBJECT = 'BU_PARTNER'",
            description="Number range intervals (key and number collision forecast)",
            is_config=True,
        ),
    ],

    # ------------------------------------------------------------------
    # Material Master
    # ------------------------------------------------------------------
    "material_master": [
        ExtractionTarget(
            source="T005",
            fields=["LAND1"],
            description="Countries",
            is_config=True,
        ),
        ExtractionTarget(
            source="T005T",
            fields=["SPRAS", "LAND1", "LANDX", "NATIO"],
            description="Country names (by language)",
            is_config=True,
        ),
        ExtractionTarget(
            source="MARA",
            fields=[
                "MATNR", "MTART", "MBRSH", "MATKL", "MEINS", "BRGEW",
                "NTGEW", "GEWEI", "VOLUM", "VOLEH", "BISMT", "PRDHA",
                "LVORM", "ERNAM", "ERSDA", "LAEDA", "VPSTA",
                # free-text fields and measures read by attribute extraction (W5 spec 6.1, 6.2)
                "GROES", "WRKST", "NORMT", "FERTH", "ZEINR", "LAENG", "BREIT", "HOEHE", "MEABM",
            ],
            description="Material general data",
        ),
        ExtractionTarget(
            source="MAKT",
            fields=["MATNR", "SPRAS", "MAKTX"],
            filter=_TF["MAKT"],
            description="Material descriptions (English)",
        ),
        # Classification, read by attribute extraction to find gaps (W5 spec 6.2). Class type 001 is the
        # MERIDIAN_ATTR_CLASS_TYPES default; CABN and CAWN have no class type.
        ExtractionTarget(
            source="CABN",
            fields=["ATINN", "ATNAM", "ATFOR", "ANZST", "ANZDZ", "MSEHI", "ATEIN", "ATSON", "ATINT"],
            description="Characteristics",
        ),
        ExtractionTarget(
            source="CAWN",
            fields=["ATINN", "ATZHL", "ATWRT", "ATFLV", "ATFLB"],
            description="Characteristic allowed values",
        ),
        ExtractionTarget(
            source="AUSP",
            fields=["OBJEK", "ATINN", "ATZHL", "MAFID", "KLART", "ATWRT", "ATFLV", "ATFLB"],
            filter=_TF["AUSP"],
            description="Characteristic values of objects",
        ),
        ExtractionTarget(
            source="KSSK",
            fields=["OBJEK", "MAFID", "KLART", "CLINT"],
            filter=_TF["KSSK"],
            description="Object to class assignments",
        ),
        ExtractionTarget(
            source="KLAH",
            fields=["CLINT", "KLART", "CLASS"],
            filter=_TF["KLAH"],
            description="Classes",
        ),
        ExtractionTarget(
            source="INOB",
            fields=["CUOBJ", "KLART", "OBTAB", "OBJEK"],
            filter=_TF["INOB"],
            description="Internal object numbers of materials",
        ),
        ExtractionTarget(
            source="MARC",
            fields=[
                "MATNR", "WERKS", "DISMM", "DISPO", "DISLS", "BESKZ",
                "LGPRO", "LGFSB", "PLIFZ",
            ],
            description="Material plant data",
        ),
        ExtractionTarget(
            source="MBEW",
            fields=[
                "MATNR", "BWKEY", "VPRSV", "VERPR", "STPRS", "BKLAS",
                "LAEPR", "LBKUM",
            ],
            description="Material valuation data",
        ),
        ExtractionTarget(
            source="T134",
            fields=["MTART", "MTBEZ", "NUMKI", "NUMKE", "ENVOP"],
            description="Material types",
            is_config=True,
        ),
        ExtractionTarget(
            source="T023",
            fields=["MATKL"],
            description="Material groups",
            is_config=True,
        ),
        ExtractionTarget(
            source="T023T",
            fields=["SPRAS", "MATKL", "WGBEZ"],
            description="Material group texts (by language)",
            is_config=True,
        ),
        ExtractionTarget(
            source="T006",
            fields=["MSEHI", "DIMID", "ZAEHL", "NENNR", "EXP10", "ADDKO", "ISOCODE", "PRIMARY", "ANDEC"],
            description="Units of measure",
            is_config=True,
        ),
        ExtractionTarget(
            source="T006A",
            fields=["SPRAS", "MSEHI", "MSEHL", "MSEH3", "MSEH6", "MSEHT"],
            description="Unit of measure texts (by language)",
            is_config=True,
        ),
        ExtractionTarget(
            source="T134M",
            fields=["MTART", "BWKEY", "MENGU", "WERTU"],
            description="Material type valuation and quantity updating per valuation area",
            is_config=True,
        ),
        ExtractionTarget(
            source="NRIV",
            fields=["OBJECT", "SUBOBJECT", "NRRANGENR", "TOYEAR", "FROMNUMBER", "TONUMBER", "NRLEVEL", "EXTERNIND"],
            filter="OBJECT = 'MATERIALNR' OR OBJECT = 'DEBITOR' OR OBJECT = 'KREDITOR' OR OBJECT = 'BU_PARTNER'",
            description="Number range intervals (key and number collision forecast)",
            is_config=True,
        ),
    ],

    # ------------------------------------------------------------------
    # Business Partner
    # ------------------------------------------------------------------
    "business_partner": [
        ExtractionTarget(
            source="T005",
            fields=["LAND1"],
            description="Countries",
            is_config=True,
        ),
        ExtractionTarget(
            source="T005T",
            fields=["SPRAS", "LAND1", "LANDX", "NATIO"],
            description="Country names (by language)",
            is_config=True,
        ),
        ExtractionTarget(
            source="BUT000",
            fields=[
                "PARTNER", "BU_TYPE", "BU_GROUP", "TITLE", "NAME_ORG1",
                "NAME_ORG2", "NAME_FIRST", "NAME_LAST", "PARTNER_GUID",
                "XDELE", "XBLCK", "CRDAT", "CRTIM", "CHDAT",
            ],
            description="Business partner general data",
        ),
        ExtractionTarget(
            source="BUT100",
            fields=["PARTNER", "RLTYP", "XDELE", "XBLCK"],
            description="Business partner roles",
        ),
        ExtractionTarget(
            source="ADRC",
            fields=[
                "ADDRNUMBER", "NAME1", "CITY1", "POST_CODE1", "STREET",
                "COUNTRY", "REGION",
            ],
            description="Address data",
        ),
        ExtractionTarget(
            source="ADR6",
            fields=["ADDRNUMBER", "SMTP_ADDR"],
            description="Email addresses",
        ),
        ExtractionTarget(
            source="TB001",
            fields=["BU_GROUP", "NRRNG", "XEXST"],
            description="BP groupings",
            is_config=True,
        ),
        ExtractionTarget(
            source="NRIV",
            fields=["OBJECT", "SUBOBJECT", "NRRANGENR", "TOYEAR", "FROMNUMBER", "TONUMBER", "NRLEVEL", "EXTERNIND"],
            filter="OBJECT = 'MATERIALNR' OR OBJECT = 'DEBITOR' OR OBJECT = 'KREDITOR' OR OBJECT = 'BU_PARTNER'",
            description="Number range intervals (key and number collision forecast)",
            is_config=True,
        ),

        ExtractionTarget(
            source="TB003",
            fields=["ROLE", "ROLECATEGORY"],
            description="BP roles",
            is_config=True,
        ),
        ExtractionTarget(
            source="TBZ9",
            fields=["RELTYP", "RLTP1", "RLTP2"],
            description="BP relationship categories",
            is_config=True,
        ),
    ],

    # ------------------------------------------------------------------
    # FI General Ledger
    # ------------------------------------------------------------------
    "fi_gl": [
        ExtractionTarget(
            source="SKA1",
            fields=[
                "SAKNR", "KTOPL", "XBILK", "GVTYP", "KTOKS",
                "XLOEV", "ERDAT", "ERNAM", "MCOD1",
            ],
            description="GL account master (chart of accounts)",
        ),
        ExtractionTarget(
            source="SKAT",
            fields=["SAKNR", "KTOPL", "SPRAS", "TXT20", "TXT50"],
            filter="SPRAS = 'E'",
            description="GL account descriptions (English)",
        ),
        ExtractionTarget(
            source="SKB1",
            fields=[
                "SAKNR", "BUKRS", "MWSKZ", "XOPVW", "MITKZ",
                "WAERS", "XKRES", "FDLEV", "XINTB", "BEGRU",
                "ZUAWA",
            ],
            description="GL account company code data",
        ),
        ExtractionTarget(
            source="T004",
            fields=["KTOPL", "KTPLB"],
            description="Chart of accounts",
            is_config=True,
        ),
        ExtractionTarget(
            source="T003",
            fields=["BLART", "LTEXT"],
            description="Document types",
            is_config=True,
        ),
    ],

    # ------------------------------------------------------------------
    # MM Purchasing
    # ------------------------------------------------------------------
    "mm_purchasing": [
        ExtractionTarget(
            source="EKKO",
            fields=[
                "EBELN", "BUKRS", "BSTYP", "BSART", "LIFNR", "EKGRP",
                "WAERS", "BEDAT", "KDATB", "KDATE", "LOEKZ", "AEDAT",
            ],
            description="Purchasing document header",
        ),
        ExtractionTarget(
            source="EKPO",
            fields=[
                "EBELN", "EBELP", "MATNR", "WERKS", "LGORT", "MATKL",
                "MENGE", "MEINS", "BPRME", "NETPR", "PEINH", "PSTYP", "KNTTP",
                "LOEKZ", "AEDAT", "NETWR", "UEBTO", "UEBTK", "RETPO",
                "WEPOS", "REPOS", "INFNR",
            ],
            description="Purchasing document item",
        ),
        ExtractionTarget(
            source="EKBE",
            fields=[
                "EBELN", "EBELP", "ZEKKN", "VGABE", "GJAHR", "BELNR",
                "BUZEI", "BUDAT", "MENGE", "BPMNG", "WRBTR", "DMBTR",
                "WAERS", "SHKZG", "LFBNR",
            ],
            description="Purchasing document history",
        ),
        ExtractionTarget(
            source="T161",
            fields=["BSART", "BSTYP", "BATXT"],
            description="Purchasing document types",
            is_config=True,
        ),
    ],

    # ------------------------------------------------------------------
    # HCM (on-premise infotypes) — same modules as SuccessFactors EC/payroll;
    # the extracted tables follow the rules (sap/extraction_plan.py)
    # ------------------------------------------------------------------
    "employee_central": [
        ExtractionTarget(source="PA0000", fields=["PERNR", "BEGDA", "ENDDA", "MASSN", "STAT2"], description="Actions"),
        ExtractionTarget(source="PA0001", fields=["PERNR", "BEGDA", "ENDDA", "BUKRS", "WERKS", "BTRTL", "PERSG",
                                                  "PERSK", "ABKRS", "KOSTL", "PLANS"],
                         description="Organisational assignment"),
        ExtractionTarget(source="PA0002", fields=["PERNR", "BEGDA", "ENDDA", "NACHN", "VORNA", "GBDAT", "PERID"],
                         description="Personal data"),
        ExtractionTarget(source="T582A", fields=["INFTY", "ZEITB"], description="Infotype time constraints",
                         is_config=True),
    ],
    "payroll_integration": [
        ExtractionTarget(source="PA0008", fields=["PERNR", "BEGDA", "ENDDA", "TRFAR", "BSGRD", "WAERS"],
                         description="Basic pay"),
        ExtractionTarget(source="HRPY_RGDIR", fields=["PERNR", "SEQNR", "FPPER", "INPER", "SRTZA", "PAYDT"],
                         description="Payroll results directory"),
        ExtractionTarget(source="ZMERIDIAN_PAYRT", fields=["PERNR", "SEQNR", "LGART", "BETRG", "WAERS"],
                         description="Payroll wage-type totals (customer-installed Z_MERIDIAN_PAYROLL_TOTALS)"),
    ],

    # ------------------------------------------------------------------
    # Asset Accounting
    # ------------------------------------------------------------------
    "asset_accounting": [
        ExtractionTarget(
            source="ANLA",
            fields=[
                "BUKRS", "ANLN1", "ANLN2", "ANLKL", "TXT50", "TXA50",
                "AKTIV", "DEAKT", "ORD41", "ORD42", "ORD43", "ORD44",
                "ERNAM",
            ],
            description="Asset master general data",
        ),
        ExtractionTarget(
            source="ANLB",
            fields=[
                "BUKRS", "ANLN1", "ANLN2", "AFASL", "NDJAR", "AFABG",
            ],
            description="Asset depreciation areas",
        ),
    ],

    # ------------------------------------------------------------------
    # Quality Management
    # ------------------------------------------------------------------
    "quality_management": [
        ExtractionTarget(
            source="QINF",
            fields=["MATNR", "WERK", "LIEFERANT", "ZAEHL", "LOEKZ", "SPERRFKT", "SPERRGRUND", "FREI_DAT", "QSSYSDAT", "BEST_MG", "FREI_MGKZ", "FREI_MNG"],
            description="QINF quality management",
        ),
        ExtractionTarget(
            source="QMAT",
            fields=["MATNR", "WERKS", "ART", "AKTIV", "PPL", "SPROZ", "HPZ", "DYN", "DYNREGEL"],
            description="QMAT quality management",
        ),
        ExtractionTarget(
            source="MAPL",
            fields=["MATNR", "WERKS", "PLNTY", "LOEKZ", "PLNNR", "PLNAL"],
            description="MAPL quality management",
        ),
        ExtractionTarget(
            source="QPMK",
            fields=["LOEKZ", "MKMNR", "VERSION", "DATES", "GUELTIGAB", "TOLERANZUN", "TOLERANZOB", "TOLOBNI", "TOLUNNI", "SOLLWERT", "MASSEINHSW", "CODE9U", "CODEGR9U", "CODE9O", "CODEGR9O"],
            description="QPMK quality management",
        ),
        ExtractionTarget(
            source="QPCD",
            fields=["CODEGRUPPE", "CODE", "INAKTIV", "KATALOGART"],
            description="QPCD quality management",
        ),
        ExtractionTarget(
            source="QPGR",
            fields=["STATUS", "KATALOGART", "CODEGRUPPE", "INAKTIV"],
            description="QPGR quality management",
        ),
        ExtractionTarget(
            source="QPAC",
            fields=["CODE", "KATALOGART", "CODEGRUPPE", "WERKS", "AUSWAHLMGE"],
            description="QPAC quality management",
        ),
        ExtractionTarget(
            source="PLKO",
            fields=["WERKS", "PLNNR", "PLNAL", "PLNTY", "LOEKZ", "KTEXT", "VERWE", "STATU", "ANDAT"],
            description="PLKO quality management",
        ),
        ExtractionTarget(
            source="PLMK",
            fields=["PLNTY", "PLNNR", "VERWMERKM", "PLNKN", "MERKNR", "LOEKZ", "MKVERSION", "GUELTIGAB", "QPMK_REF", "TOLERANZUN", "TOLERANZOB", "TOLOBNI", "MASSEINHSW", "CODE9U", "CODEGR9U", "CODE9O", "CODEGR9O", "KATALGART1", "AUSWMENGE1"],
            description="PLMK quality management",
        ),
        ExtractionTarget(
            source="QMEL",
            fields=["QMDAT", "QMNUM", "QMART", "PHASE", "QMDAB", "KZLOESCH", "LTRMN", "STRMN", "QMCOD", "QMKAT", "QMGRP", "MATNR", "MAWERK", "LIFNUM", "KUNUM"],
            description="QMEL quality management",
        ),
        ExtractionTarget(
            source="QMFE",
            fields=["FECOD", "FEGRP", "QMNUM", "FENUM", "KZLOESCH"],
            description="QMFE quality management",
        ),
        ExtractionTarget(
            source="QMSM",
            fields=["MNCOD", "MNGRP", "QMNUM", "MANUM", "KZLOESCH", "PETER", "ERLDAT"],
            description="QMSM quality management",
        ),
        ExtractionTarget(
            source="QMIH",
            fields=["AUSBS", "AUSVN", "QMNUM"],
            description="QMIH quality management",
        ),
        ExtractionTarget(
            source="QALS",
            fields=["ART", "PRUEFLOS", "HERKUNFT", "MATNR", "WERK"],
            description="QALS quality management",
        ),
    ],

    # ------------------------------------------------------------------
    # HCM Personnel Administration (ECC infotypes + organisational management)
    # ------------------------------------------------------------------
    "hcm": [
        ExtractionTarget(source="PA0000", fields=['PERNR', 'BEGDA', 'ENDDA', 'STAT2'], description="Actions"),
        ExtractionTarget(source="PA0001", fields=['PERNR', 'BEGDA', 'ENDDA', 'ORGEH', 'PLANS', 'STELL', 'ABKRS', 'KOKRS', 'KOSTL', 'BUKRS', 'WERKS', 'BTRTL', 'PERSG', 'PERSK'], description="Organisational assignment"),
        ExtractionTarget(source="PA0002", fields=['PERNR', 'BEGDA', 'ENDDA', 'NACHN', 'VORNA', 'GBDAT', 'PERID', 'GESCH', 'NATIO'], description="Personal data"),
        ExtractionTarget(source="PA0003", fields=['PERNR', 'BEGDA', 'ENDDA', 'ABRSP', 'ABRDT'], description="Payroll status"),
        ExtractionTarget(source="PA0006", fields=['PERNR', 'BEGDA', 'ENDDA', 'SUBTY', 'OBJPS', 'LAND1', 'ORT01', 'PSTLZ'], description="Addresses"),
        ExtractionTarget(source="PA0007", fields=['PERNR', 'BEGDA', 'ENDDA', 'SCHKZ', 'EMPCT', 'TEILK', 'MINTA', 'MAXTA', 'MINWO', 'MAXWO'], description="Planned working time"),
        ExtractionTarget(source="PA0008", fields=['PERNR', 'BEGDA', 'ENDDA', 'SUBTY', 'TRFAR', 'TRFGB', 'TRFGR', 'TRFST', 'WAERS', 'LGA01', 'LGA02', 'LGA03', 'BET01', 'BSGRD'], description="Basic pay"),
        ExtractionTarget(source="PA0009", fields=['PERNR', 'BEGDA', 'ENDDA', 'SUBTY', 'ZLSCH', 'BANKS', 'BANKL', 'BANKN', 'SWIFT'], description="Bank details"),
        ExtractionTarget(source="PA0105", fields=['PERNR', 'BEGDA', 'ENDDA', 'SUBTY', 'USRID'], description="Communication (user link)"),
        ExtractionTarget(source="PA0014", fields=['PERNR', 'BEGDA', 'ENDDA', 'LGART'], description="Recurring payments/deductions"),
        ExtractionTarget(source="PA0015", fields=['PERNR', 'BEGDA', 'ENDDA', 'LGART'], description="Additional payments"),
        ExtractionTarget(source="HRP1000", fields=['PLVAR', 'OTYPE', 'OBJID', 'LANGU', 'BEGDA', 'ENDDA', 'ISTAT', 'STEXT'], description="Organisational objects"),
        ExtractionTarget(source="HRP1001", fields=['PLVAR', 'OTYPE', 'OBJID', 'RSIGN', 'RELAT', 'BEGDA', 'ENDDA', 'SCLAS', 'SOBID', 'PROZT'], description="Organisational relationships"),
        ExtractionTarget(source="CSKS", fields=['KOKRS', 'KOSTL', 'DATBI', 'BUKRS', 'BKZKP'], description="Cost centre master"),
        ExtractionTarget(source="USR02", fields=['BNAME', 'UFLAG', 'GLTGB', 'USTYP'], description="User master logon data"),
        ExtractionTarget(source="BNKA", fields=['BANKS', 'BANKL'], description="Bank master", is_config=True),
        ExtractionTarget(source="T500P", fields=['PERSA', 'BUKRS'], description="Personnel areas", is_config=True),
        ExtractionTarget(source="T001P", fields=['WERKS', 'BTRTL'], description="Personnel subareas", is_config=True),
        ExtractionTarget(source="T503Z", fields=['PERSG', 'PERSK'], description="Employee group / subgroup combinations", is_config=True),
        ExtractionTarget(source="T549A", fields=['ABKRS'], description="Payroll areas", is_config=True),
        ExtractionTarget(source="T510A", fields=['MOLGA', 'TRFAR'], description="Pay scale types", is_config=True),
        ExtractionTarget(source="T510", fields=['MOLGA', 'TRFAR', 'TRFGB', 'TRFGR', 'TRFST'], description="Pay scale groups and levels", is_config=True),
        ExtractionTarget(source="T512Z", fields=['MOLGA', 'LGART', 'INFTY'], description="Wage types permitted per infotype", is_config=True),
        ExtractionTarget(source="TCURC", fields=['WAERS'], description="Currency codes", is_config=True),
    ],

    # ------------------------------------------------------------------
    # Plant Maintenance
    # ------------------------------------------------------------------
    "plant_maintenance": [
        ExtractionTarget(
            source="EQUI",
            fields=[
                "EQUNR", "EQTYP", "EQART", "HERST", "SWERK", "STORT",
                "BRGEW", "GEWEI", "ANSDT", "ERDAT", "ERNAM", "AEDAT",
                "INBDT", "GEWRK",
            ],
            description="Equipment master",
        ),
        ExtractionTarget(
            source="IFLOT",
            fields=[
                "TPLNR", "FLTYP", "IWERK", "STORT", "BEBER",
                "ERDAT", "ERNAM", "AEDAT",
            ],
            description="Functional location master",
        ),
    ],

    # ------------------------------------------------------------------
    # Production Planning
    # ------------------------------------------------------------------
    "production_planning": [
        ExtractionTarget(
            source="PLKO",
            fields=["PLNNR", "PLNTY", "PLNAL", "WERKS", "KTEXT", "STATU", "VERWE", "LOEKZ", "ANNAM", "ANDAT"],
            description="Routing / task list header",
        ),
        ExtractionTarget(
            source="STKO",
            fields=["STLNR", "STLTY", "STLAN", "STLAL", "BMENG", "ERNAM", "ERDAT"],
            description="BOM header",
        ),
        ExtractionTarget(
            source="STPO",
            fields=["STLNR", "STLKN", "IDNRK", "MENGE", "MEINS", "POSTP", "POSNR"],
            description="BOM items",
        ),
        ExtractionTarget(
            source="CRHD",
            fields=["OBJID", "OBJTY", "ARBPL", "WERKS", "VERWE", "ERNAM", "ERDAT"],
            description="Work center header",
        ),
    ],

    # ------------------------------------------------------------------
    # Project System and internal orders
    # ------------------------------------------------------------------
    "project_system": [
        ExtractionTarget(
            source="PROJ",
            fields=["LOEVM", "PLFAZ", "PLSEZ", "POST1", "PRCTR", "PSPID", "PSPNR", "PWHIE", "VBUKR", "VERNR", "VKOKR"],
            description="Project definition",
        ),
        ExtractionTarget(
            source="PRPS",
            fields=["BELKZ", "FAKKZ", "FKSTL", "LOEVM", "OBJNR", "PBUKR", "PKOKR", "PLAKZ", "POSID", "POST1", "PRCTR", "PSPHI", "PSPNR", "STUFE", "VERNR"],
            description="WBS element master",
        ),
        ExtractionTarget(
            source="PRHI",
            fields=["DOWN", "POSNR", "PSPHI", "UP"],
            description="WBS hierarchy",
        ),
        ExtractionTarget(
            source="AUFK",
            fields=["AEDAT", "ASTKZ", "AUART", "AUFNR", "AUTYP", "BUKRS", "ERDAT", "IDAT1", "IDAT2", "IDAT3", "KOKRS", "KOSTV", "KTEXT", "LOEKZ", "OBJNR", "PDAT1", "PDAT2", "PDAT3", "PHAS1", "PHAS2", "PHAS3", "PRCTR", "PSPEL", "STDAT"],
            description="Order master (internal / maintenance / production)",
        ),
        ExtractionTarget(
            source="COBRA",
            fields=["APROF", "OBJNR"],
            description="Settlement header",
        ),
        ExtractionTarget(
            source="COBRB",
            fields=["AUFNR", "KOKRS", "KOSTL", "LFDNR", "OBJNR", "PERBZ", "PROZS", "PS_PSP_PNR"],
            description="Settlement distribution rules",
        ),
        ExtractionTarget(
            source="T003O",
            fields=["AUART", "AUTYP"],
            description="Order types",
            is_config=True,
        ),
        ExtractionTarget(
            source="TCJ04",
            fields=["VERNR"],
            description="Persons responsible",
            is_config=True,
        ),
        ExtractionTarget(
            source="TKA01",
            fields=["KOKRS"],
            description="Controlling areas",
            is_config=True,
        ),
        ExtractionTarget(
            source="TKA02",
            fields=["BUKRS", "KOKRS"],
            description="Company code to controlling area assignment",
            is_config=True,
        ),
        ExtractionTarget(
            source="T001",
            fields=["BUKRS", "SPRAS"],
            description="Company codes",
            is_config=True,
        ),
        ExtractionTarget(
            source="CEPC",
            fields=["KOKRS", "PRCTR"],
            description="Profit centres",
            is_config=True,
        ),
        ExtractionTarget(
            source="CSKS",
            fields=["KOKRS", "KOSTL"],
            description="Cost centres",
            is_config=True,
        ),
    ],

    # ------------------------------------------------------------------
    # SD Customer Master
    # ------------------------------------------------------------------
    "sd_customer_master": [
        ExtractionTarget(
            source="T052",
            fields=["ZTERM", "ZTAGG", "ZTAG1", "ZTAG2", "ZTAG3"],
            description="Payment terms",
            is_config=True,
        ),
        ExtractionTarget(
            source="T052U",
            fields=["SPRAS", "ZTERM", "ZTAGG", "TEXT1"],
            description="Payment term texts (by language and day limit)",
            is_config=True,
        ),
        ExtractionTarget(
            source="T005",
            fields=["LAND1"],
            description="Countries",
            is_config=True,
        ),
        ExtractionTarget(
            source="T005T",
            fields=["SPRAS", "LAND1", "LANDX", "NATIO"],
            description="Country names (by language)",
            is_config=True,
        ),
        ExtractionTarget(
            source="KNA1",
            fields=[
                "KUNNR", "LAND1", "NAME1", "NAME2", "ORT01", "PSTLZ",
                "REGIO", "SORTL", "STRAS", "ADRNR", "KTOKD", "LOEVM",
                "SPERR", "AUFSD", "ERDAT", "ERNAM", "STCD1",
            ],
            description="Customer general data",
        ),
        ExtractionTarget(
            source="KNVV",
            fields=[
                "KUNNR", "VKORG", "VTWEG", "SPART", "KDGRP", "BZIRK",
                "WAERS", "KZAZU", "VWERK", "INCO1", "ZTERM", "AUFSD", "LIFSD",
            ],
            description="Customer sales area data",
        ),
    ],

    # ------------------------------------------------------------------
    # SD Sales Orders
    # ------------------------------------------------------------------
    "sd_sales_orders": [
        ExtractionTarget(
            source="VBAK",
            fields=[
                "VBELN", "AUART", "VKORG", "VTWEG", "SPART", "KUNNR",
                "BSTNK", "ERDAT", "ERNAM", "NETWR", "WAERK", "VBTYP",
                "LIFSK", "FAKSK",
            ],
            description="Sales document header",
        ),
        ExtractionTarget(
            source="VBAP",
            fields=[
                "VBELN", "POSNR", "MATNR", "WERKS", "LGORT", "KWMENG",
                "VRKME", "NETWR", "WAERK", "PSTYV", "ABGRU",
            ],
            description="Sales document item",
        ),
    ],

    # ------------------------------------------------------------------
    # Process discovery (variant discovery). Document type + date columns
    # only, last 12 months of each header (days_ago:365, the registry's
    # window mechanism; the rule-driven plan uses months_ago:12 from
    # sap/dictionaries/extraction_windows.yaml). Config tables are read in full.
    # ------------------------------------------------------------------
    "process_discovery": [
        ExtractionTarget(source="VBRK", fields=["VBELN", "FKART", "FKDAT"], filter="FKDAT >= '{days_ago:365}'",
                         max_rows=500_000, description="Billing document header (type, date)"),
        ExtractionTarget(source="LIKP", fields=["VBELN", "LFART", "ERDAT"], filter="ERDAT >= '{days_ago:365}'",
                         max_rows=500_000, description="Delivery header (type, date)"),
        ExtractionTarget(source="MKPF", fields=["MBLNR", "MJAHR", "BLART", "VGART", "BUDAT"],
                         filter="BUDAT >= '{days_ago:365}'", max_rows=500_000,
                         description="Material document header (type, date)"),
        ExtractionTarget(source="RBKP", fields=["BELNR", "GJAHR", "BLART", "BUDAT"],
                         filter="BUDAT >= '{days_ago:365}'", max_rows=500_000,
                         description="Invoice receipt header (type, date)"),
        ExtractionTarget(source="EBAN", fields=["BANFN", "BNFPO", "BSART", "BADAT"],
                         filter="BADAT >= '{days_ago:365}'", max_rows=500_000,
                         description="Purchase requisition (type, date)"),
        ExtractionTarget(source="TVAK", fields=["AUART"], is_config=True, description="Sales document types"),
        ExtractionTarget(source="TVAP", fields=["PSTYV", "PRSFD"], is_config=True, description="Sales document item categories (pricing relevance)"),
        ExtractionTarget(source="T156", fields=["BWART"], is_config=True, description="Movement types"),
        ExtractionTarget(source="TVLK", fields=["LFART"], is_config=True, description="Delivery types"),
        ExtractionTarget(source="TVFK", fields=["FKART"], is_config=True, description="Billing document types"),
        # config tables behind the derived process flows (sap.process_templates probes)
        *[ExtractionTarget(source=t, fields=sorted(f), is_config=True, description="Process flow configuration")
          for t, (f, _m) in sorted(_flow_config_tables().items()) if t not in {"TVAK", "TVAP", "T156", "TVLK", "TVFK"}],
    ],

    # ------------------------------------------------------------------
    # Interface health (IDocs, qRFC/tRFC queues). Windows match
    # sap/dictionaries/extraction_windows.yaml; never read in full.
    # ------------------------------------------------------------------
    "interface_health": [
        ExtractionTarget(
            source="EDIDC",
            fields=[
                "DOCNUM", "STATUS", "DIRECT", "MESTYP", "IDOCTP", "SNDPRN", "SNDPRT",
                "RCVPRN", "RCVPRT", "CREDAT", "CRETIM", "UPDDAT", "UPDTIM", "TEST", "SNDPOR", "RCVPOR",
            ],
            filter="CREDAT >= '{days_ago:90}'",
            max_rows=500_000,
            description="IDoc control record (last 90 days)",
        ),
        ExtractionTarget(
            source="EDIDS",
            fields=["DOCNUM", "COUNTR", "STATUS", "LOGDAT", "LOGTIM", "STAMID", "STAMNO", "STATXT", "STATYP"],
            filter="LOGDAT >= '{days_ago:90}'",
            max_rows=500_000,
            description="IDoc status records (last 90 days)",
        ),
        ExtractionTarget(
            source="TRFCQOUT",
            fields=["QNAME", "DEST", "QSTATE", "QRFCFNAM", "QRFCDATUM", "QRFCUZEIT", "ERRMESS", "NOSEND"],
            filter="QRFCDATUM >= '{days_ago:365}'",
            max_rows=100_000,
            description="qRFC outbound queue entries",
        ),
        ExtractionTarget(
            source="TRFCQIN",
            fields=["QNAME", "DEST", "QSTATE", "QRFCFNAM", "QRFCDATUM", "QRFCUZEIT", "ERRMESS", "RETRYNR"],
            filter="QRFCDATUM >= '{days_ago:365}'",
            max_rows=100_000,
            description="qRFC inbound queue entries",
        ),
        ExtractionTarget(
            source="ARFCSSTATE",
            fields=["ARFCDEST", "ARFCSTATE", "ARFCFNAM", "ARFCDATUM", "ARFCUZEIT", "ARFCMSG"],
            filter="ARFCDATUM >= '{days_ago:365}'",
            max_rows=100_000,
            description="tRFC/qRFC send status",
        ),
    ],

    # ------------------------------------------------------------------
    # S/4 Load Dry-Run (transaction cost analysis)
    # ------------------------------------------------------------------
    "s4_load_sim": [
        ExtractionTarget(
            source="KNVK",
            fields=["PARNR", "KUNNR", "LIFNR", "NAME1"],
            description="Contact persons (customer and vendor)",
        ),
        ExtractionTarget(
            source="KNKK",
            fields=["KUNNR", "KKBER", "KLIMK", "CTLPC"],
            description="Customer credit control data",
        ),
        ExtractionTarget(
            source="MARD",
            fields=["MATNR", "WERKS", "LGORT", "DISKZ"],
            description="Material plant storage location data",
        ),
        ExtractionTarget(
            source="KONV",
            fields=["KNUMV", "KPOSN", "STUNR", "ZAEHK", "KSCHL", "KWERT"],
            description="Document conditions (pricing per sales/purchasing document)",
        ),
        ExtractionTarget(
            source="NAST",
            fields=["KAPPL", "OBJKY", "KSCHL", "PARNR", "PARVW", "VSTAT"],
            description="Output message status",
        ),
        ExtractionTarget(
            source="T001L",
            fields=["WERKS", "LGORT", "DISKZ"],
            description="Storage locations",
            is_config=True,
        ),
    ],

    # ------------------------------------------------------------------
    # Transaction-proven cost (proves cost from live transactions)
    # ------------------------------------------------------------------
    "proven_cost": [
        ExtractionTarget(
            source="EKET",
            fields=["EBELN", "EBELP", "ETENR", "EINDT", "MENGE", "WEMNG"],
            description="Purchase order schedule lines",
        ),
        ExtractionTarget(
            source="EINA",
            fields=["INFNR", "MATNR", "LIFNR", "MEINS"],
            description="Purchasing info record: general data",
        ),
        ExtractionTarget(
            source="EINE",
            fields=["INFNR", "EKORG", "WERKS", "APLFZ", "NETPR", "PEINH"],
            description="Purchasing info record: purchasing organisation data",
        ),
        ExtractionTarget(
            source="MARM",
            fields=["MATNR", "MEINH", "UMREZ", "UMREN"],
            description="Material unit of measure conversions",
        ),
        ExtractionTarget(
            source="RSEG",
            fields=["BELNR", "GJAHR", "BUZEI", "EBELN", "EBELP", "MENGE", "BSTME", "WRBTR"],
            description="Invoice document item (incoming invoice)",
        ),
        ExtractionTarget(
            source="VBUK",
            fields=["VBELN", "CMGST", "LFSTK", "GBSTK"],
            description="Sales document header status",
        ),
        ExtractionTarget(
            source="BSAK",
            fields=["BUKRS", "LIFNR", "GJAHR", "BELNR", "BUZEI", "XBLNR", "WRBTR",
                    "WAERS", "BLDAT", "AUGDT", "SHKZG", "BLART"],
            filter="AUGDT >= '{months_ago:12}'",
            description="Cleared vendor line items",
        ),
    ],
}


# ============================================================================
# SuccessFactors extractions
# ============================================================================

SF_EXTRACTIONS: dict[str, list[ExtractionTarget]] = {
    # ------------------------------------------------------------------
    # Employee Central
    # ------------------------------------------------------------------
    "employee_central": [
        ExtractionTarget(
            source="EmpEmployment",
            fields=[
                "personIdExternal", "userId", "startDate", "endDate",
                "employmentStatus", "hireDate", "originalStartDate",
                "seniorityDate", "jobNumber",
            ],
            description="Employment records",
            rename_map={
                "personIdExternal": "PERSON_ID",
                "userId": "USER_ID",
                "startDate": "START_DATE",
                "endDate": "END_DATE",
                "employmentStatus": "EMP_STATUS",
                "hireDate": "HIRE_DATE",
                "originalStartDate": "ORIGINAL_START_DATE",
                "seniorityDate": "SENIORITY_DATE",
                "jobNumber": "JOB_NUMBER",
            },
        ),
        ExtractionTarget(
            source="PerPersonal",
            fields=[
                "personIdExternal", "firstName", "lastName", "middleName",
                "gender", "dateOfBirth", "nationality", "maritalStatus",
            ],
            description="Personal information",
            rename_map={
                "personIdExternal": "PERSON_ID",
                "firstName": "FIRST_NAME",
                "lastName": "LAST_NAME",
                "middleName": "MIDDLE_NAME",
                "gender": "GENDER",
                "dateOfBirth": "DATE_OF_BIRTH",
                "nationality": "NATIONALITY",
                "maritalStatus": "MARITAL_STATUS",
            },
        ),
        ExtractionTarget(
            source="PerEmail",
            fields=["personIdExternal", "emailType", "emailAddress"],
            description="Email addresses",
        ),
        ExtractionTarget(
            source="PerPhone",
            fields=["personIdExternal", "phoneType", "phoneNumber", "countryCode"],
            description="Phone numbers",
        ),
        ExtractionTarget(
            source="PerNationalId",
            fields=["personIdExternal", "cardType", "nationalId", "country"],
            description="National IDs",
        ),
        ExtractionTarget(
            source="EmpCompensation",
            fields=[
                "userId", "startDate", "payGroup", "payGrade",
                "payType",
            ],
            description="Compensation data",
        ),
        # Config targets
        # I4 (fix round 3, safe-to-ship-as-is per review): none of the FO*
        # targets below set from_date, so SF returns one current row per
        # external code and the current-record assumption built into the
        # rules written against them holds. Add an effective-start-date
        # field to $select and a from_date here only together with a
        # matching key change on the FO canonical tables, or the implicit
        # "current" assumption breaks the same way described for Position
        # (I1) above.
        ExtractionTarget(
            source="FOCompany",
            fields=["externalCode", "name", "country", "currency", "status"],
            description="Company picklist",
            is_config=True,
        ),
        ExtractionTarget(
            source="FODepartment",
            fields=["externalCode", "name", "headOfUnit", "costCenter", "status"],
            description="Department picklist",
            is_config=True,
        ),
        ExtractionTarget(
            source="FOJobCode",
            fields=["externalCode", "name", "grade", "jobFunction", "status",
                    "isFulltimeEmployee", "employeeClass", "regularTemporary"],
            description="Job code picklist",
            is_config=True,
        ),
        ExtractionTarget(
            source="FOLocation",
            fields=["externalCode", "name", "addressLine1", "city", "country", "status",
                    "timezone", "standardHours"],
            description="Location picklist",
            is_config=True,
        ),
        ExtractionTarget(
            source="FOCostCenter",
            fields=["externalCode", "name", "costcenterManager", "status"],
            description="Cost center picklist",
            is_config=True,
        ),
        ExtractionTarget(
            source="FOPayGroup",
            fields=["externalCode", "name", "status"],
            description="Pay group picklist",
            is_config=True,
        ),
        ExtractionTarget(
            source="FOPayGrade",
            fields=["externalCode", "name", "status"],
            description="Pay grade picklist",
            is_config=True,
        ),
        ExtractionTarget(
            source="FOEventReason",
            fields=["externalCode", "name", "event", "status", "emplStatus"],
            description="Event reason picklist",
            is_config=True,
        ),
        ExtractionTarget(
            source="EmpJob",
            fields=[
                "userId", "startDate", "seqNumber", "endDate", "company",
                "businessUnit", "division", "department", "location",
                "costCenter", "jobCode", "position", "managerId",
                "employeeClass", "employmentType", "emplStatus",
                "eventReason", "event", "payGrade", "payGroup",
                "standardHours", "fte", "timezone", "countryOfCompany",
                "isFulltimeEmployee", "workscheduleCode",
                "holidayCalendarCode", "timeTypeProfileCode",
            ],
            description="Job history (every effective-dated record)",
            from_date="1900-01-01",
            rename_map={
                "userId": "USERID", "startDate": "START_DATE",
                "seqNumber": "SEQ_NUMBER", "endDate": "END_DATE",
                "company": "COMPANY", "businessUnit": "BUSINESS_UNIT",
                "division": "DIVISION", "department": "DEPARTMENT",
                "location": "LOCATION", "costCenter": "COST_CENTER",
                "jobCode": "JOB_CODE", "position": "POSITION",
                "managerId": "MANAGER_ID", "employeeClass": "EMPLOYEE_CLASS",
                "employmentType": "EMPLOYMENT_TYPE", "emplStatus": "STATUS",
                "eventReason": "EVENT_REASON", "event": "EVENT",
                "payGrade": "PAY_GRADE", "payGroup": "PAY_GROUP",
                "standardHours": "STANDARD_HOURS", "fte": "FTE",
                "timezone": "TIMEZONE",
                "countryOfCompany": "COUNTRY_OF_COMPANY",
                "isFulltimeEmployee": "IS_FULLTIME",
                "workscheduleCode": "WORK_SCHEDULE",
                "holidayCalendarCode": "HOLIDAY_CALENDAR",
                "timeTypeProfileCode": "TIME_TYPE_PROFILE",
            },
        ),
        ExtractionTarget(
            source="PerPerson",
            fields=["personIdExternal", "dateOfBirth", "countryOfBirth", "placeOfBirth", "perPersonUuid"],
            description="Person bio data (date/place of birth, UUID)",
            rename_map={
                "personIdExternal": "PERSON_ID",
                "dateOfBirth": "DATE_OF_BIRTH",
                "countryOfBirth": "COUNTRY_OF_BIRTH",
                "placeOfBirth": "PLACE_OF_BIRTH",
                "perPersonUuid": "PERSON_UUID",
            },
        ),
        ExtractionTarget(
            source="User",
            fields=[
                "userId", "username", "status", "email", "firstName",
                "lastName", "empId", "hireDate", "department", "division",
                "location", "timeZone", "defaultLocale",
            ],
            description="System user accounts",
            # ponytail: managerId omitted — standard User.managerId is a
            # navigation-only property (manager/userId) and read_entity_set()
            # has no $expand support; add if the connector gains $expand.
            rename_map={
                "userId": "USER_ID", "username": "USERNAME",
                "status": "STATUS", "email": "EMAIL",
                "firstName": "FIRST_NAME", "lastName": "LAST_NAME",
                "empId": "EMP_ID", "hireDate": "HIRE_DATE",
                "department": "DEPARTMENT", "division": "DIVISION",
                "location": "LOCATION", "timeZone": "TIMEZONE",
                "defaultLocale": "DEFAULT_LOCALE",
            },
        ),
        ExtractionTarget(
            source="Position",
            fields=[
                "code", "effectiveStartDate", "effectiveEndDate",
                "effectiveStatus", "externalName_defaultValue", "company",
                "businessUnit", "division", "department", "location",
                "costCenter", "jobCode", "positionCriticality", "vacant",
                "targetFTE", "standardHours", "payGrade",
                "multipleIncumbentsAllowed", "incumbent", "parentPosition/code",
            ],
            description="Positions (position management)",
            # I1 (fix round 3, safe-to-ship-as-is per review): no from_date
            # is set here, so SF returns one current row per position code
            # and POSITION.keys=[CODE] (sap/dictionaries/canonical/
            # successfactors.yaml) does not collide, even though the row
            # also carries effectiveStartDate/effectiveEndDate as if it
            # were effective-dated history. If this target ever gains
            # from_date, POSITION.keys must also gain
            # EFFECTIVE_START_DATE or EC299 (uniqueness on POSITION.CODE)
            # will mass-fire on every position that was ever changed.
            # parentPosition is a navigation to Position, read as
            # parentPosition/code through $expand (ConnectivityManager.
            # _extract_target derives $expand from "nav/prop" fields).
            # incumbent is read as a plain property, as canonical
            # POSITION.INCUMBENT names it; a tenant whose $metadata rejects
            # either has it dropped from $select and the read retried.
            rename_map={
                "code": "CODE", "effectiveStartDate": "EFFECTIVE_START_DATE",
                "effectiveEndDate": "EFFECTIVE_END_DATE",
                "effectiveStatus": "EFFECTIVE_STATUS",
                "externalName_defaultValue": "EXTERNAL_NAME",
                "company": "COMPANY", "businessUnit": "BUSINESS_UNIT",
                "division": "DIVISION", "department": "DEPARTMENT",
                "location": "LOCATION", "costCenter": "COST_CENTER",
                "jobCode": "JOB_CODE",
                "positionCriticality": "CRITICALITY", "vacant": "VACANT",
                "targetFTE": "TARGET_FTE", "standardHours": "STANDARD_HOURS",
                "payGrade": "PAY_GRADE",
                "multipleIncumbentsAllowed": "MULTIPLE_INCUMBENTS",
                "incumbent": "INCUMBENT", "parentPosition/code": "PARENT_POSITION",
            },
        ),
        ExtractionTarget(
            source="PositionMatrixRelationship",
            # Keys and properties as the SAP SF Position Management OData reference
            # names them; no canonical dictionary entry backs them yet.
            fields=["Position_code", "Position_effectiveStartDate",
                    "matrixRelationshipType", "relatedPosition"],
            description="Position matrix relationships",
            status=PREVIEW,
            status_reason=("fields taken from the SF OData reference, not the canonical "
                           "dictionary; confirm against the tenant $metadata"),
        ),
        ExtractionTarget(
            source="PerAddressDEFLT",
            fields=[
                "personIdExternal", "addressType", "startDate", "address1",
                "address2", "city", "state", "zipCode", "country",
            ],
            description="Home addresses",
            rename_map={
                "personIdExternal": "PERSON_ID", "addressType": "ADDRESS_TYPE",
                "startDate": "START_DATE", "address1": "ADDRESS_LINE1",
                "address2": "ADDRESS_LINE2", "city": "CITY",
                "state": "STATE", "zipCode": "ZIPCODE", "country": "COUNTRY",
            },
        ),
        ExtractionTarget(
            source="PerEmergencyContacts",
            fields=["personIdExternal", "name", "relationship", "phone", "email", "primaryFlag"],
            description="Emergency contacts",
            rename_map={
                "personIdExternal": "PERSON_ID", "name": "NAME",
                "relationship": "RELATIONSHIP", "phone": "PHONE",
                "email": "EMAIL", "primaryFlag": "PRIMARY_FLAG",
            },
        ),
        ExtractionTarget(
            source="EmpJobRelationships",
            fields=["userId", "relationshipType", "startDate", "endDate", "relUserId"],
            description="Job relationships (matrix/dotted-line manager, HR partner)",
            rename_map={
                "userId": "USERID", "relationshipType": "RELATIONSHIP_TYPE",
                "startDate": "START_DATE", "endDate": "END_DATE",
                "relUserId": "RELATED_USER_ID",
            },
        ),
        ExtractionTarget(
            source="FOBusinessUnit",
            fields=["externalCode", "status"],
            description="Business unit picklist",
            # ponytail: not is_config=True — that flag feeds
            # sap.config_loader.planned_objects(), which api/services/
            # config_areas.py's area_defs() must also list; this task's
            # scope excludes api/, so this stays a plain extraction target.
            # Upgrade path: flip to is_config=True and add it to that area
            # definition in a task that may touch api/.
        ),
        ExtractionTarget(
            source="FODivision",
            fields=["externalCode", "status"],
            description="Division picklist",
        ),
        # Foundation objects the SF load order needs ahead of Position and Job Data
        # (api/services/migration/load_plan.EC_LOAD_ORDER). Fields are the ones
        # canonical/successfactors.yaml names for each entity; not is_config for the
        # same reason as FOBusinessUnit above.
        ExtractionTarget(
            source="FOJobFunction",
            fields=[
                "externalCode", "effectiveStartDate", "name", "description",
                "effectiveStatus",
            ],
            description="Job function picklist",
            rename_map={
                "externalCode": "EXTERNAL_CODE",
                "effectiveStartDate": "EFFECTIVE_START_DATE",
                "name": "NAME",
                "description": "DESCRIPTION",
                "effectiveStatus": "EFFECTIVE_STATUS",
            },
        ),
        ExtractionTarget(
            source="FOGeozone",
            fields=[
                "externalCode", "startDate", "endDate", "name",
                "description", "status", "adjustmentPercentage",
            ],
            description="Geozone picklist",
            rename_map={
                "externalCode": "EXTERNAL_CODE",
                "startDate": "START_DATE",
                "endDate": "END_DATE",
                "name": "NAME",
                "description": "DESCRIPTION",
                "status": "STATUS",
                "adjustmentPercentage": "ADJUSTMENT_PERCENTAGE",
            },
        ),
        ExtractionTarget(
            source="FOPayRange",
            fields=[
                "externalCode", "status", "minimumPay", "midPoint",
                "maximumPay", "currency", "frequencyCode",
            ],
            description="Pay range picklist",
            rename_map={
                "externalCode": "EXTERNAL_CODE",
                "status": "STATUS",
                "minimumPay": "MINIMUM_PAY",
                "midPoint": "MID_POINT",
                "maximumPay": "MAXIMUM_PAY",
                "currency": "CURRENCY",
                "frequencyCode": "FREQUENCY_CODE",
            },
        ),
        ExtractionTarget(
            source="FOFrequency",
            fields=[
                "externalCode", "name", "description", "annualizationFactor",
            ],
            description="Pay frequency picklist",
            rename_map={
                "externalCode": "EXTERNAL_CODE",
                "name": "NAME",
                "description": "DESCRIPTION",
                "annualizationFactor": "ANNUALIZATION_FACTOR",
            },
        ),
        ExtractionTarget(
            source="FOPayComponent",
            fields=[
                "externalCode", "startDate", "endDate", "name",
                "description", "status", "payComponentType", "isEarning",
                "currency", "payComponentValue", "frequencyCode", "recurring",
                "canOverride", "basePayComponentGroup", "taxTreatment", "legalEntity",
                "target", "maxFractionDigits", "isEndDatedPayment", "selfServiceDescription",
                "displayOnSelfService", "usedForCompPlanning",
            ],
            description="Pay component picklist",
            rename_map={
                "externalCode": "EXTERNAL_CODE",
                "startDate": "START_DATE",
                "endDate": "END_DATE",
                "name": "NAME",
                "description": "DESCRIPTION",
                "status": "STATUS",
                "payComponentType": "PAY_COMPONENT_TYPE",
                "isEarning": "IS_EARNING",
                "currency": "CURRENCY",
                "payComponentValue": "PAY_COMPONENT_VALUE",
                "frequencyCode": "FREQUENCY_CODE",
                "recurring": "RECURRING",
                "canOverride": "CAN_OVERRIDE",
                "basePayComponentGroup": "BASE_PAY_COMPONENT_GROUP",
                "taxTreatment": "TAX_TREATMENT",
                "legalEntity": "LEGAL_ENTITY",
                "target": "TARGET",
                "maxFractionDigits": "MAX_FRACTION_DIGITS",
                "isEndDatedPayment": "IS_END_DATED_PAYMENT",
                "selfServiceDescription": "SELF_SERVICE_DESCRIPTION",
                "displayOnSelfService": "DISPLAY_ON_SELF_SERVICE",
                "usedForCompPlanning": "USED_FOR_COMP_PLANNING",
            },
        ),
        ExtractionTarget(
            source="FOPayComponentGroup",
            fields=[
                "externalCode", "startDate", "endDate", "name",
                "description", "status", "currency", "showOnCompUI",
                "useForComparatioCalc", "useForRangePenetration", "sortOrder", "maxFractionDigits",
                "payComponent",
            ],
            description="Pay component group picklist",
            rename_map={
                "externalCode": "EXTERNAL_CODE",
                "startDate": "START_DATE",
                "endDate": "END_DATE",
                "name": "NAME",
                "description": "DESCRIPTION",
                "status": "STATUS",
                "currency": "CURRENCY",
                "showOnCompUI": "SHOW_ON_COMP_UI",
                "useForComparatioCalc": "USE_FOR_COMPARATIO_CALC",
                "useForRangePenetration": "USE_FOR_RANGE_PENETRATION",
                "sortOrder": "SORT_ORDER",
                "maxFractionDigits": "MAX_FRACTION_DIGITS",
                "payComponent": "PAY_COMPONENT",
            },
        ),
    ],

    # ------------------------------------------------------------------
    # Compensation
    # ------------------------------------------------------------------
    "compensation": [
        ExtractionTarget(
            source="EmpCompensation",
            fields=[
                "userId", "startDate", "payGroup", "payGrade",
                "payType", "eventReason",
            ],
            description="Compensation records",
        ),
        ExtractionTarget(
            source="EmpPayCompRecurring",
            fields=[
                "userId", "startDate", "payComponent", "paycompvalue",
                "currencyCode", "frequency",
            ],
            description="Recurring pay components",
        ),
        ExtractionTarget(
            source="EmpPayCompNonRecurring",
            fields=[
                "userId", "payDate", "payComponent", "paycompvalue",
                "currencyCode",
            ],
            description="Non-recurring pay components",
        ),
    ],

    # ------------------------------------------------------------------
    # Benefits
    # ------------------------------------------------------------------
    "benefits": [
        ExtractionTarget(
            source="BenefitEnrollment",
            fields=[
                "userId", "benefitPlanId", "enrollmentDate", "coverageLevel",
                "dependentId", "status",
            ],
            description="Benefit enrollments",
        ),
    ],

    # ------------------------------------------------------------------
    # Payroll Integration
    # ------------------------------------------------------------------
    "payroll_integration": [
        ExtractionTarget(
            source="EmpPayrollRunResults",
            status=PREVIEW,
            status_reason="EmpPayrollRunResults " + _NO_SF_BACKING,
            fields=[
                "userId", "payPeriod", "payDate", "grossPay",
                "netPay", "currency", "status",
            ],
            description="Payroll run results",
        ),
    ],

    # ------------------------------------------------------------------
    # Performance & Goals
    # ------------------------------------------------------------------
    "performance_goals": [
        ExtractionTarget(
            source="GoalPlanTemplate",
            fields=["goalPlanId", "goalPlanName", "dueDate", "category", "status"],
            description="Goal plan templates",
            is_config=True,
        ),
        ExtractionTarget(
            source="Goal_*",  # one entity set per goal plan (Goal_<planId>), read from the tenant's catalogue
            fields=[
                "userId", "goalId", "name", "metric", "start",
                "due", "status", "weight",
            ],
            description="Individual goals, every goal plan",
        ),
    ],

    # ------------------------------------------------------------------
    # Succession Planning
    # ------------------------------------------------------------------
    "succession_planning": [
        ExtractionTarget(
            source="SuccessionNominee",
            status=PREVIEW,
            status_reason="SuccessionNominee " + _NO_SF_BACKING,
            fields=[
                "nomineeId", "positionId", "readinessRating",
                "rankOrder", "status", "nominatorId",
            ],
            description="Succession nominees",
        ),
        ExtractionTarget(
            source="TrendData_SysOverallPerformance",
            fields=["userId", "startDate", "endDate", "rating", "min", "max", "label", "name", "description"],
            description="Overall performance rating trend",
        ),
        ExtractionTarget(
            source="TrendData_SysOverallPotential",
            fields=["userId", "startDate", "endDate", "rating", "min", "max", "label", "name", "description"],
            description="Overall potential rating trend",
        ),
    ],

    # ------------------------------------------------------------------
    # Recruiting & Onboarding
    # ------------------------------------------------------------------
    "recruiting_onboarding": [
        ExtractionTarget(
            source="JobRequisition",
            fields=[
                "requisitionId", "jobCode", "department", "location",
                "hiringManager", "status", "createdDate",
            ],
            description="Job requisitions",
        ),
        ExtractionTarget(
            source="JobApplication",
            fields=[
                "applicationId", "candidateId", "requisitionId",
                "status", "source", "appliedDate", "lastModifiedDate",
            ],
            description="Job applications",
        ),
    ],

    # ------------------------------------------------------------------
    # Learning Management
    # ------------------------------------------------------------------
    "learning_management": [
        ExtractionTarget(
            source="LearningHistoryV1",
            status=PREVIEW,
            status_reason="LearningHistoryV1 " + _NO_SF_BACKING,
            fields=[
                "userId", "courseId", "courseName", "completionDate",
                "status", "score", "creditHours",
            ],
            description="Learning history",
        ),
    ],

    # ------------------------------------------------------------------
    # Time & Attendance
    # ------------------------------------------------------------------
    "time_attendance": [
        ExtractionTarget(
            source="EmployeeTime",
            fields=[
                "userId", "timeType", "startDate", "endDate",
                "quantityInDays", "quantityInHours", "approvalStatus",
            ],
            description="Employee time records",
        ),
        ExtractionTarget(
            source="TimeType",
            fields=["externalCode", "name", "category", "absenceClass", "status"],
            description="Time type configuration",
            is_config=True,
        ),
        ExtractionTarget(
            source="TimeAccountType",
            fields=["externalCode", "name", "timeAccountType", "unit", "status"],
            description="Time account type configuration",
            is_config=True,
        ),
    ],
}


# ============================================================================
# Concur extractions
# ============================================================================

_SCIM_ENTERPRISE = "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User"  # Identity v4.1 enterprise extension

CONCUR_EXTRACTIONS: dict[str, list[ExtractionTarget]] = {
    # Field names are the JSON properties sap/concur.py requests
    # (CONCUR_MODULE_ENDPOINTS); the canonical views in
    # sap/dictionaries/canonical/concur.yaml name the same property in each
    # field's ``source``. They were camelCase here, matching neither, so the
    # registry and the connector disagreed about every field.
    "concur_expense": [
        ExtractionTarget(
            source="/api/v3.0/expense/reports",
            fields=[
                "ID", "Name", "OwnerLoginID", "OwnerName",
                "ApprovalStatusName", "Total", "CurrencyCode",
                "SubmitDate", "ApprovedDate", "PaymentStatusName",
                "OrgUnit1", "OrgUnit2", "Custom1",
            ],
            description="Expense reports",
        ),
        ExtractionTarget(
            source="/api/v3.0/expense/entries",
            fields=[
                "ID", "ReportID", "ExpenseTypeName", "TransactionAmount",
                "TransactionCurrencyCode", "TransactionDate",
                "VendorDescription", "LocationName", "IsBillable",
                "IsPersonal",
            ],
            description="Expense entries",
        ),
        ExtractionTarget(
            source="/api/v3.0/expense/expensegroupconfigurations",
            fields=["id", "name", "policyId", "isDefault"],
            description="Expense group configurations",
            is_config=True,
        ),
    ],

    # Request v4 and Identity v4.1 replace the decommissioned Request v3.0 and Users v3.0 (sources in
    # sap/concur.py). Nested properties are dotted keys, as sap/concur.py flattens them.
    "concur_travel": [
        ExtractionTarget(
            source="/travelrequest/v4/requests",
            fields=[
                "id", "name", "owner.userName", "approvalStatus.name",
                "approvalStatus.code", "startDate", "endDate",
                "totalPostedAmount.value", "totalPostedAmount.currency", "businessPurpose",
            ],
            description="Travel requests (Request v4, per user)",
        ),
    ],

    "concur_users": [
        ExtractionTarget(
            source="/profile/identity/v4.1/Users",
            fields=[
                "userName", "name.givenName", "name.familyName", "emails.value",
                "active", _SCIM_ENTERPRISE + ".employeeNumber",
                _SCIM_ENTERPRISE + ".department", _SCIM_ENTERPRISE + ".costCenter",
            ],
            description="Concur users (Identity v4.1)",
        ),
    ],
}


# ============================================================================
# Ariba extractions
# ============================================================================

ARIBA_EXTRACTIONS: dict[str, list[ExtractionTarget]] = {
    # The reads sap/ariba.py makes (ARIBA_MODULE_ENDPOINTS), each a public SAP Ariba API, with the property names its
    # guide prints; sap/dictionaries/canonical/ariba.yaml maps them to the canonical fields. The paths used before
    # (/api/sourcing-approval/, /api/contract-compliance/, /api/procurement/, /api/spend-analysis/) were documented
    # nowhere. Contract Workspace Retrieval and Operational Reporting are unverified in sap/interfaces.yaml: their
    # runtime path and response body are not public, so the released policy refuses them.
    "ariba_supplier": [
        ExtractionTarget(
            source="/api/supplierdatapagination/v4/prod/vendorDataRequests",
            fields=[
                "SM Vendor ID", "ERP Vendor ID", "Supplier Name", "Address - Country Code",
                "Address - Region Code", "Address - City", "Registration Status",
                "Qualification Status", "Record Created Date", "Last Update Date",
            ],
            description="Ariba suppliers (Supplier Data API with Pagination)",
        ),
    ],

    "ariba_contracts": [
        ExtractionTarget(
            source="/contractWorkspaces",
            fields=[
                "ContractId", "Title", "ContractStatus", "EffectiveDate",
                "ExpirationDate", "Owner", "Supplier", "Amount",
            ],
            description="Ariba contract workspaces (Contract Workspace Retrieval API)",
        ),
    ],

    "ariba_procurement": [
        ExtractionTarget(
            source="/views/ERPOrder_SAP_updatedRange",
            fields=["UniqueName", "StatusString", "TimeCreated", "TotalCost.Amount", "TotalCost.Currency.UniqueName"],
            description="Purchase orders (Operational Reporting API for Procurement, ERPOrder)",
        ),
        ExtractionTarget(
            source="/views/Invoice_SAP_updatedRange",
            fields=["UniqueName", "StatusString", "TotalCost.Amount", "TotalCost.Currency.UniqueName"],
            description="Supplier invoices (Operational Reporting API for Procurement, Invoice)",
        ),
    ],

    "ariba_spend": [
        ExtractionTarget(
            source="ariba-analytical-reporting:spend",
            # canonical field names (ARIBA_SPEND): no SAP property name is public
            fields=["SPEND_ID", "SUPPLIER", "CATEGORY", "AMOUNT", "CURRENCY_CODE", "PERIOD", "COMPANY_CODE",
                    "COST_CENTER", "REGION"],
            description="Spend analysis records",
            status=PREVIEW,
            status_reason=("no public SAP page names the Analytical Reporting spend fact or its fields; "
                           "not read (sap/ariba.py NO_SPEND_API)"),
        ),
    ],
}


# ============================================================================
# eWMS / extended warehouse extractions
# ============================================================================

EWMS_EXTRACTIONS: dict[str, list[ExtractionTarget]] = {
    # embedded / decentralised EWM: /SCWM/ tables over RFC (namespaced names pass through unchanged)
    "ewms_stock": [
        ExtractionTarget(
            source="/SCWM/AQUA",
            fields=[
                "GUID_PARENT", "GUID_STOCK", "LGNUM", "LGTYP", "LGPLA", "HUIDENT",
                "MATID", "BATCHID", "CHARG", "CAT", "QUAN", "UNIT", "VFDAT", "WDATU",
            ],
            description="EWM available stock (quants)",
        ),
        ExtractionTarget(
            source="/SCWM/LAGP",
            fields=[
                "LGNUM", "LGPLA", "LGTYP", "LGBER", "LPTYP", "SKZUA", "SKZUE", "SKZSI",
                "KZLER", "KZVOL", "ANZLE", "WEIGHT", "MAX_WEIGHT", "UNIT_W", "FCAPA", "MAX_CAPA",
            ],
            description="EWM storage bins",
        ),
        ExtractionTarget(
            source="/SCWM/HUHDR",
            fields=["GUID_HU", "HUIDENT", "TOP", "BOTTOM"],
            description="EWM handling units",
        ),
        ExtractionTarget(source="/SCWM/T300", fields=["LGNUM"], description="EWM warehouse numbers", is_config=True),
        ExtractionTarget(source="/SCWM/T301", fields=["LGNUM", "LGTYP"], description="EWM storage types", is_config=True),
        ExtractionTarget(source="/SCWM/T331", fields=["LGNUM", "LGTYP"], description="EWM storage type control",
                         is_config=True),
    ],

    "ewms_transfer_orders": [
        ExtractionTarget(
            source="/SCWM/ORDIM_O",
            fields=[
                "LGNUM", "TANUM", "TOSTAT", "FLGHUTO", "CREATED_AT", "MATID", "CHARG", "MEINS", "VSOLM",
                "VLTYP", "VLPLA", "VLENR", "NLTYP", "NLPLA", "NLENR", "WHO",
            ],
            description="EWM open warehouse tasks",
        ),
        ExtractionTarget(
            source="/SCWM/ORDIM_C",
            fields=["LGNUM", "TANUM", "TAPOS", "TOSTAT", "CREATED_AT", "CONFIRMED_AT", "VLPLA", "NLPLA"],
            description="EWM confirmed warehouse tasks",
        ),
        ExtractionTarget(source="/SCWM/WHO", fields=["LGNUM", "WHO"], description="EWM warehouse orders"),
        ExtractionTarget(source="/SCWM/T301", fields=["LGNUM", "LGTYP"], description="EWM storage types", is_config=True),
    ],

    "batch_management": [
        ExtractionTarget(
            source="MCH1",
            fields=[
                "MATNR", "CHARG", "WERKS", "HSDAT", "VFDAT",
                "ZUAWA", "LICHA", "ERNAM",
            ],
            description="Batch master",
        ),
    ],

    "wm_interface": [
        ExtractionTarget(
            source="LTBK",
            fields=[
                "LGNUM", "TBNUM", "TBPOS", "MATNR", "WERKS",
                "LGORT", "ANFME", "ALTME",
            ],
            description="WM transfer requirement header",
        ),
    ],

    "grc_compliance": [
        ExtractionTarget(
            source="/api/v1/grc/risks",
            status=PREVIEW,
            status_reason="/api/v1/grc/risks: " + _NO_REST_BACKING,
            fields=[
                "riskId", "riskName", "riskLevel", "controlId",
                "businessProcess", "owner", "status", "lastAssessmentDate",
            ],
            description="GRC risk items",
        ),
    ],

    "fleet_management": [
        ExtractionTarget(
            source="VLCVEHICLE",
            status=PREVIEW,
            status_reason="VLCVEHICLE " + _NO_DDIC_BACKING,
            fields=[
                "VGUID", "LICENSENO", "VEHICLETYPE", "MAKE",
                "MODEL", "YEAR", "STATUS", "ASSIGNEDDRIVER",
            ],
            description="Fleet vehicle master",
        ),
    ],

    "transport_management": [
        ExtractionTarget(
            source="/api/v1/tm/freightorders",
            status=PREVIEW,
            status_reason="/api/v1/tm/freightorders: " + _NO_REST_BACKING,
            fields=[
                "freightOrderId", "carrier", "origin", "destination",
                "shipmentDate", "deliveryDate", "status", "totalWeight",
                "totalVolume",
            ],
            description="Freight orders",
        ),
    ],

    "mdg_master_data": [
        ExtractionTarget(
            source="MDGMATERIAL",
            status=PREVIEW,
            status_reason="MDGMATERIAL " + _NO_DDIC_BACKING,
            fields=[
                "ENTITY_ID", "MATNR", "CHANGE_REQUEST", "CR_STATUS",
                "CREATED_BY", "CREATED_AT", "CHANGED_BY", "CHANGED_AT",
            ],
            description="MDG change requests for materials",
        ),
    ],
}


# ============================================================================
# SAP BTP extractions  (OData entity sets behind a BTP destination)
#
# rename_map maps each OData property to the ECC "TABLE.FIELD" the rules read,
# so BTP data is checked by the same rule pack as RFC data. One table per target.
# ============================================================================

def _btp(entity_set: str, table: str, mapping: dict[str, str], description: str) -> ExtractionTarget:
    return ExtractionTarget(source=entity_set, fields=list(mapping), description=description,
                            rename_map={p: f"{table}.{f}" for p, f in mapping.items()})


BTP_EXTRACTIONS: dict[str, list[ExtractionTarget]] = {
    "business_partner": [
        _btp("A_BusinessPartner", "BUT000", {
            "BusinessPartner": "PARTNER", "BusinessPartnerCategory": "TYPE",
            "BusinessPartnerGrouping": "BU_GROUP", "BusinessPartnerType": "BPKIND",
            "BusinessPartnerUUID": "PARTNER_GUID", "FirstName": "NAME_FIRST", "LastName": "NAME_LAST",
            "OrganizationBPName1": "NAME_ORG1", "GroupBusinessPartnerName1": "NAME_GRP1",
            "SearchTerm1": "BU_SORT1", "FormOfAddress": "TITLE", "CorrespondenceLanguage": "LANGU_CORR",
            "IsNaturalPerson": "NATPERS", "IsMale": "XSEXM", "IsFemale": "XSEXF",
            "IsSexUnknown": "XSEXU", "BirthDate": "BIRTHDT",
            "OrganizationFoundationDate": "FOUND_DAT", "CreationDate": "CRDAT",
            "BusinessPartnerIsBlocked": "XBLCK", "IsMarkedForArchiving": "XDELE",
        }, "Business partner general data"),
        _btp("A_BusinessPartnerAddress", "BUT020", {
            "BusinessPartner": "PARTNER", "AddressID": "ADDRNUMBER",
        }, "Business partner to address link"),
        # ponytail: same entity read twice (BUT020 + ADRC); read once and split if volume matters
        _btp("A_BusinessPartnerAddress", "ADRC", {
            "AddressID": "ADDRNUMBER", "Country": "COUNTRY", "Region": "REGION", "CityName": "CITY1",
            "PostalCode": "POST_CODE1", "StreetName": "STREET", "HouseNumber": "HOUSE_NUM1",
            "Language": "LANGU",
        }, "Business partner addresses"),
        _btp("A_BusinessPartnerTaxNumber", "DFKKBPTAXNUM", {
            "BusinessPartner": "PARTNER", "BPTaxType": "TAXTYPE", "BPTaxNumber": "TAXNUM",
        }, "Business partner tax numbers"),
        _btp("A_BusinessPartnerBank", "BUT0BK", {
            "BusinessPartner": "PARTNER", "BankIdentification": "BKVID", "BankCountryKey": "BANKS",
            "BankNumber": "BANKL", "IBAN": "IBAN",
        }, "Business partner bank details"),
        _btp("A_AddressEmailAddress", "ADR6", {
            "AddressID": "ADDRNUMBER", "EmailAddress": "SMTP_ADDR",
        }, "Business partner e-mail addresses"),
    ],
}


# Process evidence (docs/phase2/W3-process-spec.md section 5.1): an internal extraction, planned by
# sap/extraction_plan._plan_evidence and sealed as a kept snapshot. The registry lists its tables so the preview and
# the licence derivation see them; the fields are the plan's (EVIDENCE_DATA), never a second list.
def _evidence_targets() -> list[ExtractionTarget]:
    from sap.extraction_plan import EVIDENCE_DATA

    return [ExtractionTarget(source=t, fields=sorted(f), description="Process evidence",
                             is_config=(t == "USR02"))
            for t, f in sorted(EVIDENCE_DATA.items())]


ECC_EXTRACTIONS["process_evidence"] = _evidence_targets()


# ============================================================================
# Master mapping: system_type -> extraction dict
# ============================================================================

SYSTEM_EXTRACTIONS: dict[str, dict[str, list[ExtractionTarget]]] = {
    "ecc": ECC_EXTRACTIONS,
    "s4hana_onprem": ECC_EXTRACTIONS,
    "s4hana_cloud": ECC_EXTRACTIONS,
    "successfactors": SF_EXTRACTIONS,
    "concur": CONCUR_EXTRACTIONS,
    "ariba": ARIBA_EXTRACTIONS,
    "ewms": EWMS_EXTRACTIONS,
    "ewm": EWMS_EXTRACTIONS,  # sap_systems.system_type spelling
    "btp": BTP_EXTRACTIONS,
}


# Process discovery, cloud systems (spec §1.2 SFX / ARB / CNQ): subsets of the targets above, same
# source and field names. (frame name, source module, source, fields, months, date property, effective dated)
_PROCESS_EVENT_CLOUD: dict[str, tuple[str, list[tuple[str, str, str, list[str], int, str, bool]]]] = {
    "process_events_sfx": ("successfactors", [
        ("JobRequisition", "recruiting_onboarding", "JobRequisition",
         ["requisitionId", "status", "createdDate", "hiringManager"], 24, "createdDate", False),
        ("JobApplication", "recruiting_onboarding", "JobApplication",
         ["applicationId", "requisitionId", "status", "appliedDate", "lastModifiedDate"], 24, "lastModifiedDate",
         False),
        ("EmpJob", "employee_central", "EmpJob",
         ["userId", "startDate", "seqNumber", "event", "eventReason", "company", "department"], 24, "startDate",
         True),
        ("EmployeeTime", "time_attendance", "EmployeeTime",
         ["userId", "timeType", "startDate", "endDate", "approvalStatus"], 12, "startDate", False),
    ]),
    # Paths and properties follow sap/ariba.py and sap/concur.py (ARIBA_MODULE_ENDPOINTS / CONCUR_MODULE_ENDPOINTS);
    # _PE_NAMES renames each API property to the name the ARB / CNQ builder reads.
    "process_events_arb": ("ariba", [
        ("suppliers", "ariba_supplier", "/api/supplierdatapagination/v4/prod/vendorDataRequests",
         ["SM Vendor ID", "Qualification Status", "Record Created Date"], 24, "Record Created Date", False),
        ("contracts", "ariba_contracts", "/contractWorkspaces",
         ["ContractId", "ContractStatus", "EffectiveDate", "ExpirationDate", "Owner"], 24, "EffectiveDate", False),
        ("purchase_orders", "ariba_procurement", "/views/ERPOrder_SAP_updatedRange",
         ["UniqueName", "StatusString", "TimeCreated"], 24, "TimeCreated", False),
    ]),
    "process_events_cnq": ("concur", [
        ("reports", "concur_expense", "/api/v3.0/expense/reports",
         ["ID", "OwnerLoginID", "SubmitDate", "ApprovalStatusName", "PaymentStatusName"], 24, "SubmitDate", False),
        ("entries", "concur_expense", "/api/v3.0/expense/entries",
         ["ID", "ReportID", "ExpenseTypeName", "TransactionDate"], 24, "TransactionDate", False),
    ]),
}

# API property -> the column the process-discovery builder reads (api/services/process_discovery/builders/arb.py,
# cnq.py). Without it the builders saw none of their columns and produced no Ariba or Concur events.
_PE_NAMES: dict[str, dict[str, str]] = {
    "suppliers": {"SM Vendor ID": "supplierId", "Qualification Status": "qualificationStatus",
                  "Record Created Date": "registrationDate"},
    "contracts": {"ContractId": "contractId", "ContractStatus": "status", "EffectiveDate": "effectiveDate",
                  "ExpirationDate": "expirationDate", "Owner": "owner"},
    "purchase_orders": {"UniqueName": "orderId", "StatusString": "status", "TimeCreated": "createdDate"},
    "reports": {"ID": "reportId", "OwnerLoginID": "ownerLoginId", "SubmitDate": "submitDate",
                "ApprovalStatusName": "approvalStatus", "PaymentStatusName": "paymentStatus"},
    "entries": {"ID": "entryId", "ReportID": "reportId", "ExpenseTypeName": "expenseType",
                "TransactionDate": "transactionDate"},
}


def process_event_targets(system_type: str, module: str, date_from: Optional[str] = None,
                          today: Optional[date] = None) -> list[tuple[str, ExtractionTarget]]:
    """(frame name, target) per entity set of a cloud process-event module.

    SuccessFactors: effective-dated EmpJob gets ``from_date``; the others an OData ``$filter`` on their
    date property. Ariba and Concur connectors take no date argument: the builder applies the window.
    """
    owner, rows = _PROCESS_EVENT_CLOUD.get(module, ("", []))
    if owner != system_type:
        return []
    today = today or date.today()
    out = []
    for name, src_module, source, fields, months, prop, effective in rows:
        base = next(t for t in SYSTEM_EXTRACTIONS[owner][src_module] if t.source == source)
        missing = set(fields) - set(base.fields)
        if missing:
            raise ValueError(f"{source} has no {sorted(missing)} in the registry")
        y, m = today.year, today.month - months
        while m <= 0:
            m, y = m + 12, y - 1
        start = date_from or f"{y:04d}-{m:02d}-{min(today.day, 28):02d}"
        target = replace(base, fields=list(fields), is_config=False, from_date=None, filter=None,
                         rename_map=dict(_PE_NAMES.get(name, base.rename_map)))
        if owner == "successfactors":
            target = replace(target, from_date=start) if effective else \
                replace(target, filter=f"{prop} ge datetime'{start}T00:00:00'")
        out.append((name, target))
    return out


# ============================================================================
# Helper functions
# ============================================================================

def get_extraction_targets(
    system_type: str,
    module: str,
    include_config: bool = True,
) -> list[ExtractionTarget]:
    """Return extraction targets for a given system type and module.

    Args:
        system_type: One of ecc, s4hana_onprem, s4hana_cloud, successfactors,
                     concur, ariba, ewms, btp.
        module:      Module identifier, e.g. ``"accounts_payable"``.
        include_config: If False, config-only targets (``is_config=True``)
                        are excluded from the result.

    Returns:
        List of :class:`ExtractionTarget` instances.  Empty list if the
        system_type or module is unknown.
    """
    extractions = SYSTEM_EXTRACTIONS.get(system_type, {})
    targets = extractions.get(module, [])
    if not include_config:
        targets = [t for t in targets if not t.is_config]
    return targets


def preview_sources(system_type: str, module: Optional[str] = None) -> list[dict]:
    """The unverified (``status="preview"``) sources of a system type, optionally of one module.

    Each entry is ``{"module", "source", "reason"}`` in registry order. The module/object listings
    show them with a Preview badge; extraction logs and reports them as ``preview``.
    """
    extractions = SYSTEM_EXTRACTIONS.get(system_type, {})
    modules = [module] if module is not None else list(extractions)
    return [{"module": m, "source": t.source, "reason": t.status_reason}
            for m in modules for t in extractions.get(m, []) if not t.verified]


def get_available_modules(system_type: str) -> list[str]:
    """Return sorted list of module identifiers available for a system type.

    Args:
        system_type: One of ecc, s4hana_onprem, s4hana_cloud, successfactors,
                     concur, ariba, ewms, btp.

    Returns:
        Sorted list of module name strings.  Empty list if unknown system type.
    """
    extractions = SYSTEM_EXTRACTIONS.get(system_type, {})
    return sorted(extractions.keys())


def get_table_names(
    system_type: str,
    module: str,
    config_only: bool = False,
) -> list[str]:
    """Return table/entity/endpoint names for a system type and module.

    Args:
        system_type: One of ecc, s4hana_onprem, s4hana_cloud, successfactors,
                     concur, ariba, ewms, btp.
        module:      Module identifier.
        config_only: If True, only return sources marked ``is_config=True``.

    Returns:
        List of source name strings (table names, entity sets, or endpoint
        paths) in definition order.
    """
    extractions = SYSTEM_EXTRACTIONS.get(system_type, {})
    targets = extractions.get(module, [])
    if config_only:
        return [t.source for t in targets if t.is_config]
    return [t.source for t in targets]
