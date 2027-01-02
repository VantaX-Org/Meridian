"""Target rules: the checks a SuccessFactors destination applies to a load, generated from that destination's own
catalogue (sap.successfactors.catalogue of its $metadata) and its live values (sap.sf_target.target_values), for
every upsertable set and property, and for every set that loads from an Admin Center import file instead
(api.services.migration.move_order.import_only: its import columns, checked on the file's rows). The same code gives every tenant its own rules: nothing here names a tenant's
set, field, picklist, code or country.

Families, the check class each uses and what the constraint comes from:

============== ==================== ==========================================================================
family         check class          source
============== ==================== ==========================================================================
required       null_check           key property, or ``sap:required="true"`` on a writable property [A]
max_length     regex_check          ``MaxLength`` of an Edm.String property [B]
type           regex_check          Edm type; ``Precision`` and ``Scale`` of Edm.Decimal [B][C]
picklist       domain_value_check   ``sap:picklist``; the active values PickListValueV2 holds (live)
reference      in_force_check       ``<prop>Nav`` to a code list; its rows in force on the record's date (live)
pair           in_force_check       the record and the code list name the same picklist or list (sap.sf_target.pairs)
first_record   in_force_check       a picklist pair, the project's allowed first values (``params``)
key_unique     uniqueness_check     the entity key, seqNumber included: one record per key [D]
date_range     cross_field_check    the effective start and end date properties
continuity     interval_check       effective-dated sets without seqNumber: no overlap and no gap per business key
csf_country    domain_value_check   a country family member (``PerGlobalInfo<CTY>``): its ``country`` is <CTY>
csf_required   null_check           ``sap:required`` on a country family member: required for that country [A]
format         format_check         an SAP standard bank property: ``iban`` ISO 13616 check digits [E],
               regex_check          ``businessIdentifierCode`` ISO 9362 [E]
module_route   domain_value_check   a write the module API limits: TimeAccountDetail.bookingType MANUAL_ADJUSTMENT [F]
============== ==================== ==========================================================================

[A] SAP SuccessFactors API Reference Guide (OData V2), 6.2.4 "OData Annotations for Properties", p.93-94:
    sap:required, sap:upsertable, sap:picklist.
[B] OData Version 2.0 CSDL, Property facets MaxLength, Precision, Scale (https://www.odata.org/documentation/odata-
    version-2-0/overview/ section 6, "Entity Data Model").
[C] OData Version 2.0 URI conventions, "Literal form of Edm primitive types" (section 6): Edm.Boolean true|false,
    Edm.DateTime and Edm.DateTimeOffset ISO 8601, Edm.Int16/32/64 and Edm.Byte integers.
[D] SAP SuccessFactors API Reference Guide (OData V2), EmpJob "Business Keys: userId + startDate + seqNumber"
    (and p.37578 of the guide text: MCPD entities carry seqNumber as a business key).
[E] ISO 13616 (IBAN, mod-97 check digits: checks.types.format_check.valid_iban) and ISO 9362 (BIC: 4 letters bank,
    2 letters country, 2 location, optional 3 branch); the properties are SAP's standard ``iban`` and
    ``businessIdentifierCode`` of PaymentInformationDetailV3 and Bank ([G] 6.7.4.11 p.1191-1219).
[F] SAP SuccessFactors API Reference Guide (OData V2), 6.7.4.16.1.21 TimeAccountDetail, p.1441: the OData API is
    meant to create MANUAL_ADJUSTMENT details only; accruals and entitlements are calculated by Time Off.

Rules are stored per destination system (sf_target_rules, migration 243) and never written to YAML, so the claim
counts do not include them. A curated YAML rule on the same SF property and check class wins: the generated rule
takes its severity and message and names it (``curated``).

``dry_run`` runs the rules on target-shaped records ({set: [(key, payload)]}, the shape the load sends) and gives
the result per record. Nothing is sent to the destination."""
from __future__ import annotations

import functools
from collections import Counter
import glob
import re
from pathlib import Path

import pandas as pd

from sap.rule_text import keyed, msg
from sap.sf_tables import _business_key, _target_set, module_for
from sap.sf_target import active_values
from sap.successfactors import HISTORY_DATES

