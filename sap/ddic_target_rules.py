"""Target rules of an ABAP destination (ECC, S/4HANA on-prem and private cloud, EWM): the checks its own data
dictionary applies to a load, generated from that destination's DDIC (the ECC 6 bundle overlaid with the live
snapshot sap/ddic_reader.py reads, sap/ddic.Dictionary.overlay) and, where the load goes through the Migration
Cockpit, from the DDIC of the object's staging tables. The SuccessFactors analogue is sap/sf_target_rules.py; the
rules share its storage (table sf_target_rules, migration 243, one row per system and table), its routes and its dry
run (sap.sf_target_rules.dry_run), so a record is judged the same way on either kind of destination. Nothing here
names a table, field, domain or value: every one comes from the dictionary it is given.

Families, the check class each uses and what the constraint comes from:

============== ==================== ==========================================================================
family         check class          source
============== ==================== ==========================================================================
required       null_check           a key field (DD03L KEYFLAG, DDIF_FIELDINFO_GET DFIES-KEYFLAG), client excluded
max_length     regex_check          DD03L LENG of a character-like field (CHAR, NUMC, CUKY, UNIT, SSTR, ...) [A]
type           regex_check          DD03L INTTYPE/DATATYPE, LENG, DECIMALS: NUMC, DATS, TIMS, DEC/CURR/QUAN, INTn [A]
fixed_value    domain_value_check   DD07L fixed values of the field's domain (DD01L), single values only [B]
check_table    in_force_check       DD03L CHECKTABLE and DD05S FORKEY: the value exists in the check table's column,
                                    read live from the destination (config_snapshots) [C]
key_unique     uniqueness_check     the primary key: one record per key [A]
cockpit_req    null_check           a Migration Cockpit staging table: its key fields, and the object's mandatory
                                    fields the project names from the object's template [D]
============== ==================== ==========================================================================

[A] ABAP Keyword Documentation, "Built-In Data Types in ABAP Dictionary"
    (https://help.sap.com/doc/abapdocu_753_index_htm/7.53/en-US/abenddic_builtin_types.htm): CHAR 1-30000 places;
    NUMC 1-255 digits, initial value zeros; DATS 8 places YYYYMMDD, initial 00000000; TIMS 6 places HHMMSS; DEC,
    CURR and QUAN 1-31 places with the decimals among them; INT1, INT2, INT4, INT8 integers. DDIF_FIELDINFO_GET
    returns them as DFIES-DATATYPE, LENG and DECIMALS (sap/ddic_reader.py).
[B] ABAP Keyword Documentation, domain semantic attributes, fixed values and intervals
    (https://eduardocopat.github.io/abap-docs/7.54/abenddic_domains_sema, mirror of the SAP page): only fixed values
    may be entered in a field of the domain. A domain with an interval is not judged here (a gap).
[C] ABAP Keyword Documentation, foreign keys
    (https://help.sap.com/doc/abapdocu_750_index_htm/7.50/en-US/abenddic_database_tables_forkey.htm): a value of the
    check field must exist as a key of the check table. DD05S names the check-table column the field maps to.
[D] SAP S/4HANA Migration Cockpit, staging tables /1LT/DS<SID><n> listed in /1LT/DS_MAPPING (docs/load/gaps.md [R9]:
    https://community.sap.com/topics/s4hana-migration-cockpit/faq and KBA 2733253); the Cockpit refuses a record
    whose mandatory staging field is blank ("Mandatory field &1 of staging table &2 cannot be empty"). Which non-key
    fields an object makes mandatory is set in the object and marked in its template (KBA 2700145), not in the
    DDIC: the project names them (``params.cockpit_mandatory``), and each is checked against the staging table.

Rules are stored per destination system and never written to YAML, so the claim counts do not include them. A
curated YAML rule on the same field and check wins: the generated rule takes its severity and message and names it
(``curated``)."""
from __future__ import annotations

import functools
import glob
from pathlib import Path
from typing import Any, Iterable

from sap.ddic import Dictionary, Field, Table
from sap.rule_text import Msg, keyed, msg
from sap.sf_target_rules import _type_pattern

