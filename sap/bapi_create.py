"""Creating master data in SAP through standard BAPIs (ABAP systems), with the discipline of sap/bapi_writeback.py.

One record at a time, through the connector's ``execute_bapi`` (sap/rfc.py), never pyrfc directly:

  1. plan       which proposed fields a create BAPI carries (``plan_create``); every other field is listed with the
                reason and goes out with the export load file instead. Required fields missing stop the plan.
  2. available  every function the path needs is on the connected system (RFC_GET_FUNCTION_INTERFACE). When one is not,
                nothing is sent: the request ends approved with an export load file and the reason (``unavailable``).
  3. verify     each call's parameters and structure fields against the system's interface (RFC_GET_FUNCTION_INTERFACE,
                DDIF_FIELDINFO_GET), as bapi_writeback.verify_params does; whether TESTRUN exists is read here too.
  4. simulate   TESTRUN = 'X' where the create BAPI has it on this release; otherwise the call without a commit,
                then BAPI_TRANSACTION_ROLLBACK. Nothing is committed when the simulation returns an E or A message.
  5. create     the real calls in one LUW (create, then role and address calls), BAPI_TRANSACTION_COMMIT (WAIT = 'X')
                only when no RETURN of any of them holds an E or A message; otherwise BAPI_TRANSACTION_ROLLBACK. The
                created key (material number, business partner and, under CVI, its customer or vendor) is returned.

Objects:
  material          BAPI_MATERIAL_SAVEDATA: HEADDATA (MATERIAL, MATL_TYPE, IND_SECTOR and the view flags) and the
                    client, plant, storage location, valuation, sales, description, unit and EAN structures of the
                    write-back mapping, plus MATERIALLONGTEXT. ``material_calls`` turns a whole material master (the
                    targets/sap_material.yaml rows) into one call per view record, basic data first. The
                    number is MARA.MATNR when given (external numbering), else BAPI_MATERIAL_GETINTNUMBER
                    (MATERIAL_TYPE, INDUSTRY_SECTOR, REQUIRED_NUMBERS = 1; table MATERIAL_NUMBER-MATERIAL). An internal
                    number is drawn before the simulation (the simulation needs one): a refused simulation leaves a
                    gap in the number range, never a material.
  business_partner  BAPI_BUPA_CREATE_FROM_DATA: PARTNERCATEGORY, PARTNERGROUP, BUSINESSPARTNEREXTERN, CENTRALDATA,
                    CENTRALDATAPERSON / ORGANIZATION / GROUP, ADDRESSDATA (exporting BUSINESSPARTNER); roles named in
                    BUT100.RLTYP by BAPI_BUPA_ROLE_ADD_2 (BUSINESSPARTNER, BUSINESSPARTNERROLE); a release without it
                    exports (the older role BAPI is noAPI in SAP's classification and is not called); the address by BAPI_BUPA_ADDRESS_ADD where the create BAPI has no
                    ADDRESSDATA on this release.
  customer, vendor  the business partner path under customer/vendor integration (CVI): a partner with the role FLCU00
                    (customer) or FLVN00 (vendor), whose general data CVI synchronises to KNA1 / LFA1 in the same LUW;
                    after the commit the customer or vendor number is read from CVI_CUST_LINK / CVI_VEND_LINK. Sales
                    area, company code and purchasing data (KNVV, KNB1, LFB1, LFM1, bank details) are maintained by
                    the CVI classes, which are not remote-enabled: those fields go with the export.

S/4HANA targets (clean-core slice C13). SAP marks BAPI_MATERIAL_SAVEDATA notToBeReleased in its private-cloud file
(successor the RAP business object I_PRODUCTTP_2) and BAPI_MATERIAL_GETINTNUMBER noAPI, and names released APIs for
business partners. On an S/4HANA on-premise target whose Gateway is configured, ``create`` therefore goes through
SAP's released OData APIs instead (``create_released``): API_PRODUCT_SRV, which numbers the product itself (no
GETINTNUMBER; the description goes with the export, as no description entity is mapped), and API_BUSINESS_PARTNER for partners, roles and addresses (customer and vendor through CVI as on the
BAPI path). Every entity set and property is checked against the target's own $metadata first (sap/s4_catalogue.py):
a property the target does not list, or that is not creatable, is not sent and goes with the export, with the reason.
The records go through sap/s4_load.load ($batch, CSRF, one change set per record). SAP documents no test run for
these APIs (s4_load.NO_TEST_RUN), so the simulate step is Meridian's: the $metadata check and the required properties;
nothing is sent when either fails. Under the interface policies ``released`` and ``classic`` an S/4HANA target without
a Gateway is refused with the reason (export); under ``any`` it keeps the BAPIs. ECC keeps its classic BAPIs.

The function, parameter, structure and field names follow SAP's interface documentation. None is taken on trust: steps
2 and 3 check each against the connected system before anything is sent. Logs carry the BAPI, the object and message
types, never a field value.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Optional

from .base import BAPICall, SAPConnectorError
from .bapi_writeback import (
    COMMIT, MATERIAL, ROLLBACK, _lit, _rows, _ReadFailed, build_calls, failed, function_exists, read_interface,
    return_messages, verify_params,
)

logger = logging.getLogger("meridian.sap.create")

GETINTNUMBER = "BAPI_MATERIAL_GETINTNUMBER"
SAVEDATA = "BAPI_MATERIAL_SAVEDATA"
BP_CREATE = "BAPI_BUPA_CREATE_FROM_DATA"
ROLE_ADD_2 = "BAPI_BUPA_ROLE_ADD_2"
ADDRESS_ADD = "BAPI_BUPA_ADDRESS_ADD"

OBJECTS = ("material", "business_partner", "customer", "vendor")
MODULE_OF = {"material": "material_master", "business_partner": "business_partner",
             "customer": "sd_customer_master", "vendor": "accounts_payable"}
CVI_ROLE = {"customer": "FLCU00", "vendor": "FLVN00"}
CVI_LINK = {"customer": ("CVI_CUST_LINK", "CUSTOMER", "KUNNR"), "vendor": ("CVI_VEND_LINK", "VENDOR", "LIFNR")}

# ── material ──────────────────────────────────────────────────────────────────
# Key fields of the material's structures, read from the proposal (never sent as fields of their own).
MATERIAL_KEYS = {"MARC.WERKS": "WERKS", "MBEW.BWKEY": "BWKEY", "MBEW.BWTAR": "BWTAR", "MVKE.VKORG": "VKORG",
                 "MVKE.VTWEG": "VTWEG", "MARM.MEINH": "MEINH", "MAKT.SPRAS": "SPRAS", "MARD.WERKS": "WERKS",
                 "MARD.LGORT": "LGORT", "MEAN.MEINH": "MEINH"}
# Material structures SAVEDATA does not carry here, and why (they go with the export load file / Cockpit object).
MATERIAL_EXPORT_REASON = {
    "MLAN": ("TAXCLASSIFICATIONS needs each slot's tax category (TAX_TYPE_n), which is the destination's TSTL "
             "configuration and not in MLAN; the tax classification goes with the load file"),
    "MLGN": "Warehouse number data (WAREHOUSENUMBERDATA) is not built in this path; it goes with the load file",
    "KSSK": ("Classification is not part of BAPI_MATERIAL_SAVEDATA (SAP uses the classification BAPIs); it goes "
             "with the load file"),
    "AUSP": ("Classification is not part of BAPI_MATERIAL_SAVEDATA (SAP uses the classification BAPIs); it goes "
             "with the load file"),
}
# One SAVEDATA call per view record, in this order (targets/sap_material.yaml load_order); MAKT and MARM rows go into
# the basic-data call (MATERIALDESCRIPTION, UNITSOFMEASURE tables), so units load with the basic data.
MATERIAL_VIEW_ORDER = ("MARC", "MARD", "MVKE", "MBEW", "MEAN")
_HEAD_FROM_MARA = ("MARA.MATNR", "MARA.MTART", "MARA.MBRSH")
LONGTEXT_LINE = 132  # BAPI_MLTX-TEXT_LINE
MATERIAL_HEAD = {"MARA.MTART": "MATL_TYPE", "MARA.MBRSH": "IND_SECTOR"}
MATERIAL_REQUIRED = ("MARA.MTART", "MARA.MBRSH", "MARA.MEINS", "MAKT.MAKTX", "MAKT.SPRAS")

# ── business partner ──────────────────────────────────────────────────────────
# proposal field -> (create BAPI parameter, structure field or None for a scalar parameter)
BP_FIELDS: dict[str, tuple[str, Optional[str]]] = {
    "BUT000.TYPE": ("PARTNERCATEGORY", None), "BUT000.BU_GROUP": ("PARTNERGROUP", None),
    "BUT000.PARTNER": ("BUSINESSPARTNEREXTERN", None),
    "BUT000.BU_SORT1": ("CENTRALDATA", "SEARCHTERM1"), "BUT000.BU_SORT2": ("CENTRALDATA", "SEARCHTERM2"),
    "BUT000.TITLE": ("CENTRALDATA", "TITLE_KEY"),
    "BUT000.NAME_FIRST": ("CENTRALDATAPERSON", "FIRSTNAME"), "BUT000.NAME_LAST": ("CENTRALDATAPERSON", "LASTNAME"),
    "BUT000.BIRTHDT": ("CENTRALDATAPERSON", "BIRTHDATE"), "BUT000.NATIO": ("CENTRALDATAPERSON", "NATIONALITY"),
    "BUT000.LANGU_CORR": ("CENTRALDATAPERSON", "CORRESPONDLANGUAGE"),
    "BUT000.NAME_ORG1": ("CENTRALDATAORGANIZATION", "NAME1"), "BUT000.NAME_ORG2": ("CENTRALDATAORGANIZATION", "NAME2"),
    "BUT000.NAME_ORG3": ("CENTRALDATAORGANIZATION", "NAME3"), "BUT000.NAME_ORG4": ("CENTRALDATAORGANIZATION", "NAME4"),
    "BUT000.NAME_GRP1": ("CENTRALDATAGROUP", "NAMEGROUP1"),
    "ADRC.COUNTRY": ("ADDRESSDATA", "COUNTRY"), "ADRC.REGION": ("ADDRESSDATA", "REGION"),
    "ADRC.LANGU": ("ADDRESSDATA", "LANGU"), "ADRC.CITY1": ("ADDRESSDATA", "CITY"),
    "ADRC.POST_CODE1": ("ADDRESSDATA", "POSTL_COD1"), "ADRC.STREET": ("ADDRESSDATA", "STREET"),
    "ADRC.HOUSE_NUM1": ("ADDRESSDATA", "HOUSE_NO"),
}
# The general data of a customer or vendor, held by its business partner under CVI.
_GENERAL = {"NAME1": "BUT000.NAME_ORG1", "NAME2": "BUT000.NAME_ORG2", "NAME3": "BUT000.NAME_ORG3",
            "NAME4": "BUT000.NAME_ORG4", "SORTL": "BUT000.BU_SORT1", "LAND1": "ADRC.COUNTRY", "REGIO": "ADRC.REGION",
            "ORT01": "ADRC.CITY1", "PSTLZ": "ADRC.POST_CODE1", "STRAS": "ADRC.STREET", "SPRAS": "ADRC.LANGU"}
CVI_ALIASES: dict[str, dict[str, str]] = {
    "customer": {f"KNA1.{k}": v for k, v in _GENERAL.items()},
    "vendor": {f"LFA1.{k}": v for k, v in _GENERAL.items()},
}
CVI_EXPORT_REASON = {
    "customer": ("Sales area and company code data of a customer (KNVV, KNB1) are maintained by the CVI classes "
                 "(CMD_EI_API), which are not remote-enabled; Meridian exports a load file for them"),
    "vendor": ("Company code, purchasing and bank data of a vendor (LFB1, LFM1, LFBK) are maintained by the CVI "
               "classes (VMD_EI_API), which are not remote-enabled; Meridian exports a load file for them"),
}
ROLE_FIELD = "BUT100.RLTYP"


@dataclass
class CreatePlan:
    object: str
    fields: dict[str, Any]                          # TABLE.FIELD -> value the create path carries
    export: list[dict] = field(default_factory=list)  # [{field, reason}] going with the load file instead
    problems: list[str] = field(default_factory=list)  # required fields missing: nothing can be created
    roles: list[str] = field(default_factory=list)   # business partner roles to add
    keys: dict[str, str] = field(default_factory=dict)  # material structure keys (WERKS, SPRAS, ...)

    def as_dict(self) -> dict:
        return {"object": self.object, "fields": sorted(self.fields), "export": self.export, "problems": self.problems,
                "roles": self.roles}


@dataclass
class CreateResult:
    object: str
    key: Optional[str] = None                        # MATNR=... / PARTNER=...[|KUNNR=...|LIFNR=...]
    bapis: list[str] = field(default_factory=list)
    simulated: bool = False
    simulate_messages: list[dict] = field(default_factory=list)
    applied: bool = False
    committed: bool = False
    messages: list[dict] = field(default_factory=list)
    error: Optional[str] = None
    unavailable: Optional[str] = None                # the create path is not on this release: export, and why
    export: list[dict] = field(default_factory=list)
    note: Optional[str] = None

    def as_dict(self) -> dict:
        return {"object": self.object, "key": self.key, "bapis": self.bapis, "simulated": self.simulated,
                "simulate_messages": self.simulate_messages, "applied": self.applied, "committed": self.committed,
                "messages": self.messages, "error": self.error, "unavailable": self.unavailable,
                "export": self.export, "note": self.note}


def _up(f: str) -> str:
    return str(f).strip().upper()


def plan_create(obj: str, payload: dict[str, Any], extend: bool = False) -> CreatePlan:
    """Which proposed fields the create path carries, which go with the export and why, what is missing. Never
    contacts SAP. ``extend`` (material): a further view of a material the basic-data call creates, so only its
    header (number, type, industry sector) is required."""
    if obj not in OBJECTS:
        raise ValueError(f"unknown object {obj}")
    values = {_up(k): v for k, v in payload.items() if v not in (None, "")}
    plan = CreatePlan(object=obj, fields={})
    if obj == "material":
        for f, v in values.items():
            if f in MATERIAL_KEYS:
                plan.keys[MATERIAL_KEYS[f]] = str(v)
            elif f in MATERIAL_HEAD or f == "MARA.MATNR" or f in MATERIAL.fields:
                plan.fields[f] = v
            else:
                plan.export.append({"field": f, "reason": MATERIAL_EXPORT_REASON.get(f.split(".")[0]) or
                                    f"No create mapping for {f} in {SAVEDATA}; it goes with the load file"})
        need = _HEAD_FROM_MARA if extend else MATERIAL_REQUIRED
        plan.problems = [f"{f} is required to {'extend' if extend else 'create'} a material" for f in need
                         if f not in values]
        return plan
    aliases = CVI_ALIASES.get(obj, {})
    for f, v in values.items():
        if f == ROLE_FIELD:
            plan.roles = [r.strip().upper() for r in str(v).replace(";", ",").split(",") if r.strip()]
            continue
        target = aliases.get(f, f)
        if target in BP_FIELDS:
            plan.fields[target] = v
        elif obj in CVI_EXPORT_REASON and f.split(".")[0] not in ("BUT000", "ADRC"):
            plan.export.append({"field": f, "reason": CVI_EXPORT_REASON[obj]})
        else:
            plan.export.append({"field": f, "reason": f"No create mapping for {f} in {BP_CREATE}; it goes with the "
                                                      "load file"})
    if obj in CVI_ROLE:
        plan.fields.setdefault("BUT000.TYPE", "2")
        if CVI_ROLE[obj] not in plan.roles:
            plan.roles.insert(0, CVI_ROLE[obj])
    if "BUT000.TYPE" not in plan.fields:
        plan.problems.append("BUT000.TYPE (1 person, 2 organisation, 3 group) is required to create a business "
                             "partner")
    elif str(plan.fields["BUT000.TYPE"]) == "1" and "BUT000.NAME_LAST" not in plan.fields:
        plan.problems.append("BUT000.NAME_LAST is required to create a person")
    elif str(plan.fields["BUT000.TYPE"]) == "2" and "BUT000.NAME_ORG1" not in plan.fields:
        plan.problems.append(f"{'KNA1.NAME1' if obj == 'customer' else 'LFA1.NAME1' if obj == 'vendor' else 'BUT000.NAME_ORG1'} "
                             "is required to create an organisation")
    return plan


# ── building the calls ────────────────────────────────────────────────────────


def material_call(plan: CreatePlan, number: str) -> dict:
    """BAPI_MATERIAL_SAVEDATA parameters for a new material with number ``number``."""
    keys = {"MATNR": number, **plan.keys}
    if "BWKEY" not in keys and "WERKS" in keys:
        keys["BWKEY"] = keys["WERKS"]
    keys.setdefault("BWTAR", "")
    if "MEINH" not in keys and "MARA.MEINS" in plan.fields:
        keys["MEINH"] = str(plan.fields["MARA.MEINS"])
    record_key = "|".join(f"{k}={v}" for k, v in keys.items())
    changes = {f: v for f, v in plan.fields.items() if f in MATERIAL.fields}
    params = build_calls("material_master", record_key, changes).get(SAVEDATA, {}) if changes else {}
    head = params.setdefault("HEADDATA", {})
    head["MATERIAL"] = number
    for f, hf in MATERIAL_HEAD.items():
        if f in plan.fields:
            head[hf] = str(plan.fields[f])
    head.setdefault("BASIC_VIEW", "X")
    return params


def material_calls(rows: dict[str, list[dict]], texts: Optional[list[dict]] = None) -> dict[str, dict]:
    """The SAVEDATA calls of each material from target-shaped rows ({DDIC table: [{field: value}]}, what
    mapping_packs.to_target gives for targets/sap_material.yaml): {MATNR: {calls: [(view, params)], export, problems}}.

    The first call creates the material from MARA with every MAKT row (MATERIALDESCRIPTION), every MARM row
    (UNITSOFMEASURE/X) and the long texts (MATERIALLONGTEXT, ``texts``: canonical material_text rows, split into lines
    of 132); then one call per plant, storage location, sales area, valuation area and further EAN
    (MATERIAL_VIEW_ORDER), each with the header. A field no structure carries is listed under export with its reason.
    Never contacts SAP; ``create`` does the verify, simulate and commit per call."""
    by: dict[str, dict[str, list[dict]]] = {}
    for table, recs in rows.items():
        for r in recs:
            m = str(r.get("MATNR") or r.get("OBJEK") or "").strip()  # classification rows name it OBJEK
            if m:
                by.setdefault(m, {}).setdefault(table, []).append(r)
    out: dict[str, dict] = {}
    for matnr, tabs in by.items():
        mara = (tabs.get("MARA") or [{}])[0]
        head = {f"MARA.{k}": mara[k] for k in ("MATNR", "MTART", "MBRSH") if mara.get(k)}

        def payload(table: str, rec: dict) -> dict:
            return {**head, **{f"{table}.{k}": v for k, v in rec.items() if k != "MATNR"}}

        makt, marm = tabs.get("MAKT") or [], tabs.get("MARM") or []
        basic = plan_create("material", {**payload("MARA", mara), **(payload("MAKT", makt[0]) if makt else {})})
        entry: dict = {"calls": [], "export": list(basic.export), "problems": list(basic.problems)}
        out[matnr] = entry
        if basic.problems:
            continue
        params = material_call(basic, matnr)
        for table, rec in [("MAKT", r) for r in makt[1:]] + [("MARM", r) for r in marm]:
            extra = plan_create("material", payload(table, rec), extend=True)
            entry["export"] += extra.export
            for p, v in material_call(extra, matnr).items():
                if isinstance(v, list):
                    params.setdefault(p, []).extend(v)
        for t in texts or []:
            if str(t.get("material", "")).strip() != matnr or not t.get("text"):
                continue
            lines = [ln[i:i + LONGTEXT_LINE] or "" for ln in str(t["text"]).split("\n")
                     for i in range(0, max(len(ln), 1), LONGTEXT_LINE)]
            params.setdefault("MATERIALLONGTEXT", []).extend(
                {"APPLOBJECT": "MATERIAL", "TEXT_NAME": matnr, "TEXT_ID": t.get("text_id", ""),
                 "LANGU": t.get("language", ""), "TEXT_LINE": ln} for ln in lines)
        entry["calls"].append(("basic", params))
        for table in MATERIAL_VIEW_ORDER:
            for rec in tabs.get(table) or []:
                plan = plan_create("material", payload(table, rec), extend=True)
                entry["export"] += plan.export
                if plan.problems:
                    entry["problems"] += plan.problems
                elif set(plan.fields) - set(head):
                    entry["calls"].append((table, material_call(plan, matnr)))
        for table in sorted(set(tabs) - {"MARA", "MAKT", "MARM", *MATERIAL_VIEW_ORDER}):
            for rec in tabs[table]:
                entry["export"] += plan_create("material", payload(table, rec), extend=True).export
    return out


def bp_call(plan: CreatePlan, addressdata: bool = True) -> tuple[dict, dict]:
    """(BAPI_BUPA_CREATE_FROM_DATA parameters, ADDRESSDATA for a separate address call when ``addressdata`` is
    False)."""
    p: dict[str, Any] = {}
    address: dict[str, str] = {}
    for f, v in plan.fields.items():
        param, sf = BP_FIELDS[f]
        val = str(v).replace("-", "")[:8] if f == "BUT000.BIRTHDT" else str(v)
        if sf is None:
            p[param] = val
        elif param == "ADDRESSDATA" and not addressdata:
            address[sf] = val
        else:
            p.setdefault(param, {})[sf] = val
    return p, address


# ── running a create ──────────────────────────────────────────────────────────


def _call(conn: Any, bapi: str, params: dict) -> dict:
    r = conn.execute_bapi(BAPICall(bapi, params))
    return r if isinstance(r, dict) else {}


def _verify(conn: Any, calls: list[tuple[str, dict]], cache: dict) -> list[str]:
    problems: list[str] = []
    for bapi, params in calls:
        problems += verify_params(conn, bapi, params, cache)
    return problems


def _missing_functions(conn: Any, names: list[str], cache: dict) -> list[str]:
    return [n for n in names if not function_exists(conn, n, cache)]


Phase = Callable[[str], None]


def create(conn: Any, obj: str, payload: dict[str, Any], *, on_phase: Optional[Phase] = None,
           cache: Optional[dict] = None, system_type: str = "", odata: Any = None) -> CreateResult:
    """Simulate, then create one record. ``on_phase`` is told "committing" just before the commit is sent and
    "committed" after (the caller persists it, so a retry never creates twice). ``system_type``: the target's type;
    ``odata``: its Gateway (S4OnPremODataConnector), which an S/4HANA target creates through (``create_released``).
    See the module docstring."""
    cache = {} if cache is None else cache
    plan = plan_create(obj, payload)
    res = CreateResult(object=obj, export=list(plan.export))
    if plan.problems:
        res.error = "; ".join(plan.problems)
        return res
    phase = on_phase or (lambda _p: None)
    if system_type == "s4hana_onprem":
        if odata is not None:
            return create_released(odata, obj, plan, res, phase)
        policy = getattr(getattr(conn, "interface_guard", None), "policy", "any")
        if policy != "any":
            res.unavailable = NO_GATEWAY.format(policy=policy)
            return res
    try:
        if obj == "material":
            return _create_material(conn, plan, res, phase, cache)
        return _create_partner(conn, obj, plan, res, phase, cache)
    except SAPConnectorError as e:
        res.error = str(e)
        logger.warning("create %s: connector error (%s)", obj, type(e).__name__)
        return res


def _simulate(conn: Any, bapi: str, params: dict, cache: dict, res: CreateResult) -> dict:
    iface = read_interface(conn, bapi, cache)
    if "TESTRUN" in iface.params:
        out = _call(conn, bapi, {**params, "TESTRUN": "X"})
    else:
        out = _call(conn, bapi, params)
        _call(conn, ROLLBACK, {})
    res.simulate_messages += return_messages(out)
    return out


def _commit(conn: Any, res: CreateResult, phase: Phase) -> None:
    if failed(res.messages):
        _call(conn, ROLLBACK, {})
        logger.info("create %s: rolled back (%s)", res.object, ",".join(sorted({m["type"] for m in res.messages})))
        return
    phase("committing")
    commit = return_messages(_call(conn, COMMIT, {"WAIT": "X"}))
    res.messages += commit
    res.committed = not failed(commit)
    if res.committed:
        phase("committed")
    logger.info("create %s via %s: %s", res.object, ",".join(res.bapis), "committed" if res.committed else
                "commit failed")


def _create_material(conn: Any, plan: CreatePlan, res: CreateResult, phase: Phase, cache: dict) -> CreateResult:
    external = str(plan.fields.get("MARA.MATNR") or "").strip()
    needed = [SAVEDATA] + ([] if external else [GETINTNUMBER])
    missing = _missing_functions(conn, needed, cache)
    if missing:
        res.unavailable = f"{', '.join(missing)} is not available on this system; Meridian exports a load file"
        return res
    num_params = {"MATERIAL_TYPE": str(plan.fields["MARA.MTART"]), "INDUSTRY_SECTOR": str(plan.fields["MARA.MBRSH"]),
                  "REQUIRED_NUMBERS": 1}
    probe = material_call(plan, external or "0")
    problems = _verify(conn, [(SAVEDATA, probe)] + ([] if external else [(GETINTNUMBER, num_params)]), cache)
    if problems:
        res.error = "; ".join(problems)
        return res
    if external:
        number = external
    else:
        res.bapis.append(GETINTNUMBER)
        out = _call(conn, GETINTNUMBER, num_params)
        msgs = return_messages(out)
        rows = out.get("MATERIAL_NUMBER") or []
        number = str((rows[0] if rows else {}).get("MATERIAL", "")).strip()
        if failed(msgs) or not number:
            res.simulate_messages += msgs
            res.error = "SAP gave no internal material number for this material type and industry sector"
            return res
    res.key = f"MATNR={number}"
    params = material_call(plan, number)
    res.bapis.append(SAVEDATA)
    _simulate(conn, SAVEDATA, params, cache, res)
    res.simulated = True
    if failed(res.simulate_messages):
        res.key = None
        logger.info("create material: simulation refused (%s)", ",".join(sorted({m["type"] for m in res.simulate_messages})))
        return res
    res.messages += return_messages(_call(conn, SAVEDATA, params))
    res.applied = True
    _commit(conn, res, phase)
    if not res.committed:
        res.key = None
    return res


def _role_bapi(conn: Any, cache: dict) -> Optional[str]:
    return ROLE_ADD_2 if function_exists(conn, ROLE_ADD_2, cache) else None


def _cvi_number(conn: Any, obj: str, partner: str) -> Optional[str]:
    """The customer or vendor CVI created for the partner (read after the commit), or None when not readable."""
    table, col, _ = CVI_LINK[obj]
    try:
        bp = _rows(conn, "BUT000", ["PARTNER_GUID"], f"PARTNER = {_lit(partner)}")
        if not bp or not bp[0].get("PARTNER_GUID"):
            return None
        link = _rows(conn, table, [col], f"PARTNER_GUID = {_lit(bp[0]['PARTNER_GUID'])}")
    except _ReadFailed:
        return None
    return link[0].get(col) or None if link else None


def _create_partner(conn: Any, obj: str, plan: CreatePlan, res: CreateResult, phase: Phase,
                    cache: dict) -> CreateResult:
    if not function_exists(conn, BP_CREATE, cache):
        res.unavailable = (f"{BP_CREATE} is not available on this system" + (
            " (no business partner, so no customer/vendor integration)" if obj in CVI_ROLE else "")
            + "; Meridian exports a load file")
        return res
    role_bapi = _role_bapi(conn, cache) if plan.roles else None
    if plan.roles and role_bapi is None:
        res.unavailable = (f"{ROLE_ADD_2} is not available on this system, so the role {', '.join(plan.roles)} "
                           "cannot be given; Meridian exports a load file")
        return res
    iface = read_interface(conn, BP_CREATE, cache)
    has_address = "ADDRESSDATA" in iface.params
    params, address = bp_call(plan, addressdata=has_address)
    if address and not function_exists(conn, ADDRESS_ADD, cache):
        for f in [f for f in plan.fields if BP_FIELDS[f][0] == "ADDRESSDATA"]:
            res.export.append({"field": f, "reason": f"{BP_CREATE} takes no address on this release and "
                                                     f"{ADDRESS_ADD} is not available; it goes with the load file"})
        address = {}
    calls = [(BP_CREATE, params)]
    calls += [(ADDRESS_ADD, {"BUSINESSPARTNER": "0", "ADDRESSDATA": address})] if address else []
    calls += [(role_bapi, {"BUSINESSPARTNER": "0", "BUSINESSPARTNERROLE": r}) for r in plan.roles] if role_bapi else []
    problems = _verify(conn, calls, cache)
    if problems:
        res.error = "; ".join(problems)
        return res
    res.bapis = sorted({b for b, _ in calls})
    # simulate: the create (the role and address calls need the partner, so their check is the interface above)
    _simulate(conn, BP_CREATE, params, cache, res)
    res.simulated = True
    if failed(res.simulate_messages):
        logger.info("create %s: simulation refused (%s)", obj, ",".join(sorted({m["type"] for m in res.simulate_messages})))
        return res
    out = _call(conn, BP_CREATE, params)
    res.messages += return_messages(out)
    res.applied = True
    partner = str(out.get("BUSINESSPARTNER") or "").strip()
    if not failed(res.messages) and not partner:
        res.messages.append({"type": "E", "id": "", "number": "", "message": f"{BP_CREATE} returned no partner number"})
    if not failed(res.messages):
        for bapi, p in calls[1:]:
            res.messages += return_messages(_call(conn, bapi, {**p, "BUSINESSPARTNER": partner}))
            if failed(res.messages):
                break
    _commit(conn, res, phase)
    if res.committed:
        res.key = f"PARTNER={partner}"
        if obj in CVI_LINK:
            number = _cvi_number(conn, obj, partner)
            if number:
                res.key += f"|{CVI_LINK[obj][2]}={number}"
            else:
                res.note = (f"Business partner {partner} was created with the role {CVI_ROLE[obj]}; Meridian could "
                            f"not read the {obj} number from {CVI_LINK[obj][0]} (the RFC user needs read access)")
    return res


# ── S/4HANA: SAP's released APIs instead of the classic BAPIs (slice C13) ──────────────────────────────────────

# The released OData V2 APIs on the target's Gateway (register entry s4op.odata_v2.released_create).
PRODUCT_API = ("API_PRODUCT_SRV", "/sap/opu/odata/sap/API_PRODUCT_SRV")
BP_API = ("API_BUSINESS_PARTNER", "/sap/opu/odata/sap/API_BUSINESS_PARTNER")
NO_GATEWAY = ("On S/4HANA the create goes through SAP's released APIs (API_PRODUCT_SRV, API_BUSINESS_PARTNER; SAP "
              "marks BAPI_MATERIAL_SAVEDATA notToBeReleased with successor I_PRODUCTTP_2 and "
              "BAPI_MATERIAL_GETINTNUMBER noAPI), and the interface policy '{policy}' keeps the classic BAPIs off; "
              "this system has no Gateway URL, so Meridian exports a load file")

# proposal field -> property of the released API's entity: the names Meridian already reads the same entities by
# (sap/s4hana_cloud.S4HC_TABLE_MAP), none new. None is sent before the target's $metadata lists it as creatable.
def _props(table: str, skip: tuple[str, ...] = ()) -> dict[str, str]:
    from .s4hana_cloud import S4HC_TABLE_MAP
    return {f"{table}.{f}": p for f, p in S4HC_TABLE_MAP[table][1].items() if f not in skip}


_PRODUCT_PROPS = _props("MARA", ("ERSDA", "LVORM"))
_BP_PROPS = _props("BUT000", ("CRDAT", "XBLCK", "XDELE", "PARTNER_GUID", "NATPERS"))
_ADDRESS_PROPS = _props("ADRC", ("ADDRNUMBER",))
_CVI_PROP = {"customer": ("Customer", "KUNNR"), "vendor": ("Supplier", "LIFNR")}


def _released_catalogue(odata: Any, api: tuple[str, str]) -> dict:
    from .s4_catalogue import merge
    return merge([{"service": api[0], "edmx": odata.service_metadata(api[1])}])


def _record(cat: dict, s: str, fields: dict[str, Any], props: dict[str, str], res: CreateResult,
            api: str) -> dict[str, Any]:
    """The properties of ``fields`` the target takes on insert into ``s``; every other field goes with the export."""
    from .s4_catalogue import loadability
    load = loadability(cat, s) if s in cat["sets"] else {}
    out: dict[str, Any] = {}
    for f, v in fields.items():
        p = props.get(f)
        if p and load.get(p, {}).get("creatable"):
            out[p] = str(v).replace("-", "")[:8] if f == "BUT000.BIRTHDT" else v
        elif p:
            res.export.append({"field": f, "reason": f"{api} on this system does not list {s}.{p} as creatable in its "
                                                     "$metadata; it goes with the load file"})
    return out


def _send(odata: Any, cat: dict, api: tuple[str, str], s: str, record: dict[str, Any]) -> dict:
    from .s4_load import load
    rows = load(odata, cat, {api[0]: api[1]}, {s: [record]})["records"]
    return rows[0] if rows else {"status": "failed", "message": "no answer", "target_key": None}


def _missing_required(cat: dict, s: str, record: dict[str, Any]) -> list[str]:
    from .s4_catalogue import loadability
    return sorted(p for p, m in loadability(cat, s).items() if m["required"] and p not in record
                  and not cat["sets"][s]["keys"] == [p])


def create_released(odata: Any, obj: str, plan: CreatePlan, res: CreateResult, phase: Phase) -> CreateResult:
    """One record into an S/4HANA target through SAP's released OData APIs (module docstring, S/4HANA targets)."""
    api = PRODUCT_API if obj == "material" else BP_API
    main = "A_Product" if obj == "material" else "A_BusinessPartner"
    try:
        cat = _released_catalogue(odata, api)
    except SAPConnectorError as e:
        res.unavailable = f"The $metadata of {api[0]} could not be read on this system ({str(e)[:200]}); Meridian exports a load file"
        return res
    meta = cat["sets"].get(main)
    if meta is None or not meta.get("creatable"):
        res.unavailable = f"{api[0]} on this system does not offer {main} for insert; Meridian exports a load file"
        return res
    fields = dict(plan.fields)
    record = _record(cat, main, fields, _PRODUCT_PROPS if obj == "material" else _BP_PROPS, res, api[0])
    for f in fields:
        if f not in (_PRODUCT_PROPS if obj == "material" else {**_BP_PROPS, **_ADDRESS_PROPS}):
            res.export.append({"field": f, "reason": f"No {api[0]} property is mapped for {f}; it goes with the load file"})
    missing = _missing_required(cat, main, record)
    res.bapis = [api[0]]
    res.simulated = True  # Meridian's check: the target's $metadata and its required properties (no SAP test run)
    if missing:
        res.error = f"{api[0]} {main} needs {', '.join(missing)} on this system, which this record does not provide"
        return res
    phase("committing")
    row = _send(odata, cat, api, main, record)
    res.applied = True
    res.messages.append({"type": "S" if row["status"] == "created" else "E", "id": api[0], "number": "",
                         "message": row.get("message") or row["status"]})
    key = row.get("target_key") or ""
    if row["status"] != "created" or not key:
        res.error = f"{api[0]} did not create the record: {row.get('message') or row['status']}"
        return res
    res.committed = True
    phase("committed")
    value = key.split("=", 1)[-1]
    res.key = f"MATNR={value}" if obj == "material" else f"PARTNER={value}"
    follow: list[tuple[str, dict[str, Any]]] = []
    if obj != "material":  # descriptions (MAKT) go with the export: no product-description property is mapped
        address = _record(cat, "A_BusinessPartnerAddress", fields, _ADDRESS_PROPS, res, api[0])
        if address:
            follow.append(("A_BusinessPartnerAddress", {"BusinessPartner": value, **address}))
        follow += [("A_BusinessPartnerRole", {"BusinessPartner": value, "BusinessPartnerRole": r}) for r in plan.roles]
    failed_steps = []
    for s, rec in follow:
        if s not in cat["sets"]:
            failed_steps.append(f"{s} is not in {api[0]} on this system")
            continue
        r = _send(odata, cat, api, s, rec)
        if r["status"] != "created":
            failed_steps.append(f"{s}: {r.get('message') or r['status']}")
    if obj in _CVI_PROP:
        number = _cvi_number_released(odata, cat, api, value, _CVI_PROP[obj][0])
        if number:
            res.key += f"|{_CVI_PROP[obj][1]}={number}"
    if failed_steps:
        res.note = (f"The record was created in SAP ({res.key}); these follow-up steps failed and need a person: "
                    + "; ".join(failed_steps))[:1000]
    return res


def _cvi_number_released(odata: Any, cat: dict, api: tuple[str, str], partner: str, prop: str) -> Optional[str]:
    """The customer or supplier number CVI gave the partner, read back through the API (a GET)."""
    from .s4_load import key_path, key_read
    if prop not in ((cat["types"].get(cat["sets"]["A_BusinessPartner"]["type"]) or {}).get("properties") or {}):
        return None
    version = cat["services"].get(api[0], {}).get("version") or "2.0"
    status, _, body = key_read(odata, api[1], key_path(cat, "A_BusinessPartner", {"BusinessPartner": partner},
                                                       version), [prop])
    row = (body or {}).get("d") if isinstance(body, dict) and isinstance(body.get("d"), dict) else body
    return str(row.get(prop) or "").strip() or None if status == 200 and isinstance(row, dict) else None