PREFIX = "SFT"
AUTHORITY = "target_catalogue"
# family: (id part, severity, dimension). High: SuccessFactors rejects the record. Medium and low: the record
# loads, but it breaks a rule the destination's own configuration states.
FAMILIES = {
    "required": ("REQ", "high", "completeness"), "max_length": ("LEN", "high", "validity"),
    "type": ("TYPE", "high", "validity"), "picklist": ("PICK", "high", "validity"),
    "reference": ("REF", "high", "consistency"), "pair": ("PAIR", "low", "consistency"),
    "first_record": ("FIRST", "high", "consistency"), "key_unique": ("UNIQ", "high", "uniqueness"),
    "date_range": ("DATE", "high", "consistency"), "continuity": ("IVL", "medium", "consistency"),
    "csf_country": ("CSF", "high", "validity"), "csf_required": ("CSFREQ", "high", "completeness"),
    "self_reference": ("SELF", "high", "consistency"), "format": ("FMT", "high", "validity"),
    "module_route": ("ROUTE", "high", "validity")}
# SAP standard properties whose values follow a published standard [E], and the check that proves it
FORMATS = {"iban": {"check_class": "format_check", "format": "iban", "std": "ISO 13616 check digits"},
           "businessIdentifierCode": {"check_class": "regex_check", "std": "ISO 9362",
                                      "pattern": r"^[A-Z]{4}[A-Z]{2}[A-Z0-9]{2}([A-Z0-9]{3})?\Z"}}
# writes a module API limits to some values [F]: {(set, property): allowed values}
ROUTE_VALUES = {("TimeAccountDetail", "bookingType"): ["MANUAL_ADJUSTMENT"]}
_DOC = "SAP SuccessFactors API Reference Guide (OData V2) 6.2.4, p.93-94"
_CSDL = "OData V2 CSDL property facets"
_DATE_TYPES = ("Edm.DateTime", "Edm.DateTimeOffset")
_INT_DIGITS = {"Edm.Byte": 3, "Edm.Int16": 5, "Edm.Int32": 10, "Edm.Int64": 19}
_NUMBER = r"^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?\Z"
_DATE = (r"^(/Date\(-?\d+([+-]\d{4})?\)/|\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])"
         r"(T([01]\d|2[0-3]):[0-5]\d(:[0-5]\d(\.\d+)?)?(Z|[+-]\d{2}:\d{2})?)?)\Z")
_ENDS = {"effectiveStartDate": "effectiveEndDate", "startDate": "endDate"}


def _type_pattern(p: dict) -> str | None:
    t = p["type"]
    if t in _DATE_TYPES:
        return _DATE
    if t == "Edm.Boolean":
        return r"^(?i:true|false)\Z"
    if t in _INT_DIGITS:
        return rf"^[+-]?\d{{1,{_INT_DIGITS[t]}}}\Z"
    if t == "Edm.Decimal" and p.get("precision"):
        scale = p.get("scale") or 0
        whole = max(p["precision"] - scale, 0)
        frac = rf"(\.\d{{0,{scale}}})?" if scale else r"(\.0*)?"
        return rf"^[+-]?(?=\.?\d)\d{{0,{whole}}}{frac}\Z"
    if t in ("Edm.Decimal", "Edm.Double", "Edm.Single"):
        return _NUMBER
    return None


@functools.lru_cache(maxsize=1)
def _curated_index() -> dict[tuple[str, str], dict]:
    """{("Set.prop", check class): curated rule}: every hand-written SF YAML rule whose field the canonical SF
    dictionary sources from one SF property, without applies_when (a scoped rule is not the same constraint)."""
    import yaml
    root = Path(__file__).resolve().parents[1]
    canon = yaml.load(open(root / "sap" / "dictionaries" / "canonical" / "successfactors.yaml"),
                      Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))["tables"]
    source = {f"{t}.{f}": src for t, d in canon.items() for f, v in (d.get("fields") or {}).items()
              if re.fullmatch(r"[A-Za-z]\w*\.[A-Za-z]\w*", src := str(v.get("source") or "").split(" ")[0])}
    out: dict[tuple[str, str], dict] = {}
    for path in sorted(glob.glob(str(root / "checks" / "rules" / "successfactors" / "*.yaml"))):
        for r in (yaml.load(open(path), Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader)) or {}).get("rules") or []:
            if isinstance(r, dict) and r.get("field") in source and not r.get("applies_when") \
                    and r.get("enabled", True):
                out.setdefault((source[r["field"]], r["check_class"]), r)
    return out