PREFIX = "DDT"
AUTHORITY = "target_ddic"
FAMILIES = {
    "required": ("REQ", "high", "completeness"), "max_length": ("LEN", "high", "validity"),
    "type": ("TYPE", "high", "validity"), "fixed_value": ("FIX", "medium", "validity"),
    "check_table": ("CHK", "high", "consistency"), "key_unique": ("UNIQ", "high", "uniqueness"),
    "cockpit_required": ("COCKPIT", "high", "completeness")}
COCKPIT_MODULE = "migration_cockpit"
CUSTOMER_MODULE = "customer_tables"
_CLIENT = {"MANDT", "CLIENT", "RCLNT"}
_CHAR_TYPES = {"CHAR", "NUMC", "CUKY", "UNIT", "SSTR", "STRG", "ACCP", "LANG", "DATS", "TIMS"}
# ABAP integer types and their OData V2 literal twins, so the SF type patterns judge them ([A])
_INT = {"INT1": "Edm.Byte", "INT2": "Edm.Int16", "INT4": "Edm.Int32", "INT8": "Edm.Int64"}
_DATS = r"^(\d{4}(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])|00000000)\Z"
_TIMS = r"^([01]\d|2[0-3])[0-5]\d[0-5]\d\Z"
# per family, the curated check classes that judge the same constraint. A curated regex_check states a format of
# its own, never the DDIC length or type, so those families take no curated rule.
_SAME = {"required": ("null_check",), "cockpit_required": ("null_check",), "max_length": (), "type": (),
         "fixed_value": ("domain_value_check",), "key_unique": ("uniqueness_check",),
         "check_table": ("in_force_check", "referential_check", "exists_check")}


def _cat_pattern(f: Field) -> tuple[str, Msg] | None:
    """(pattern, what it states) for the field's DDIC type, or None when the type says nothing a text check proves."""
    t = (f.type or "").upper()
    if t == "NUMC" and f.length:
        return rf"^\d{{0,{f.length}}}\Z", msg("NUMC {n}: digits only", n=f.length)
    if t == "DATS":
        return _DATS, msg("DATS: a date YYYYMMDD or 00000000")
    if t == "TIMS":
        return _TIMS, msg("TIMS: a time HHMMSS")
    if t in ("DEC", "CURR", "QUAN") and f.length:
        pat = _type_pattern({"type": "Edm.Decimal", "precision": f.length, "scale": f.decimals})
        return (pat, msg("{type} {n},{d}", type=t, n=f.length, d=f.decimals)) if pat else None
    if t in _INT:
        pat = _type_pattern({"type": _INT[t]})
        return (pat, msg("{type}: an integer", type=t)) if pat else None
    if t == "FLTP":
        pat = _type_pattern({"type": "Edm.Double"})
        return (pat, msg("FLTP: a number")) if pat else None
    return None


@functools.lru_cache(maxsize=1)
def _curated_index() -> dict[tuple[str, str], dict]:
    """{("TABLE.FIELD", check class): curated rule}: every hand-written ABAP rule (checks/rules/ecc and warehouse,
    never a generated sidecar) on one field, enabled and without applies_when."""
    import yaml
    root = Path(__file__).resolve().parents[1]
    out: dict[tuple[str, str], dict] = {}
    for cat in ("ecc", "warehouse"):
        for path in sorted(glob.glob(str(root / "checks" / "rules" / cat / "*.yaml"))):
            if path.endswith((".generated.yaml", "column_map.yaml")):
                continue
            doc = yaml.load(open(path), Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader)) or {}
            for r in doc.get("rules") or []:
                if isinstance(r, dict) and r.get("field") and not r.get("applies_when") and r.get("enabled", True):
                    out.setdefault((str(r["field"]), str(r.get("check_class"))), r)
    return out


def _rule(family: str, table: str, module: str, field: str, check_class: str, message: str, source: str,
          curated: dict, **body: Any) -> dict:
    part, severity, dimension = FAMILIES[family]
    r = {"id": f"{PREFIX}-{part}-{table}-{field}", "module": module, "set": table, "field": f"{table}.{field}",
         "check_class": check_class, "severity": severity, "dimension": dimension, "message": message,
         "source": source, "rule_authority": AUTHORITY, "generated": True, "family": family, **keyed(message), **body}
    for cls in _SAME[family]:
        c = curated.get((r["field"], cls))
        if c:
            r.update(severity=c.get("severity", severity), message=c.get("message") or message, curated=c["id"])
            break
    return r


