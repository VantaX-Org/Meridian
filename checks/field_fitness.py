"""Field fitness: fields used for the wrong purpose (MU-) and data the target system needs that the source
lacks or holds in a form the target will refuse (TR-).

Every rule is derived from what the system itself says: the source dictionary (bundle or the connected system's
DDIC/$metadata overlay, so customer Z/Y and SuccessFactors custom fields appear only when they really exist), the
SAP-standard ECC to S/4HANA mapping and hard-mandatory list in sap/dictionaries/migration, the target dictionary,
and, for SuccessFactors, the new system's own migration workbook. Nothing is assumed about a field the dictionary
does not have; a rule whose columns were not extracted is skipped by the runner.

Wrong purpose (MU):
  sortl_legacy_id    search term (SORTL) holds a code, not a word from the name: an old system's number
  bismt_description  old material number (BISMT) holds words: a description, not a number
  vat_in_tax1        tax number 1 (STCD1) holds a complete, check-digit-valid VAT number that belongs in STCEG
  custom_echo        a customer Z/Y or SF custom field repeats a standard field of the same record, or holds a code
                     of a standard field's value set: the standard field exists for that purpose
  shape_drift        a customer field whose values share one shape holds a minority in another shape

Target readiness (TR):
  tr_mandatory       the source field feeding a field the target cannot create a record without is blank
  tr_fit             the value is longer than the target field or outside the target's value set (picklist)
"""

from __future__ import annotations

from typing import Any, Sequence
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]

from sap.custom_namespace import is_custom_field

_MIGRATION = Path(__file__).resolve().parents[1] / "sap" / "dictionaries" / "migration"

SORTL_TABLES = ("KNA1", "LFA1")
TAX1_TABLES = ("KNA1", "LFA1")
LEGACY_CODE = r"[A-Z]{0,4}[-_/.]?\d{4,}[A-Z]?"  # C-100234, V0004711, 4711000: digits carry it, letters at most a prefix
_ECHO_MIN = 3  # 'X', 'EA', '01' repeat by chance; three characters and up do not
_VALUE_SET_MAX = 200  # a standard field with a longer value list is a code table, not a set a custom field copies
SHAPE_MIN_ROWS = 50
SHAPE_DOMINANT = 0.8
_CHAR_TYPES = {"CHAR", "STRING", "SSTR", "STRG", "NUMC", "LCHR", "TEXT", None, ""}


def is_custom(f) -> bool:
    """Customer field: cust_*/custom* (customString1 …) in SuccessFactors and other cloud APIs; in SAP a Z/Y or
    customer /NS/ name that SAP does not ship in the table (MARA.ZEINR and KNB1.ZTERM are SAP's own)."""
    prop = f.source.rsplit(".", 1)[-1] if f.source else f.name
    if prop.lower().startswith(("cust_", "custom")):
        return True
    return is_custom_field(f.name) and not _shipped(f.table, f.name)


def _shipped(table: str, name: str) -> bool:
    from sap.ddic import get_dictionary
    return any(get_dictionary(r).field(table, name) is not None for r in ("ecc6", "s4hana"))


@lru_cache(maxsize=1)
def _migration() -> tuple[dict, set, dict]:
    doc = yaml.safe_load((_MIGRATION / "ecc_to_s4hana.yaml").read_text())
    mandatory = yaml.safe_load((_MIGRATION / "s4hana_mandatory.yaml").read_text())
    return doc.get("mappings", {}) or {}, set(doc.get("no_direct_target", []) or []), mandatory or {}


def mandatory_feeds() -> dict[str, tuple[str, str]]:
    """{source TABLE.FIELD: (mandatory target TABLE.FIELD, reason)}: the target itself (identity) and every
    SAP-standard mapping onto it (KNA1.KTOKD feeds BUT000.BU_GROUP through CVI)."""
    mappings, _, mandatory = _migration()
    out = {tgt: (tgt, spec.get("reason", "")) for tgt, spec in mandatory.items()}
    for src, targets in mappings.items():
        for m in targets:
            if m.get("target") in mandatory:
                out.setdefault(src, (m["target"], mandatory[m["target"]].get("reason", "")))
    return out


