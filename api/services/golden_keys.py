"""System-qualified golden record keys.

A golden record is keyed by (tenant, domain, sap_object_key). The same SAP key (KUNNR 1000) can exist in
two connected systems as two different business objects, so the system that built the record first keeps
the plain key and a later system's record is stored as ``<key>@@<system_id>``. Single-system data never
sees a qualified key, so existing rows and their keys are unchanged. Anything that needs the real SAP key
(write-back, display) calls ``plain``.
"""
from __future__ import annotations

SEP = "@@"


def qualify(key: str, system_id: str) -> str:
    return f"{key}{SEP}{system_id}"


def plain(key: str) -> str:
    return key.partition(SEP)[0]


def contribution_systems(contributions: dict | None) -> set[str]:
    """System ids that supplied any value of a record (source_contributions entries carry source_system_id)."""
    return {e["source_system_id"] for e in (contributions or {}).values()
            if isinstance(e, dict) and e.get("source_system_id")}


def pick_key(key: str, system_id: str | None, rows: dict[str, dict | None]) -> str:
    """The master key for (key, system). ``rows``: sap_object_key -> source_contributions of the existing
    plain and qualified records. Plain unless another system already owns the plain record."""
    if not system_id:
        return key
    q = qualify(key, system_id)
    if q in rows:
        return q
    owners = contribution_systems(rows.get(key))
    return q if owners and system_id not in owners else key


# --- key objects of the collision forecast (docs/phase2/W2-semantic-spec.md section 8.2, 8.9) ------------------------
from dataclasses import dataclass  # noqa: E402


@dataclass(frozen=True)
class KeyObject:
    """One kind of SAP number the forecast compares. Every table and field is in sap/dictionaries/ecc6/tables."""
    object: str
    domain: str                      # the MDM module id the golden build uses
    table: str
    key: str
    group: str                       # the account group / material type field of ``table``
    created: str
    range_table: str                 # group -> number range number
    range_group: str
    range_internal: str              # field holding the range number of internal assignment
    range_external: str | None       # field holding the range number of external assignment (None: one field)
    identity: tuple[str, ...]        # TABLE.FIELD, compared exactly after normalisation
    segments: dict[str, tuple[str, ...]]   # segment table -> its key fields
    org_field: dict[str, str]        # segment table -> the company code / plant / valuation area field
    org_kind: dict[str, str]         # segment table -> 'company_code' or 'plant'


KEY_OBJECTS: dict[str, KeyObject] = {
    "material": KeyObject(
        "material", "material_master", "MARA", "MATNR", "MTART", "ERSDA", "T134", "MTART", "NUMKI", "NUMKE",
        ("MARA.MTART", "MARA.MEINS", "MARA.MFRPN", "MAKT.MAKTX"),
        {"MARC": ("MATNR", "WERKS"), "MARD": ("MATNR", "WERKS", "LGORT"), "MBEW": ("MATNR", "BWKEY")},
        {"MARC": "WERKS", "MARD": "WERKS", "MBEW": "BWKEY"}, {"MARC": "plant", "MARD": "plant", "MBEW": "plant"}),
    "customer": KeyObject(
        "customer", "sd_customer_master", "KNA1", "KUNNR", "KTOKD", "ERDAT", "T077D", "KTOKD", "NUMKR", None,
        ("KNA1.NAME1", "KNA1.LAND1", "KNA1.ORT01", "KNA1.PSTLZ", "KNA1.STCEG", "KNA1.STCD1"),
        {"KNB1": ("KUNNR", "BUKRS")}, {"KNB1": "BUKRS"}, {"KNB1": "company_code"}),
    "vendor": KeyObject(
        "vendor", "accounts_payable", "LFA1", "LIFNR", "KTOKK", "ERDAT", "T077K", "KTOKK", "NUMKR", None,
        ("LFA1.NAME1", "LFA1.LAND1", "LFA1.ORT01", "LFA1.PSTLZ", "LFA1.STCEG", "LFA1.STCD1"),
        {"LFB1": ("LIFNR", "BUKRS")}, {"LFB1": "BUKRS"}, {"LFB1": "company_code"}),
    "business_partner": KeyObject(
        "business_partner", "business_partner", "BUT000", "PARTNER", "BU_GROUP", "CRDAT", "TB001", "BU_GROUP", "NRRNG",
        None, ("BUT000.TYPE", "BUT000.NAME_ORG1", "BUT000.NAME_LAST", "BUT000.NAME_FIRST"), {}, {}, {}),
}

# NRIV.OBJECT per key object. A data value, not a dictionary field: NOT verified against a real extract. A tenant
# overrides it through the setting key_forecast.range_objects; the extraction filter in sap/extraction_registry.py and
# sap/spro_tables.py reads the same four names and must follow an override.
RANGE_OBJECTS: dict[str, str] = {"material": "MATERIALNR", "customer": "DEBITOR", "vendor": "KREDITOR",
                                 "business_partner": "BU_PARTNER"}


def range_objects(override: dict | None = None) -> dict[str, str]:
    return {**RANGE_OBJECTS, **{k: str(v) for k, v in (override or {}).items() if k in RANGE_OBJECTS and v}}


def split(key: str) -> tuple[str, str | None]:
    """``('1000', system id)`` for a qualified key, ``(key, None)`` for a plain one."""
    k, sep, s = key.partition(SEP)
    return (k, s) if sep else (key, None)


def object_of(domain: str) -> KeyObject | None:
    return next((o for o in KEY_OBJECTS.values() if o.domain == domain), None)


def shift(key: str, strategy: str, params: dict, length: int) -> str | None:
    """The key after a mapping strategy; None when it does not fit. Digits only for ``offset`` and
    ``external_range``; the zero padding of the key is kept. ``renumber_internal`` is SAP's to assign: None."""
    if strategy == "keep":
        return key if len(key) <= length else None
    if strategy not in ("offset", "external_range") or not key.isdigit():
        return None
    n = int(key) + int((params or {}).get("offset", 0))
    if n < 0:
        return None
    out = str(n).rjust(len(key), "0")
    return out if len(out) <= length else None


def target_key(key: str, system_id: str | None, rules: dict, overrides: dict, *, group: str = "",
               length: int = 18) -> tuple[str | None, str]:
    """The number a (possibly qualified) golden key has after the merge: ``(new key, basis)``.

    ``rules``: ``{system_id: {group_value: {"strategy", "params"}}}`` (group ``''`` is the fallback);
    ``overrides``: ``{(system_id, plain key): {"action", "target_key"}}``, confirmed ones only. An override wins."""
    plain_key, sys_of_key = split(key)
    sys_id = sys_of_key or system_id
    o = overrides.get((sys_id, plain_key))
    if o:
        act = o["action"]
        if act == "exclude":
            return None, "override:exclude"
        if act == "keep":
            return plain_key, "override:keep"
        return o.get("target_key"), f"override:{act}"
    by_group = rules.get(sys_id) or {}
    r = by_group.get(group) or by_group.get("")
    if not r:
        return None, "none"
    return shift(plain_key, r["strategy"], r.get("params") or {}, length), f"rule:{r['strategy']}"