def _table_rules(t: Table, module: str, curated: dict, gaps: list[str], family_req: str = "required",
                 mandatory: Iterable[str] = ()) -> list[dict]:
    out: list[dict] = []
    name = t.name

    def add(fam: str, field: str, cls: str, msg: str, src: str, **body: Any) -> None:
        out.append(_rule(fam, name, module, field, cls, msg, src, curated, **body))
    fields = {n: f for n, f in t.fields.items() if n not in _CLIENT and (f.type or "").upper() != "CLNT"}
    must = set(mandatory)
    for n, f in fields.items():
        if f.key or n in must:
            why = "key field (DD03L KEYFLAG)" if f.key else "mandatory in the Migration Cockpit object (project)"
            add(family_req, n, "null_check", msg("{field} is required by the destination and blank", field=f"{name}.{n}"),
                f"DDIC {name}.{n}: {why}")
    for n, f in fields.items():
        t_ = (f.type or "").upper()
        # a conversion exit other than ALPHA has an external form of another length (ISOLA: LANG 1 is 'EN')
        external = bool(f.conversion_exit) and str(f.conversion_exit).upper() != "ALPHA"
        if external:
            gaps.append(f"conversion exit {f.conversion_exit}: length, type and check-table rules not generated "
                        f"(the external form differs from the stored one)")
        if t_ in _CHAR_TYPES and f.length and not external and t_ not in ("DATS", "TIMS", "NUMC"):
            add("max_length", n, "regex_check", msg("{field} is longer than {n} characters", field=f"{name}.{n}", n=f.length),
                f"DDIC {name}.{n}: {t_} {f.length} ([A])", pattern=rf"^[\s\S]{{0,{f.length}}}\Z")
        if not external and (pat := _cat_pattern(f)):
            add("type", n, "regex_check", Msg("{field} is not " + pat[1].key, {"field": f"{name}.{n}", **pat[1].params}), f"DDIC {name}.{n}: {pat[1]} ([A])",
                pattern=pat[0])
        if f.fixed_values:
            values = f.allowed_values()
            if values is None:
                gaps.append(f"fixed_value {name}.{n}: domain {f.domain} has an interval; not judged")
            elif len(values) > 1 or any(str(v).strip() for v in values):
                add("fixed_value", n, "domain_value_check",
                    msg("{field} is not a fixed value of domain {domain}", field=f"{name}.{n}", domain=f.domain),
                    f"DDIC {name}.{n}: domain {f.domain} fixed values (DD07L) ([B])",
                    allowed_values=sorted(v for v in values if str(v).strip()))
        if f.check_table and f.check_field and f.check_table != name and not external:
            # ponytail: a composite check-table key is judged on the field's own column only; add the other
            # DD05S columns to the code rows if a test shows a value valid in one plant and not another
            ref = f"{f.check_table}.{f.check_field}"
            add("check_table", n, "in_force_check", msg("{field} names a value {ref} of the destination lacks", field=f"{name}.{n}", ref=ref),
                f"DDIC {name}.{n}: check table {f.check_table}, column {f.check_field} (DD03L CHECKTABLE, DD05S) "
                f"([C]); values: the destination's {f.check_table}", reference_set=ref)
    keys = [n for n in t.keys if n in fields]
    if keys:
        add("key_unique", keys[0], "uniqueness_check", msg("Two {table} records share the key {keys}", table=name, keys=", ".join(keys)),
            f"DDIC {name} primary key: {', '.join(keys)} ([A])", fields=[f"{name}.{k}" for k in keys])
    return out


def scope(dictionary: Dictionary, system_type: str) -> dict[str, str]:
    """{table: module} a load into this destination writes: the data tables its modules read
    (sap.extraction_plan.plan_modules), plus the customer tables the live snapshot holds."""
    from sap.extraction_plan import MODULES_BY_SYSTEM, plan_modules
    plans = plan_modules(MODULES_BY_SYSTEM.get(system_type, []), dictionary, system_type=system_type)
    out = {t: sorted(p.modules)[0] for t, p in plans.items()
           if p.purpose == "data" and p.modules and t in dictionary.tables
           and dictionary.tables[t].category != "VIEW"}
    for t in dictionary.tables.values():
        if t.provenance == "live" and t.name.startswith(("Z", "Y")) and t.name not in out:
            out[t.name] = CUSTOMER_MODULE
    return dict(sorted(out.items()))


