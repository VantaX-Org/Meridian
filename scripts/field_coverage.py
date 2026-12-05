"""Field-coverage reports for the licensed objects: which extracted field has which rule.

Scope per object is a fixed list of the object's own master-data tables (below). For each
table the field universe is every field the dictionary knows for it (ECC 6.0 DDIC bundle,
or the SuccessFactors canonical schema), minus the client. "Read" marks the fields the
current extraction plan actually pulls: ``sap.extraction_plan.plan_modules`` with disabled
rules included for ABAP; the whole canonical table for SuccessFactors (the SF connector
selects every mapped property of a table a rule touches).

A rule references a field when ``checks.runner.rule_columns``/``target_columns`` return it,
or when a ``TABLE.FIELD`` token appears in one of its non-prose keys (conditions, filters).
Hand-written and ``.generated.yaml`` rules both count.

Uncovered fields get a rule idea derived from the dictionary metadata (check table, fixed
values, type) unless ``CURATED`` holds a hand-written one; the curated entries are the
"top gaps" list of each report.

Usage::

    python scripts/field_coverage.py           # write docs/field-coverage/*.md
    python scripts/field_coverage.py --check   # exit 1 if any report is stale
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from checks.runner import module_rules, rule_columns, target_columns  # noqa: E402
from sap.ddic import Field, get_dictionary  # noqa: E402

OUT_DIR = ROOT / "docs" / "field-coverage"

OBJECTS: dict[str, dict] = {
    "material_master": {
        "title": "ECC material master",
        "system": "ecc",
        "tables": ["MARA", "MAKT", "MARC", "MARD", "MBEW", "MVKE", "MARM", "MEAN", "MLAN", "MLGN",
                   "MLGT", "MDMA", "MKAL", "QMAT", "CKMLHD", "AUSP", "KSSK", "INOB"],
    },
    "sd_customer_master": {
        "title": "ECC customer master",
        "system": "ecc",
        "tables": ["KNA1", "KNB1", "KNB5", "KNBK", "KNBW", "KNVV", "KNVP", "KNVI", "KNVA", "KNVD",
                   "KNVK", "KNVH", "KNAS", "KNKK", "KNKA", "TIBAN", "ADRC", "ADR2", "ADR3", "ADR6",
                   "UKMBP_CMS", "UKMBP_CMS_SGM", "CVI_CUST_LINK"],
    },
    "business_partner": {
        "title": "ECC business partner",
        "system": "ecc",
        "tables": ["BUT000", "BUT020", "BUT021_FS", "BUT0BK", "BUT0ID", "BUT100", "BUT050", "DFKKBPTAXNUM",
                   "ADRC", "ADR2", "ADR6", "CVI_CUST_LINK", "CVI_VEND_LINK"],
    },
    "employee_central": {
        "title": "SuccessFactors Employee Central",
        "system": "successfactors",
        "tables": ["EMPEMPLOYMENT", "EMPJOBHIST", "PERINFO", "PERADDRESS", "PEREMAIL", "PERPHONE",
                   "PEREMERGENCY", "EMPWORKPERMIT", "EMPGLOBALASSIGNMENT", "EMPJOBRELATIONSHIPS",
                   "PAYMENTINFO", "COMPINFO", "USERACCOUNT", "POSITION", "FOCOMPANY", "FODIVISION",
                   "FOBUSINESSUNIT", "FODEPARTMENT", "FOLOCATION", "FOCOSTCENTER", "FOJOBCODE",
                   "FOEVENTREASON"],
    },
    "compensation": {"title": "SuccessFactors Compensation", "system": "successfactors",
                     "tables": ["COMPINFO", "PAYCOMPNONREC"]},
    "benefits": {"title": "SuccessFactors Benefits", "system": "successfactors",
                 "tables": ["BENEFITENROLLMENT", "DEPENDENT"]},
    "payroll_integration": {"title": "SuccessFactors payroll integration", "system": "successfactors",
                            "tables": ["PAYMENTINFO", "PAYRESULT"]},
    "performance_goals": {"title": "SuccessFactors Performance and Goals", "system": "successfactors",
                          "tables": ["GOALPLAN", "PMREVIEWRESULT"]},
    "succession_planning": {"title": "SuccessFactors Succession", "system": "successfactors",
                            "tables": ["SUCCESSIONCANDIDATE"]},
    "recruiting_onboarding": {"title": "SuccessFactors Recruiting and Onboarding", "system": "successfactors",
                              "tables": ["JOBREQUISITION", "JOBAPPLICATION", "JOBOFFER", "ONBOARDINGCANDIDATEINFO"]},
    "learning_management": {"title": "SuccessFactors Learning", "system": "successfactors",
                            "tables": ["LEARNINGASSIGNMENT", "LEARNINGCOMPLETION"]},
    "time_attendance": {"title": "SuccessFactors Time", "system": "successfactors",
                        "tables": ["TIMESHEET"]},
    "accounts_payable": {"title": "ECC accounts payable", "system": "ecc",
     "tables": ["BSAK", "BSIK", "CVIC_VEND_TO_BP1", "CVIC_VEND_TO_BP2", "CVI_VEND_CT_LINK", "LFA1", "LFAS", "LFB1", "LFB5", "LFBK", "LFM1", "LFM2", "T001S", "T002", "T016", "T077K", "T880", "WYT3"]},
    "accounts_receivable": {"title": "ECC accounts receivable", "system": "ecc",
     "tables": ["BSAD", "BSID", "CVIC_CUST_TO_BP1", "CVIC_CUST_TO_BP2", "CVI_CUST_CT_LINK", "T014", "T077D", "T691A", "UKM_KKBER2SGM"]},
    "ariba_contracts": {"title": "Ariba ariba contracts", "system": "ariba",
     "tables": ["ARIBA_CONTRACT"]},
    "ariba_procurement": {"title": "Ariba ariba procurement", "system": "ariba",
     "tables": ["ARIBA_INVOICE", "ARIBA_PO"]},
    "ariba_spend": {"title": "Ariba ariba spend", "system": "ariba",
     "tables": ["ARIBA_SPEND"]},
    "ariba_supplier": {"title": "Ariba ariba supplier", "system": "ariba",
     "tables": ["ARIBA_SUPPLIER"]},
    "asset_accounting": {"title": "ECC asset accounting", "system": "ecc",
     "tables": ["ANKA", "ANKB", "ANLA", "ANLB", "ANLC", "ANLH", "ANLZ", "T009", "T090NA", "T093", "T093C", "T095", "T095B", "T499S"]},
    "banking_tax": {"title": "ECC banking tax", "system": "ecc",
     "tables": ["BNKA", "LFBW", "T005", "T007A", "T007S", "T012", "T012K", "T035", "T042Z", "T059P", "T059Z", "TCURC"]},
    "batch_management": {"title": "Warehouse batch management", "system": "warehouse",
     "tables": ["MCH1", "MCHB"]},
    "concur_expense": {"title": "Concur concur expense", "system": "concur",
     "tables": ["CONCUR_ENTRY", "CONCUR_REPORT"]},
    "concur_travel": {"title": "Concur concur travel", "system": "concur",
     "tables": ["CONCUR_TRAVEL_REQUEST"]},
    "concur_users": {"title": "Concur concur users", "system": "concur",
     "tables": ["CONCUR_USER"]},
    "controlling": {"title": "ECC controlling", "system": "ecc",
     "tables": ["CEPC", "CSKA", "CSKB", "CSKS", "CSKT", "CSLA", "T001W", "T006", "TKA01", "TKA02", "TKA05"]},
    "cross_system_integration": {"title": "Warehouse cross system integration", "system": "warehouse",
     "tables": ["XSYS"]},
    "deliveries_billing": {"title": "ECC deliveries billing", "system": "ecc",
     "tables": ["LIKP", "LIPS", "TVKO", "VBRK", "VBRP"]},
    "ewms_stock": {"title": "Warehouse ewms stock", "system": "warehouse",
     "tables": ["/SCWM/AQUA", "/SCWM/HUHDR", "/SCWM/LAGP", "/SCWM/T300", "LAGP", "LEIN", "LQUA"]},
    "ewms_transfer_orders": {"title": "Warehouse ewms transfer orders", "system": "warehouse",
     "tables": ["/SCWM/ORDIM_C", "/SCWM/ORDIM_O", "/SCWM/T301", "/SCWM/WHO", "LTAK", "LTAP"]},
    "fi_gl": {"title": "ECC fi gl", "system": "ecc",
     "tables": ["BKPF", "BSEG", "SKA1", "SKAT", "SKB1", "T001", "T003", "T004", "T004F", "T030", "T077S", "TBSL"]},
    "fleet_management": {"title": "Warehouse fleet management", "system": "warehouse",
     "tables": ["FLEET", "FLEET_MASTER"]},
    "grc_compliance": {"title": "Warehouse grc compliance", "system": "warehouse",
     "tables": ["GRACROLE", "GRACROLETYPE", "GRACSODRISK", "GRACSODRISKT", "GRACUSERROLE", "GRFNCCICONNECTOR"]},
    "hcm": {"title": "ECC hcm", "system": "ecc",
     "tables": ["HRP1000", "HRP1001", "PA0000", "PA0001", "PA0002", "PA0003", "PA0006", "PA0007", "PA0008", "PA0009", "PA0014", "PA0015", "PA0105", "PA0185", "T001P", "T500P", "T503Z", "T510", "T510A", "T512Z", "T529A", "T530", "T530E", "T549A", "USR02"]},
    "interface_health": {"title": "ECC interface health", "system": "ecc",
     "tables": ["ARFCSSTATE", "EDIDC", "EDIDS", "TRFCQIN", "TRFCQOUT"]},
    "internal_orders": {"title": "ECC internal orders", "system": "ecc",
     "tables": ["AFKO"]},
    "mdg_master_data": {"title": "Warehouse mdg master data", "system": "warehouse",
     "tables": ["CDHDR", "CDPOS", "USMD110C", "USMD120C", "USMD1213"]},
    "mm_purchasing": {"title": "ECC mm purchasing", "system": "ecc",
     "tables": ["A016", "A017", "A018", "EBAN", "EBKN", "EINA", "EINE", "EKAB", "EKBE", "EKET", "EKKN", "EKKO", "EKPO", "EORD", "EQUK", "EQUP", "MKPF", "RBKP", "RSEG", "T024W", "T16FS"]},
    "plant_maintenance": {"title": "ECC plant maintenance", "system": "ecc",
     "tables": ["AFIH", "CABN", "EQBS", "EQKT", "EQST", "EQUI", "EQUZ", "IFLOT", "IFLOTX", "IHPA", "IHSG", "ILOA", "IMPTT", "IMRG", "KLAH", "MMPT", "MPLA", "MPOS", "PLMZ", "QMIH", "T001L", "T024I", "T356", "T399I"]},
    "production_planning": {"title": "ECC production planning", "system": "ecc",
     "tables": ["CRCA", "CRCO", "CRHD", "CRTX", "KAKO", "MAPL", "MAST", "PLAS", "PLKO", "PLPO", "QDDR", "STAS", "STKO", "STPO", "STZU", "T024F", "T437V", "T460A", "TC24"]},
    "project_system": {"title": "ECC project system", "system": "ecc",
     "tables": ["AFVC", "AUFK", "COBRA", "COBRB", "JCDS", "JEST", "PRHI", "PROJ", "PRPS", "T003O", "T430", "TCJ04"]},
    "quality_management": {"title": "ECC quality management", "system": "ecc",
     "tables": ["PLMK", "QALS", "QAMV", "QAVE", "QINF", "QMEL", "QMFE", "QMSM", "QMTB", "QMUR", "QPAC", "QPAM", "QPCD", "QPGR", "QPMK"]},
    "s4_readiness": {"title": "ECC s4 readiness", "system": "ecc",
     "tables": ["MCHA", "T001K", "T134"]},
    "sd_sales_orders": {"title": "ECC sd sales orders", "system": "ecc",
     "tables": ["A004", "A005", "A304", "A305", "EIKP", "EIPO", "KNMT", "KONA", "KONH", "KONM", "KONP", "NAST", "T052", "T683S", "TNAPR", "TVBVK", "TVTA", "VBAK", "VBAP", "VBEP", "VBKD", "VBPA", "VBUK", "VBUP"]},
    "transport_management": {"title": "Warehouse transport management", "system": "warehouse",
     "tables": ["TVRO", "VTTK", "VTTP"]},
    "wm_interface": {"title": "Warehouse wm interface", "system": "warehouse",
     "tables": ["T300", "T301", "T302", "T333"]},
}

# Hand-written ideas for the biggest gaps: (object, "TABLE.FIELD") -> idea. Listed as the
# report's top gaps, in this order. Every field name here must exist in the dictionary.
CURATED: dict[str, dict[str, str]] = {}

# Fields deliberately left without an enabled rule, each with the reason. Coverage counts them
# as decided, not missing; the guard test (tests/test_field_coverage_complete.py) fails on any
# other field without an enabled rule, and render() fails when an excluded field gains one.
_PA_RESERVED = "SAP-reserved infotype flag or spare field; no business meaning to judge"
_USR02_SECRET = "password hash or history field; never extracted or judged"
EXCLUDED: dict[str, dict[str, str]] = {
    "hcm": {
        **{f"{t}.{f}": _PA_RESERVED
           for t in ("PA0000", "PA0001", "PA0002", "PA0003", "PA0006", "PA0007", "PA0008", "PA0009",
                     "PA0014", "PA0015", "PA0105", "PA0185")
           for f in ("FLAG1", "FLAG2", "FLAG3", "FLAG4", "RESE1", "RESE2")},
        **{f"USR02.{f}": _USR02_SECRET
           for f in ("BCODE", "OCOD1", "BCDA1", "CODV1", "OCOD2", "BCDA2", "CODV2", "OCOD3", "BCDA3",
                     "CODV3", "OCOD4", "BCDA4", "CODV4", "OCOD5", "BCDA5", "CODV5", "CODVN", "PASSCODE",
                     "RESERVED", "PWDHISTORY", "PWDSALTEDHASH")},
        "PA0003.RRDAF": "payroll driver control date set by the system; any value is valid",
        "PA0003.KOABR": "payroll correction flag set by the system per run; any value is valid",
        "T001P.MOABT": "obsolete personnel-area grouping, not used since release 4.0",
        "T001P.MOTAT": "obsolete personnel-area grouping, not used since release 4.0",
        "T001P.MODSZ": "obsolete personnel-area grouping, not used since release 4.0",
        "T529A.WERKS": "default proposal on the action type; blank is the standard setting",
        "T529A.PERSK": "default proposal on the action type; blank is the standard setting",
    },
    "batch_management": {
        "MCH1.VLWRK": "deactivated in standard SAP (batch-level plant reference, unused)",
        "MCH1.CHAME": "deactivated in standard SAP (batch unit of measure, unused)",
    },
    "ewms_transfer_orders": {
        "/SCWM/ORDIM_O.WHOSEQ": "unbounded sequence number generated by EWM; any value is valid",
    },
    "transport_management": {
        "TVRO.TRAZT": "outdated transit time kept for compatibility; TVRO.TRAZTD replaces it",
        "TVRO.TDVZT": "outdated lead time kept for compatibility; TVRO.TDVZTD replaces it",
    },
    "plant_maintenance": {
        "CABN.ATDIM": "dimension exponent array set by the system from the unit; any value is valid",
        "IMPTT.EXPON": "display exponent of the measuring point; any value is valid",
        "IMPTT.DESIR": "target value of the measuring point; any number is valid",
        "IMRG.READG": "measurement reading in SI units; any number is valid",
        "IMRG.RECDV": "measured value as entered; any number is valid",
    },
    "production_planning": {
        "PLPO.OFFSTB": "start offset of the operation; any signed duration is valid",
        "PLPO.OFFSTE": "end offset of the operation; any signed duration is valid",
    },
    "project_system": {
        "AFVC.WKURS": "exchange rate copied from the rate table at entry; any rate is valid",
        "COBRB.BREST": "settlement remainder flag set by the system; any value is valid",
    },
    "quality_management": {
        f"{t}.KLASMITTE": "class midpoint for classed recording, derived from the class width"
        for t in ("PLMK", "QAMV", "QPMK")
    },
}

PROSE_KEYS = {"message", "why_it_matters", "rule_authority", "sap_impact", "fix_map",
              "record_fix_template", "auto_fix", "valid_values_with_labels", "simplification_item",
              "s4_impact", "s4_area"}
TOKEN = re.compile(r"\b([A-Z][A-Z0-9_]*)\.([A-Z][A-Z0-9_]*)\b")
CLIENT = {"MANDT", "CLIENT", "RCLNT"}
AUDIT_NAMES = {"ERSDA", "ERDAT", "ERNAM", "ERZET", "AEDAT", "AENAM", "LAEDA", "AEZET", "UPDAT",
               "UPTIM", "UPNAM", "CREATED_DATE", "CREATED_BY", "LAST_MODIFIED", "LAST_MODIFIED_BY",
               "CRUSR", "CRDAT", "CRTIM", "CHUSR", "CHDAT", "CHTIM", "TIMESTAMP", "CREATED_AT",
               "CHANGED_AT", "CREATED_ON", "CHANGED_ON", "CREATED_BY_USER", "CHANGED_BY_USER"}
AUDIT_WORDS = ("changed by", "created by", "time stamp", "timestamp", "last changed", "date of last change",
               "name of person who", "time of last change", "change counter", "created on", "changed on",
               "date on which the record was created", "last change")
MAX_IDS = 6


def _scan(value, out: set[str]) -> None:
    if isinstance(value, str):
        out.update(f"{t}.{f}" for t, f in TOKEN.findall(value))
    elif isinstance(value, dict):
        for k, v in value.items():
            _scan(k, out)
            _scan(v, out)
    elif isinstance(value, (list, tuple)):
        for v in value:
            _scan(v, out)


def rule_refs(rule: dict) -> set[str]:
    """Every TABLE.FIELD a rule reads, structurally and from its expressions."""
    refs = set(rule_columns(rule)) | set(target_columns(rule))
    for k, v in rule.items():
        if k not in PROSE_KEYS:
            _scan(v, refs)
    return refs


def _no_rule(f: Field) -> str | None:
    d = (f.description or "").lower()
    if f.name in AUDIT_NAMES or any(w in d for w in AUDIT_WORDS):
        return "no rule: technical audit field (system-set create/change stamp)"
    if f.data_element in {"TIMESTAMP", "TZNTSTMPS", "TZNTSTMPL"}:
        return "no rule: technical timestamp"
    return None


def idea(f: Field, obsolete: str | None) -> str:
    """A verifiable rule idea derived from the field's dictionary metadata."""
    if (nr := _no_rule(f)):
        return nr
    if obsolete:
        return f"S4-prerequisite: table is obsolete in S/4HANA ({obsolete}); check the value is carried to the replacement before conversion"
    if f.key:
        return "mandatory: key field never blank (null_check)"
    if f.picklist:
        return f"domain: value in the tenant picklist `{f.picklist}` (domain_value_check)"
    if f.check_ref:
        return f"domain: value exists in check table `{f.check_ref}` (referential_check)"
    if f.fixed_values:
        vals = sorted(v.low or "' '" for v in f.fixed_values)
        if vals == ["' '", "X"]:
            return "domain: flag is blank or `X`; profile set-rate, then a cross-field rule on what the flag implies"
        shown = ", ".join(vals[:10]) + (" ..." if len(vals) > 10 else "")
        return f"domain: value in DDIC fixed values {{{shown}}} (domain_value_check)"
    t = (f.type or "").upper()
    if t in {"DATS", "DATE", "DATETIME"}:
        return "format: valid date when populated; cross-field ordering against the record's validity dates"
    if t in {"QUAN", "DEC", "CURR", "FLTP", "INT1", "INT2", "INT4", "DECIMAL", "INTEGER"}:
        return "domain: value >= 0 when populated (confirm sign convention before enabling)"
    if t == "NUMC":
        return f"format: digits only, length {f.length}"
    if f.conversion_exit == "ALPHA":
        return "format: ALPHA-converted (numeric values zero-padded)"
    if t == "BOOLEAN":
        return "cross-field: profile true-rate, then a rule on what the flag implies (unverified)"
    return "mandatory-if-used: profile population rate per type/org unit, then a conditional null_check (unverified)"