def _rule(family: str, s: str, module: str, prop: str, check_class: str, message: str, source: str,
          curated: dict | None, **body) -> dict:
    part, severity, dimension = FAMILIES[family]
    r = {"id": f"{PREFIX}-{part}-{s}-{prop}", "module": module, "set": s, "field": f"{s}.{prop}",
         "check_class": check_class, "severity": severity, "dimension": dimension, "message": message,
         "source": source, "rule_authority": AUTHORITY, "generated": True, "family": family, **keyed(message), **body}
    c = (curated or {}).get((f"{s}.{prop}", check_class))
    if c:
        r.update(severity=c.get("severity", severity), message=c.get("message") or message, curated=c["id"])
    return r


def _country_key(t: dict) -> str | None:
    """The property a country family member keys or tags its country in (PerGlobalInfo<CTY>.country)."""
    return "country" if "country" in t["properties"] else None


def generate(cat: dict, params: dict | None = None, curated: dict | None = None) -> dict:
    """{"rules": [...], "gaps": [...]} for every upsertable set of the destination catalogue ``cat``, in a stable
    order. ``params`` is project data: ``first_record`` {picklist id: [values a first record may hold]}. ``curated``
    defaults to the SF YAML index (``_curated_index``); pass {} for none. A gap names a rule that needs data the
    catalogue does not hold."""
    from sap.sf_target import code_sets, fills, pairs
    params = params or {}
    curated = _curated_index() if curated is None else curated
    first = params.get("first_record") or {}
    lists = code_sets(cat)
    rules: list[dict] = []
    gaps: list[str] = []
    by_set: dict[str, list[dict]] = {}
    for p in pairs(cat):
        by_set.setdefault(p["set"], []).append(p)
    filled: dict[tuple[str, str], list[dict]] = {}
    for f in fills(cat):
        filled.setdefault((f["set"], f["field"]), []).append(f)
    # a code SF copies several required fields from is a template of the record (EmpJob.position), not a parent
    per_via = Counter((f["set"], f["via"]) for ff in filled.values() for f in ff)
    copies = {k for k, n in per_via.items() if n > 1}
    from api.services.migration.move_order import import_only, sent_props
    for s in sorted(cat["sets"]):
        meta = cat["sets"][s]
        if not meta["upsertable"] and not import_only(s, cat):
            continue
        sent = sent_props(cat, s)  # an import file's columns, a goal insert's creatable properties
        t = cat["types"].get(meta["type"]) or {"keys": [], "properties": {}, "navigations": {}}
        keys, props, navs = t["keys"], t["properties"], t.get("navigations", {})
        module = module_for(meta["tags"])
        family = meta.get("family")
        csf = bool(family and re.fullmatch(r"[A-Z]{3}", family[1]))
        writable = {p: v for p, v in props.items() if ((v["upsertable"] if sent is None else p in sent) or p in keys)
                    and v["type"] != "Edm.Binary" and "password" not in p.lower()}

        def add(fam: str, prop: str, cls: str, msg: str, src: str, **body) -> None:
            rules.append(_rule(fam, s, module, prop, cls, msg, src, curated, **body))
        for p, v in writable.items():
            if p in keys or v["required"]:
                fam = "csf_required" if csf and p not in keys else "required"
                via = [{"via": f"{s}.{f['via']}", "set": f["code_set"], "attribute": p}
                       for f in filled.get((s, p), ())]
                add(fam, p, "null_check", msg("{field} is required by the destination and blank", field=f"{s}.{p}"),
                    f"$metadata {s}.{p}: " + ("key" if p in keys else f"sap:required=true ({_DOC})")
                    + (f"; SF can fill it on save from {', '.join(v['set'] + '.' + p for v in via)}" if via else ""),
                    **({"filled_from": via} if via else {}))
        for p, v in writable.items():
            if v["type"] == "Edm.String" and v.get("max_length"):
                add("max_length", p, "regex_check", msg("{field} is longer than {n} characters", field=f"{s}.{p}", n=v["max_length"]),
                    f"$metadata {s}.{p}: MaxLength={v['max_length']} ({_CSDL})",
                    pattern=rf"^[\s\S]{{0,{v['max_length']}}}\Z")
            if pat := _type_pattern(v):
                facets = f" Precision={v['precision']} Scale={v.get('scale') or 0}" if v.get("precision") else ""
                add("type", p, "regex_check", msg("{field} is not a valid {type}", field=f"{s}.{p}", type=f"{v['type']}{facets}"),
                    f"$metadata {s}.{p}: Type={v['type']}{facets} ({_CSDL})", pattern=pat)
            if v["picklist"]:
                add("picklist", p, "domain_value_check",
                    msg("{field} is not an active value of picklist {picklist} in the destination", field=f"{s}.{p}",
                        picklist=v["picklist"]),
                    f"$metadata {s}.{p}: sap:picklist={v['picklist']}; values: destination PickListValueV2, status A",
                    picklist=v["picklist"])
        start = next((k for k in keys if k in HISTORY_DATES), None) or (
            "effectiveStartDate" if meta["effective_dated"] and "effectiveStartDate" in props else None)
        for p, v in writable.items():
            target = _target_set(cat, navs.get(p + "Nav"))
            if target in lists and not v["picklist"]:
                add("reference", p, "in_force_check",
                    msg("{field} names a {target} that is not active in the destination on the record's date",
                        field=f"{s}.{p}", target=target),
                    f"$metadata {s}.{p}Nav -> {target}; codes: destination {target} rows by effective date",
                    reference_set=target, as_of_field=f"{s}.{start}" if start else None)
        for pr in by_set.get(s, ()):
            # its attributes are defaults the record may differ from, not a constraint (a test tenant's own job
            # history differs from the position's in most rows)
            if pr["field"] not in props or (s, pr["via"]) in copies:
                continue
            add("pair", f"{pr['via']}-{pr['field']}", "in_force_check",
                msg("{field} differs from {attribute} of the record's {via}", field=f"{s}.{pr['field']}",
                    attribute=f"{pr['code_set']}.{pr['attribute']}", via=pr["via"]),
                f"$metadata: {s}.{pr['field']} and {pr['code_set']}.{pr['attribute']} name the same "
                f"{'picklist' if pr['kind'] == 'picklist' else 'code list'}; {s}.{pr['via']}Nav -> {pr['code_set']}",
                field=f"{s}.{pr['via']}", mode="pair", reference_set=pr["code_set"],
                picklist=props[pr["field"]]["picklist"] if pr["kind"] == "picklist" else None, attribute=pr["attribute"],
                pair_field=f"{s}.{pr['field']}", as_of_field=f"{s}.{start}" if start else None)
        group = _business_key(keys)
        for pr in by_set.get(s, ()):
            pl = props.get(pr["field"], {}).get("picklist") if pr["kind"] == "picklist" else None
            if not pl or not start or not group:
                continue
            if pl not in first:
                gaps.append(f"first_record {s}.{pr['field']}: which values of picklist {pl} a first record may hold "
                            f"is project data (params.first_record.{pl})")
                continue
            add("first_record", pr["field"], "in_force_check",
                msg("The first {set} record of a {group} does not hold a first value of picklist {picklist}", set=s,
                    group=", ".join(group), picklist=pl),
                f"$metadata {s}.{pr['field']} sap:picklist={pl}, via {pr['via']} -> {pr['code_set']}."
                f"{pr['attribute']}; allowed first values: project params", mode="first",
                reference_set=pr["code_set"], attribute=pr["attribute"], pair_field=f"{s}.{pr['field']}",
                picklist=pl, field=f"{s}.{pr['via']}", group_by=[f"{s}.{k}" for k in group], as_of_field=f"{s}.{start}",
                allowed_values=sorted(first[pl]))
        for m, nav in _self_references(cat, s, t, group):
            add("self_reference", m, "in_force_check",
                msg("{field} names a {owner} with no {set} record on this record's date", field=f"{s}.{m}", owner=group[0],
                    set=s),
                f"$metadata {s}: {nav} and the owner navigation lead to the same {t['navigations'][nav]}"
                f" type; a {group[0]} is in force from its {s} records' {start}", reference_set=s,
                as_of_field=f"{s}.{start}" if start else None, self_key=f"{s}.{group[0]}",
                self_start=f"{s}.{start}" if start else None)
        if keys:
            add("key_unique", keys[0], "uniqueness_check", msg("Two {table} records share the key {keys}", table=s, keys=", ".join(keys)),
                f"$metadata {s} Key: {', '.join(keys)}", fields=[f"{s}.{k}" for k in keys])
        end = _ENDS.get(start or "")
        if start and end in props:
            add("date_range", start, "cross_field_check", msg("{set} record ends before it starts", set=s),
                f"$metadata {s}: {start} and {end}", require_populated=True,
                fail_when=f"`{s}.{start}`.str.slice(0, 10) > `{s}.{end}`.str.slice(0, 10)")
            if group and "seqNumber" not in keys:
                add("continuity", start, "interval_check",
                    msg("{set} periods of one {group} overlap or leave a gap", set=s, group=", ".join(group)),
                    f"$metadata {s}: effective dated on {start}/{end}, business key {', '.join(group)}",
                    group_by=[f"{s}.{k}" for k in group], start=f"{s}.{start}", end=f"{s}.{end}", mode="continuous")
        for p, v in writable.items():
            if (fmt := FORMATS.get(p)) and v["type"] == "Edm.String":
                add("format", p, fmt["check_class"], msg("{field} fails the {standard}", field=f"{s}.{p}", standard=fmt["std"], texts=("standard",)),
                    f"{fmt['std']} on SAP's standard {s}.{p} ([E])",
                    **{k: fmt[k] for k in ("format", "pattern") if k in fmt})
            if allowed := ROUTE_VALUES.get((s, p)):
                add("module_route", p, "domain_value_check",
                    msg("{field} is not {values}: the API creates no other", field=f"{s}.{p}", values=" or ".join(allowed)), "[F]",
                    allowed_values=list(allowed))
        if csf and (ck := _country_key(t)):
            add("csf_country", ck, "domain_value_check", msg("{set} holds a record for another country than {country}", set=s, country=family[1]),
                f"$metadata: {s} is the {family[1]} member of country family {family[0]}",
                allowed_values=[family[1]])
    return {"rules": rules, "gaps": sorted(set(gaps))}