def staging_tables(staging: dict[str, list]) -> dict[str, Table]:
    """Dictionary tables of the Migration Cockpit staging tables that api.services.migration.staging_load.discover
    read ({table: [StagingField or its dict]})."""
    out = {}
    for name, fields in staging.items():
        fs: dict[str, Field] = {}
        for x in fields:
            d = x if isinstance(x, dict) else x.__dict__
            fs[d["name"]] = Field(table=name, name=d["name"], key=bool(d.get("key")), type=d.get("type"),
                                  length=int(d.get("length") or 0), decimals=int(d.get("decimals") or 0),
                                  provenance="live")
        out[name] = Table(name=name, description="", fields=fs,
                          keys=tuple(n for n, f in fs.items() if f.key and n not in _CLIENT and f.type != "CLNT"),
                          provenance="live")
    return out


def generate(dictionary: Dictionary, tables: dict[str, str], staging: dict[str, list] | None = None,
             params: dict | None = None, curated: dict | None = None) -> dict:
    """{"rules": [...], "gaps": [...]} for ``tables`` ({table: module}) of the destination's ``dictionary`` and the
    Cockpit ``staging`` tables. ``params`` is project data: ``cockpit_mandatory`` {staging table: [field]}.
    ``curated`` defaults to the ABAP YAML index; pass {} for none."""
    params = params or {}
    curated = _curated_index() if curated is None else curated
    rules: list[dict] = []
    gaps: list[str] = []
    for name, module in sorted(tables.items()):
        t = dictionary.table(name)
        if t is None:
            gaps.append(f"table {name}: not in the destination's dictionary")
            continue
        rules += _table_rules(t, module, curated, gaps)
    mandatory = params.get("cockpit_mandatory") or {}
    stg = staging_tables(staging or {})
    for name, t in sorted(stg.items()):
        want = [str(f).upper() for f in mandatory.get(name) or []]
        gaps += [f"cockpit_mandatory {name}.{f}: not a field of the staging table" for f in want if f not in t.fields]
        rules += _table_rules(t, COCKPIT_MODULE, curated, gaps, "cockpit_required", [f for f in want if f in t.fields])
    gaps += [f"cockpit_mandatory {n}: no such staging table was read" for n in sorted(mandatory) if n not in stg]
    if stg and not mandatory:
        gaps.append("cockpit_required: the non-key mandatory fields of a Cockpit object come from its template "
                    "(KBA 2700145), not the DDIC: name them in params.cockpit_mandatory")
    return {"rules": rules, "gaps": sorted(set(gaps))}


def values_from_config(rows_by_table: dict[str, list[dict]], rules: list[dict]) -> dict:
    """The dry run's live values (the ``codes`` shape sap.sf_target_rules.prepare reads) from the destination's
    configuration rows ({table: [row]}, config_snapshots): one code list per check-table column a rule names. A
    check table not read leaves its rules not run."""
    codes: dict[str, dict] = {}
    for r in rules:
        ref = r.get("reference_set")
        if r["family"] != "check_table" or not ref or ref in codes:
            continue
        table, col = ref.split(".", 1)
        rows = rows_by_table.get(table)
        if rows is None or (rows and col not in rows[0]):
            continue
        vals = sorted({str(x[col]).strip() for x in rows if x.get(col) is not None and str(x[col]).strip()})
        codes[ref] = {"rows": [{"code": v, "start": None, "end": None, "status": None} for v in vals], "attrs": []}
    return {"codes": codes}


def config_rows(session: Any, system_id: str) -> dict[str, list[dict]]:
    """{table: rows} of the destination's live configuration (config_snapshots; the newest per table wins)."""
    from sqlalchemy import text
    got = session.execute(text("SELECT config_table, config_data FROM config_snapshots WHERE system_id = :s "
                               "ORDER BY synced_at"), {"s": str(system_id)}).fetchall()
    out: dict[str, list[dict]] = {}
    for table, data in got:
        if isinstance(data, list):
            out[table] = data
    return out


def is_abap(system_type: str | None) -> bool:
    """True for a destination whose catalogue is its DDIC (sap.extraction_plan.ABAP_SYSTEM_TYPES)."""
    from sap.extraction_plan import ABAP_SYSTEM_TYPES
    return system_type in ABAP_SYSTEM_TYPES