def unfed_mandatory(dictionary) -> dict[str, str]:
    """Hard-mandatory targets the source cannot fill: not a field of the source dictionary and no SAP-standard
    mapping feeds them (BUT000.TYPE: CVI derives it at conversion), with the reason."""
    mappings, _, mandatory = _migration()
    mapped = {m.get("target") for ts in mappings.values() for m in ts}
    return {t: s.get("reason", "") for t, s in mandatory.items()
            if t not in mapped and dictionary.field(*t.split(".")) is None}


def _targets(t: str, f, target) -> list[tuple[str, Any]]:
    """(target TABLE.FIELD, target Field) the source field loads into, value-mapped targets left out: their value
    is translated by a steward's map, so the source value's length and set say nothing about the loaded one."""
    mappings, no_target, _ = _migration()
    out = []
    if t not in no_target and target.field(t, f.name) is not None:
        out.append((f"{t}.{f.name}", target.field(t, f.name)))
    for m in mappings.get(f"{t}.{f.name}", []):
        tt, _, tf = m["target"].partition(".")
        if not m.get("value_map") and target.field(tt, tf) is not None:
            out.append((m["target"], target.field(tt, tf)))
    return out


def _codes(f) -> list[str]:
    return sorted({v.low for v in f.fixed_values if v.low and not v.high})


def _fit(f, tf) -> dict | None:
    """What the target field refuses that the source field allows; None when the target takes every source value."""
    out = {}
    if f.type in _CHAR_TYPES and tf.type in _CHAR_TYPES and tf.length and f.length and tf.length < f.length:
        out["target_length"] = tf.length
    src, tgt = set(_codes(f)), set(_codes(tf))
    if tgt and len(tgt) <= _VALUE_SET_MAX and not (src and src <= tgt) and not f.check_table:
        out["target_values"] = sorted(tgt)
    return out or None


def _static_required(static_rules) -> set[str]:
    return {r.get("field") for r in static_rules if r.get("check_class") == "null_check" and not r.get("condition")}


def fields_for(table: str, dictionary) -> set[str]:
    """Fields these rules read (extraction plan and column pruning): customer fields, the standard fields the
    wrong-purpose rules judge, and every source field that feeds a hard-mandatory target."""
    t = dictionary.table(table)
    if t is None:
        return set()
    out = {f.name for f in t.fields.values() if is_custom(f) and not f.key}
    if table in SORTL_TABLES:
        out |= {"SORTL", "NAME1"}
    if table in TAX1_TABLES:
        out |= {"STCD1"}
    if table == "MARA":
        out |= {"BISMT"}
    out |= {c.split(".")[1] for c in mandatory_feeds() if c.startswith(table + ".")}
    return {f for f in out if dictionary.field(table, f) is not None}


def generate(module: str, static_rules: list[dict], dictionary, target=None) -> list[dict]:
    """MU and TR rules for every table the module's rules read. ``target`` is the target system's dictionary
    (the connected S/4HANA's DDIC overlay when there is one, else the SAP S/4HANA bundle)."""
    from checks.frames import tables_of
    from checks.runner import rule_columns
    from sap.ddic import get_dictionary

    target = target or get_dictionary("s4hana")
    tables = tables_of([c for r in static_rules for c in rule_columns(r)])
    required = _static_required(static_rules)
    return [r for t in tables for r in table_rules(module, t, dictionary, target, required)]


_FAMILY_PREFIXES = ("MU", "TR")


def rule_name(check_id: str, dictionary) -> str | None:
    """Message of a generated MU/TR rule by id (``MU-KNA1-SORTL`` → KNA1); None for any other id."""
    prefix, _, rest = (check_id or "").partition("-")
    if prefix not in _FAMILY_PREFIXES or not rest:
        return None
    table = rest.split("-")[0]
    if dictionary.table(table) is None:
        return None
    from sap.ddic import get_dictionary
    rules = table_rules("", table, dictionary, get_dictionary("s4hana"))
    return next((r["message"] for r in rules if r["id"] == check_id), None)