def _extracted(obj: str, cfg: dict, dictionary) -> set[str]:
    if cfg["system"] == "successfactors":
        return {f"{t}.{n}" for t in cfg["tables"] for n, f in dictionary.table(t).fields.items()
                if f.source and "." in f.source}
    from sap.extraction_plan import plan_modules
    plans = plan_modules([obj], dictionary, include_disabled=True)
    return {f"{t}.{f}" for t, p in plans.items() if t in cfg["tables"] for f in p.fields}


def render(obj: str) -> str:
    cfg = OBJECTS[obj]
    dictionary = get_dictionary("ecc6")
    s4 = get_dictionary("s4hana")
    rules = module_rules(obj)
    by_field: dict[str, list[tuple[str, bool]]] = {}
    for r in rules:
        for ref in rule_refs(r):
            by_field.setdefault(ref, []).append((r["id"], r.get("enabled", True)))
    read = _extracted(obj, cfg, dictionary)
    curated = CURATED.get(obj, {})
    excluded = EXCLUDED.get(obj, {})

    rows, per_table = [], []
    for t in cfg["tables"]:
        table = dictionary.table(t)
        s4t = s4.table(t)
        obsolete = getattr(s4t, "note", None) if s4t is not None and s4t.obsolete_in else None
        n = c = 0
        for name, f in table.fields.items():
            if name in CLIENT:
                continue
            q = f"{t}.{name}"
            ids = sorted({i for i, _ in by_field.get(q, [])})
            enabled = len({i for i, e in by_field.get(q, []) if e})
            n += 1
            c += bool(ids)
            shown = ", ".join(ids[:MAX_IDS]) + (f" +{len(ids) - MAX_IDS} more" if len(ids) > MAX_IDS else "")
            if q in excluded:
                gap = f"excluded: {excluded[q]}"
            elif ids:
                gap = "" if enabled else "only disabled (DDIC-generated) rules; review for enabling"
            else:
                gap = curated.get(q) or idea(f, obsolete)
            rows.append((t, name, f.description or "", len(ids), enabled, shown, q in read, gap))
        per_table.append((t, table.description, n, c))

    stale_gaps = [f"{r[0]}.{r[1]}" for r in rows if r[3] and f"{r[0]}.{r[1]}" in curated]
    if stale_gaps:  # a rule now covers a curated gap: drop it from CURATED
        raise SystemExit(f"CURATED gaps for {obj} are now covered by rules: {stale_gaps}")
    stale_excl = [f"{r[0]}.{r[1]}" for r in rows if r[4] and f"{r[0]}.{r[1]}" in excluded]
    if stale_excl:  # an enabled rule now judges an excluded field: drop it from EXCLUDED
        raise SystemExit(f"EXCLUDED fields for {obj} now have enabled rules: {stale_excl}")
    total = len(rows)
    covered = sum(1 for r in rows if r[3])
    enabled_cov = sum(1 for r in rows if r[4])
    read_rows = [r for r in rows if r[6]]
    no_rule = sum(1 for r in rows if not r[3] and r[7].startswith("no rule"))
    pct = lambda a, b: f"{100 * a / b:.1f}%" if b else "n/a"  # noqa: E731

    out = [
        f"# Field coverage: {cfg['title']}",
        "",
        f"Generated by `scripts/field_coverage.py` from the `{obj}` rule packs (hand-written and "
        "`.generated.yaml`) and the repo dictionaries. Do not edit by hand; rerun the script.",
        "",
        "## Summary",
        "",
        "| Measure | Value |",
        "|---|---|",
        f"| Tables in scope | {len(cfg['tables'])} |",
        f"| Fields extracted (dictionary fields of the in-scope tables, client excluded) | {total} |",
        f"| Fields read by the current extraction plan | {len(read_rows)} |",
        f"| Fields with at least 1 rule | {covered} |",
        f"| **Coverage** | **{pct(covered, total)}** |",
        f"| Fields with at least 1 enabled rule | {enabled_cov} ({pct(enabled_cov, total)}) |",
        f"| Fields deliberately excluded (reason in the gap note) | {len(excluded)} |",
        f"| **Enabled coverage, excluded fields counted as decided** | **{pct(enabled_cov + len(excluded), total)}** |",
        f"| Coverage of fields the plan reads | {pct(sum(1 for r in read_rows if r[3]), len(read_rows))} |",
        f"| Uncovered fields marked \"no rule\" | {no_rule} |",
        f"| Coverage excluding \"no rule\" fields | {pct(covered, total - no_rule)} |",
        "",
        (
            "The SuccessFactors connector reads every mapped property of each canonical table the rules"
            " touch, so every field is read; the gaps below are read but never judged."
            if obj == "employee_central"
            else "The extraction plan reads exactly the fields rules reference, plus keys and join fields,"
            " so coverage of read fields is near 100% by construction. The gap list below is the rest of"
            " each table: fields SAP holds that no rule judges yet, so the plan never reads them."
        ),
        "",
        "| Table | Description | Fields | With rule | Coverage |",
        "|---|---|---|---|---|",
        *(f"| {t} | {d} | {n} | {c} | {pct(c, n)} |" for t, d, n, c in per_table),
        "",
    ]
    if curated:
        out += ["## Top gaps", "", "| # | Field | Rule idea |", "|---|---|---|"]
        out += [f"| {i} | `{q}` | {v} |" for i, (q, v) in enumerate(curated.items(), 1)]
        out.append("")
    out += ["## Fields", "",
            "Read: `y` when the current extraction plan pulls the field. Rules: all / enabled.", ""]
    for t, _, _, _ in per_table:
        out += [f"### {t}", "", "| Table | Field | Description | Read | Rules | Rule IDs | Gap note |",
                "|---|---|---|---|---|---|---|"]
        for tt, name, desc, n, e, shown, rd, gap in rows:
            if tt == t:
                desc = desc.replace("|", "/")
                out.append(f"| {tt} | {name} | {desc} | {'y' if rd else ''} | {n} / {e} | {shown} | {gap} |")
        out.append("")
    return "\n".join(out)