def _self_references(cat: dict, s: str, t: dict, group: list[str]) -> list[tuple[str, str]]:
    """[(property, navigation)]: writable properties of an effective-dated set that name another record owner of
    the same set (EmpJob.managerId: its ``managerEmploymentNav`` leads to EmpEmployment, the type EmpJob's own
    ``employmentNav`` reaches through its key userId). A property is matched to a navigation named after it,
    without its ``Id`` suffix."""
    navs = t.get("navigations", {})
    if len(group) != 1 or not any(k in HISTORY_DATES for k in t["keys"]):
        return []
    owners = {typ for typ in navs.values()
              if (ts := _target_set(cat, typ)) and group[0] in cat["sets"][ts]["keys"]}
    out = []
    for m, d in sorted(t["properties"].items()):
        stem = re.sub(r"_?[Ii]d$", "", m)
        if m == group[0] or not d["upsertable"] or stem == m or len(stem) < 3:
            continue
        via = next((n for n, typ in sorted(navs.items()) if typ in owners and n.startswith(stem)), None)
        if via:
            out.append((m, via))
    return out


def summary(generated: dict) -> dict:
    """Counts for a report: rules, by family, by module, sets covered, curated, gaps."""
    fam: dict[str, int] = {}
    mod: dict[str, int] = {}
    for r in generated["rules"]:
        fam[r["family"]] = fam.get(r["family"], 0) + 1
        mod[r["module"]] = mod.get(r["module"], 0) + 1
    return {"rules": len(generated["rules"]), "by_family": dict(sorted(fam.items())),
            "by_module": dict(sorted(mod.items())), "sets": len({r["set"] for r in generated["rules"]}),
            "curated": sum(1 for r in generated["rules"] if r.get("curated")), "gaps": len(generated["gaps"])}