def _label(f) -> str:
    return f.description or f.name


def table_rules(module: str, t: str, dictionary, target, required: set | frozenset = frozenset()) -> list[dict]:
    tdef = dictionary.table(t)
    if tdef is None:
        return []
    base = {"module": module, "check_class": "field_fitness_check", "rule_authority": "generated_field_fitness"}
    mu = {**base, "severity": "medium", "dimension": "validity",
          "why_it_matters": "A field used for something else is wrong twice: the process that reads it gets "
                            "nonsense, and the field that should hold the value is empty or duplicated."}
    rules: list[dict] = []
    if t in SORTL_TABLES and "SORTL" in tdef.fields:
        rules.append({**mu, "id": f"MU-{t}-SORTL", "family": "sortl_legacy_id", "field": f"{t}.SORTL",
                      "fields": [f"{t}.SORTL"], "name_field": f"{t}.NAME1",
                      "message": f"Search term ({t}.SORTL) holds a legacy number instead of a search word",
                      "basis": "SAP uses SORTL as a search word from the name (it becomes BU_SORT1 in S/4HANA); "
                               "a code there is an old system's key and belongs in a cross-reference (e.g. KNA1.ALTKN/"
                               "LFB1.ALTKN or a BP identification)"})
    if t in TAX1_TABLES and "STCD1" in tdef.fields:
        rules.append({**mu, "id": f"MU-{t}-STCD1", "family": "vat_in_tax1", "field": f"{t}.STCD1",
                      "fields": [f"{t}.STCD1"],
                      "message": f"Tax number 1 ({t}.STCD1) holds a VAT registration number",
                      "basis": "a country-prefixed number with valid VAT check digits is a VAT registration number; "
                               f"SAP keeps it in {t}.STCEG, which tax reporting and the EU VIES check read"})
    if t == "MARA" and "BISMT" in tdef.fields:
        rules.append({**mu, "id": "MU-MARA-BISMT", "family": "bismt_description", "field": "MARA.BISMT",
                      "fields": ["MARA.BISMT"],
                      "message": "Old material number (MARA.BISMT) holds a description instead of a number",
                      "basis": "BISMT is the legacy material number (CHAR 18); two or more words there are a "
                               "description, which belongs in MAKT.MAKTX or the basic-data text"})
    standard = [f for f in tdef.fields.values() if not f.key and not is_custom(f) and f.type in _CHAR_TYPES]
    value_sets = {f"{t}.{f.name}": [c for c in _codes(f) if len(c) >= _ECHO_MIN]
                  for f in standard if 0 < len(f.fixed_values) <= _VALUE_SET_MAX}
    value_sets = {k: v for k, v in value_sets.items() if v}
    for f in tdef.fields.values():
        if f.key or not is_custom(f) or f.type not in _CHAR_TYPES:
            continue
        col, label = f"{t}.{f.name}", _label(f)
        rules.append({**mu, "id": f"MU-{t}-{f.name}-ECHO", "family": "custom_echo", "field": col, "fields": [col],
                      "compare": [f"{t}.{s.name}" for s in standard], "value_sets": value_sets,
                      "message": f"Customer field {label} ({col}) repeats a standard field's value",
                      "basis": f"{col} is a customer field ({f.provenance}); a value equal to a standard field of the "
                               "same record, or a code of a standard field's value list, is a copy of that field"})
        if not f.fixed_values and not f.check_table and not f.picklist:
            rules.append({**mu, "id": f"MU-{t}-{f.name}-SHAPE", "family": "shape_drift", "field": col, "fields": [col],
                          "message": f"Customer field {label} ({col}) holds values in a shape the rest do not use",
                          "basis": f"{col} has no value list or check table; when {int(SHAPE_DOMINANT * 100)}% of its "
                                   "values share one shape, the others are a different kind of data in the same field"})
    feeds = mandatory_feeds()
    for f in tdef.fields.values():
        col = f"{t}.{f.name}"
        if col in feeds and col not in required and not f.key:
            tgt, reason = feeds[col]
            rules.append({**base, "id": f"TR-{t}-{f.name}-REQ", "family": "tr_mandatory", "field": col, "fields": [col],
                          "severity": "high", "dimension": "completeness", "target_field": tgt,
                          "message": f"{_label(f)} ({col}) is blank but the target needs it for {tgt}",
                          "basis": f"sap/dictionaries/migration/s4hana_mandatory.yaml: {reason}",
                          "why_it_matters": "The target refuses to create the record without it: the load fails "
                                            "for every record in this population until it is filled."})
        if f.key:
            continue
        for tgt, tf in _targets(t, f, target):
            fit = _fit(f, tf)
            if fit:
                tt, tn = tgt.split(".")
                rules.append({**base, "id": f"TR-{t}-{f.name}-FIT-{tt}-{tn}", "family": "tr_fit", "field": col,
                              "fields": [col], "severity": "high", "dimension": "conformity", "target_field": tgt, **fit,
                              "message": f"{_label(f)} ({col}) holds values the target field {tgt} will refuse",
                              "basis": f"source {f.type} {f.length} ({f.provenance}) vs target {tf.type} {tf.length}"
                                       f"{', fixed values' if 'target_values' in fit else ''} ({tf.provenance})",
                              "why_it_matters": "A value longer than the target field is cut or rejected, and a value "
                                                "outside its list is refused at load."})
    return rules