def build() -> dict[Path, str]:
    for obj, fields in EXCLUDED.items():  # exclusions must name in-scope fields
        bad = [q for q in fields if q.split(".")[0] not in OBJECTS[obj]["tables"]]
        if bad:
            raise SystemExit(f"EXCLUDED names fields outside {obj}'s tables: {bad}")
    for obj, fields in CURATED.items():  # curated ideas must name real fields
        d = get_dictionary("ecc6")
        bad = [q for q in fields if d.resolve(q) is None or q.split(".")[0] not in OBJECTS[obj]["tables"]]
        if bad:
            raise SystemExit(f"CURATED names fields outside {obj}'s dictionary scope: {bad}")
    return {OUT_DIR / f"{obj}.md": render(obj) for obj in OBJECTS}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--check", action="store_true", help="exit 1 if any report is stale")
    args = parser.parse_args()
    stale = 0
    for path, text in build().items():
        if path.exists() and path.read_text(encoding="utf-8") == text:
            continue
        if args.check:
            stale += 1
            print(f"stale: {path.relative_to(ROOT)}")
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        print(f"wrote {path.relative_to(ROOT)}")
    if args.check:
        if stale:
            print(f"{stale} field-coverage report(s) out of date; run scripts/field_coverage.py")
            return 1
        print("field-coverage reports are up to date")
    return 0


if __name__ == "__main__":
    sys.exit(main())