def prepare(rule: dict, values: dict | None) -> dict | str:
    """The rule with the destination's live values it judges against, or why it cannot run."""
    values = values or {}
    if rule["check_class"] == "domain_value_check" and rule.get("picklist"):
        pl = (values.get("picklists") or {}).get(rule["picklist"])
        if not pl:
            return f"picklist {rule['picklist']} not read from the destination"
        return {**rule, "_live_reference": set(active_values(values, rule["picklist"]))}
    if rule.get("self_key"):
        return rule  # its codes are the load's own records (dry_run)
    if rule["check_class"] == "in_force_check":
        d = (values.get("codes") or {}).get(rule["reference_set"])
        if d is None:
            return f"{rule['reference_set']} not read from the destination"
        if rule.get("attribute") and rule["attribute"] not in (d.get("attrs") or []):
            return f"{rule['reference_set']}.{rule['attribute']} not read from the destination"
        pl = (values.get("picklists") or {}).get(rule.get("picklist") or "") or {}
        # a legacy picklist value may be sent as its optionId: compare it as its code
        aliases = {v["optionId"]: c for c, v in pl.items() if v.get("optionId")}
        return {**rule, "_codes": d["rows"], **({"_aliases": aliases} if aliases else {})}
    return rule


def _frame(s: str, records: list, cat_props: dict) -> tuple[pd.DataFrame, pd.DataFrame, list[str]]:
    """(as sent, dates as ISO days, record keys) of one set's records; columns ``<set>.<prop>``."""
    from checks.types.in_force_check import iso_day
    keys = [k for k, _ in records]
    raw = pd.DataFrame([p for _, p in records]).astype(object).add_prefix(f"{s}.")
    raw.index = range(len(raw))
    norm = raw.copy()
    for p, v in cat_props.items():
        if v["type"] in _DATE_TYPES and f"{s}.{p}" in norm:
            day = iso_day(norm[f"{s}.{p}"])
            norm[f"{s}.{p}"] = day.where(day != "", norm[f"{s}.{p}"])
    return raw, norm, keys