def workbook_rules(book, dictionary, module: str = "") -> list[dict]:
    """TR rules from the new system's migration workbook (SuccessFactors T2 and other load templates): a column
    the workbook marks mandatory, limits in length or binds to a picklist, on the source field that fills it.
    A country-specific column (one definition row per country) binds per row: its mandatory flag holds only on
    rows whose own country is one it lists, and each row's value is checked against that country's picklist."""
    from api.services.migration.workbook import _country_field, _country_tokens, _matched

    base = {"module": module, "check_class": "field_fitness_check", "rule_authority": "generated_field_fitness",
            "severity": "high"}
    rules: list[dict] = []
    seen: set[tuple[str, ...]] = set()
    for sheet in book.sheets:
        cols = {c.header: c for c in sheet.columns}
        for table, hits in _matched(sheet, dictionary).items():
            tdef = dictionary.table(table)
            cf = _country_field(dictionary, table, {g.qualified for g in tdef.fields.values()}) if tdef else None
            country_col = f"{table}.{cf.name}" if cf else None
            for header, f in hits.items():
                c, col = cols[header], f"{table}.{f.name}"
                where = f"workbook sheet {sheet.name}, column {header}"
                per_country = bool(c.country)
                req_tokens = sorted(c.country_mandatory or (_country_tokens(c.country) if c.mandatory else set()))
                wants_req = (c.mandatory and not per_country) or (per_country and req_tokens and country_col)
                if wants_req and ("REQ", col) not in seen and not f.key:
                    seen.add(("REQ", col))
                    rule: dict[str, Any] = {**base, "id": f"TR-{table}-{f.name}-REQ-WB", "family": "tr_mandatory", "field": col,
                            "fields": [col], "dimension": "completeness", "target_field": f"{sheet.name}.{header}",
                            "message": f"{_label(f)} ({col}) is blank but the target workbook requires {header}",
                            "basis": f"{where} is mandatory"}
                    if per_country:
                        rule.update(country_field=country_col, country_mandatory=req_tokens,
                                    basis=f"{where} is mandatory for {', '.join(t for t in req_tokens if len(t) == 3)}"
                                          f" (row country from {country_col})")
                    rules.append(rule)
                fit: dict[str, Any] = {}
                if c.max_length and (not f.length or c.max_length < f.length):
                    fit["target_length"] = c.max_length
                values = book.picklists.get(c.picklist.casefold()) if c.picklist else None
                if values:
                    fit["target_values"] = sorted(values)
                    fit["casefold"] = True  # workbook picklists are stored casefolded
                elif c.country_picklists and country_col:  # no single picklist holds: each row uses its country's
                    by = {t: sorted(v) for t, name in c.country_picklists.items()
                          if name and (v := book.picklists.get(name.casefold()))}
                    if by:
                        fit.update(country_field=country_col, country_values=by, casefold=True)
                        values = by
                if fit and ("FIT", col, header) not in seen:
                    seen.add(("FIT", col, header))
                    rules.append({**base, "id": f"TR-{table}-{f.name}-FIT-WB-{re.sub(r'[^A-Za-z0-9]', '', header)}",
                                  "family": "tr_fit", "field": col, "fields": [col], "dimension": "conformity",
                                  "target_field": f"{sheet.name}.{header}", **fit,
                                  "message": f"{_label(f)} ({col}) holds values the target workbook column {header} "
                                             "will refuse",
                                  "basis": where + (f", max length {c.max_length}" if c.max_length else "")
                                           + (f", picklist {c.picklist}" if values and c.picklist else "")
                                           + (f", picklist per row country from {country_col}"
                                              if "country_values" in fit else "")})
    return rules


def dedupe(rules: list[dict], static_rules: Sequence[dict] = ()) -> list[dict]:
    """Blame each blank mandatory field once. A workbook REQ-WB rule goes when an unconditional null_check or a
    TR-REQ rule already flags the field on every record. A TR-REQ (or REQ-WB) rule whose field this system's
    field status marks required for some groups (FS-*-REQ, e.g. KNB1.AKONT per account group) skips the
    records of those groups: the FS rule flags them, with the configuration as its basis."""
    required = _static_required(static_rules)
    full = {r["field"] for r in rules if r.get("family") == "tr_mandatory" and not r["id"].endswith("-WB")}
    fs: dict[str, list[dict]] = {}
    for r in rules:
        if r.get("check_class") == "field_status_check" and r.get("kind") == "required" and r.get("groups"):
            gf = r["group_field"]
            fs.setdefault(r["field"], []).append(
                {"id": "required_by_field_status", "fields": list(gf) if isinstance(gf, list) else [gf],
                 "values": list(r["groups"]), "rule": r["id"]})
    out = []
    for r in rules:
        if r.get("family") == "tr_mandatory":
            if r["id"].endswith("-WB") and (r["field"] in required or r["field"] in full):
                continue
            if r["field"] in fs:
                cover = fs[r["field"]]
                r = {**r, "covered_by": [{k: v for k, v in x.items() if k != "rule"} for x in cover],
                     "basis": r["basis"] + "; records of groups " + "; ".join(
                         f"{', '.join(x['values'])} are flagged once by {x['rule']}" for x in cover)}
        out.append(r)
    return out


def stored_workbook_rules(session, tenant_id: str, module: str, dictionary) -> list[dict]:
    """``workbook_rules`` for the newest version of each migration workbook stored for ``module``
    (target_templates, uploaded under Migration > Templates). A workbook that no longer parses is logged and
    skipped: it never fails the run."""
    import logging

    from sqlalchemy import text

    from api.services.migration.workbook import apply_column_map, parse_workbook

    rows = session.execute(text(
        "SELECT DISTINCT ON (name) name, filename, column_map, content FROM target_templates "
        "WHERE tenant_id = CAST(:t AS uuid) AND module = :m ORDER BY name, version DESC"),
        {"t": str(tenant_id), "m": module}).fetchall()
    out: list[dict] = []
    for name, filename, column_map, content in rows:
        try:
            book = parse_workbook(bytes(content), filename or "")
            apply_column_map(book, column_map or {})
            out += workbook_rules(book, dictionary, module)
        except Exception as e:  # noqa: BLE001 - a bad workbook must not fail the run
            logging.getLogger("meridian.field_fitness").warning("workbook %s for %s skipped: %s", name, module, e)
    return out