def _own_periods(df: pd.DataFrame, key: str, start: str | None) -> list[dict]:
    """Code rows from the load's own records: each owner in force from each record's start to the day before its
    next one (the last open), as SuccessFactors derives an effective-dated record's end."""
    from checks.types.in_force_check import iso_day
    if not start or start not in df.columns:
        return [{"code": c, "start": None, "end": None, "status": None} for c in df[key].dropna().astype(str).unique()]
    w = pd.DataFrame({"code": df[key].astype("string").str.strip(), "start": iso_day(df[start])})
    w = w[w["code"].notna() & (w["start"] != "")].drop_duplicates().sort_values(["code", "start"])
    nxt = w.groupby("code")["start"].shift(-1)
    end = (pd.to_datetime(nxt, errors="coerce") - pd.Timedelta(days=1)).dt.strftime("%Y-%m-%d")
    return [{"code": c, "start": b, "end": e if isinstance(e, str) else None, "status": None}
            for c, b, e in zip(w["code"], w["start"], end)]


def _filled_on_save(rule: dict, df: pd.DataFrame, failing: pd.Series, values: dict | None) -> dict[int, str]:
    """{row: side effect} for the blank required values SF fills on save from a code the record names: the code's
    row in force holds the field (or the destination's values were not read, so it may). A code whose row holds
    no value leaves the error."""
    from checks.types.in_force_check import InForceCheck
    out: dict[int, str] = {}
    rows = failing[failing].index
    for v in rule["filled_from"]:
        if v["via"] not in df.columns:
            continue
        d = ((values or {}).get("codes") or {}).get(v["set"])
        known = d is not None and v["attribute"] in (d.get("attrs") or [])
        hit = pd.Series(dtype=object)
        if d is not None and known:
            start = next((c for c in (rule.get("as_of_field"), f"{rule['set']}.startDate",
                                      f"{rule['set']}.effectiveStartDate") if c and c in df.columns), None)
            chk = InForceCheck({"field": v["via"], "as_of_field": start, "attribute": v["attribute"],
                                "_codes": d["rows"]})
            hit = chk._row_in_force(df).set_index("i")["attr"]
        for i in rows:
            code = df.at[i, v["via"]]
            if i in out or code is None or code != code or str(code).strip() == "":
                continue
            if not known:
                out[i] = msg("loads with side effects: SF fills {field} on save from {set} {code} when its configuration copies "
                             "it ({attribute} not read from the destination)", field=rule["field"], set=v["set"],
                             code=code, attribute=f"{v['set']}.{v['attribute']}")
            elif (val := hit.get(i)) is not None and val == val and str(val).strip():
                out[i] = msg("loads with side effects: SF fills {field} on save from {set} {code} ({value})",
                             field=rule["field"], set=v["set"], code=code, value=val)
    return out


def dry_run(cat: dict | None, rules: list[dict], records: dict[str, list], values: dict | None = None) -> dict:
    """Run ``rules`` on target-shaped ``records`` ({set: [(record key, payload)]}) before a load; nothing is sent.
    ``cat`` is an SF catalogue (its date types read as ISO days); None for a destination without one, such as the
    DDIC target rules of sap/ddic_target_rules.py.

    Returns {"records": {set: {key: [{rule, severity, message, family}]}} (only records a rule fails),
    "rules": {rule id: {checked, failed}}, "not_run": {rule id: why}}. The type rules judge values as sent; the
    others read dates as ISO days, so an OData ``/Date(ms)/`` and ``2020-01-01`` compare alike."""
    from checks.runner import REGISTRY
    out: dict = {"records": {}, "rules": {}, "not_run": {}}
    by_set: dict[str, list[dict]] = {}
    for r in rules:
        by_set.setdefault(r["set"], []).append(r)
    for s, recs in records.items():
        if not recs or s not in by_set:
            continue
        cat_ = cat or {"types": {}, "sets": {}}
        props = (cat_["types"].get(cat_["sets"].get(s, {}).get("type", "")) or {}).get("properties", {})
        raw, norm, keys = _frame(s, list(recs), props)
        found = out["records"].setdefault(s, {})
        for rule in by_set[s]:
            ready = prepare(rule, values)
            if isinstance(ready, str):
                out["not_run"][rule["id"]] = ready
                continue
            df = raw if rule["family"] in ("type", "max_length") else norm
            if ready.get("self_key"):
                if ready["self_key"] not in df.columns:
                    continue
                ready = {**ready, "_codes": _own_periods(df, ready["self_key"], ready.get("self_start"))}
            check = REGISTRY[rule["check_class"]](ready)
            if rule["check_class"] == "null_check" and rule["field"] not in df.columns:
                df = df.assign(**{rule["field"]: None})  # a required property the load does not send is blank
            if any(c not in df.columns for c in check.columns()):
                continue  # the load does not send this property
            ev = check.evaluate(df)
            if ev is None:
                out["not_run"][rule["id"]] = "nothing to judge against"
                continue
            failing = ev.failing
            if ready.get("self_key"):  # an owner the load does not hold is judged by the destination, not here
                own = set(df[ready["self_key"]].astype("string").str.strip().dropna())
                held = df[ready["field"]].astype("string").str.strip().isin(own).fillna(False).astype(bool)
                failing = failing & held
                ev.population = ev.population & held
            side = _filled_on_save(ready, df, failing, values) if ready.get("filled_from") else {}
            out["rules"][rule["id"]] = {"checked": int(ev.population.sum()), "failed": int(failing.sum()) - len(side)}
            for i in failing[failing].index:
                f = ({"rule": rule["id"], "severity": "low", "family": "side_effect", "message": side[i], **keyed(side[i])}
                     if i in side else {"rule": rule["id"], "severity": rule["severity"], "message": rule["message"],
                                        "family": rule["family"],
                                        **({k: rule[k] for k in ("message_key", "message_params") if k in rule})})
                found.setdefault(keys[i], []).append(f)
        if not found:
            out["records"].pop(s)
    return out


def step_findings(cat: dict | None, rules: list[dict], entity: str, records: list, values: dict | None = None
                  ) -> dict[str, list[tuple[str, str]]]:
    """The dry-run findings of one load step's records, in the shape the move's dry run keeps per record
    ({record key: [(error | warning, text)]}): a high rule is an error, the rest warnings."""
    got = dry_run(cat, rules, {entity: records}, values)["records"].get(entity, {})
    return {k: [("error" if f["severity"] == "high" else "warning", f"{f['rule']}: {f['message']}") for f in fs]
            for k, fs in got.items()}
