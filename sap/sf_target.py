"""Live values of a SuccessFactors destination, read once per run: the picklist values and the FO and MDF codes its
writable properties take. GET only (read_entity_set); values, never a write.

What is read comes from the destination's own catalogue (sap.successfactors.catalogue), so it is the same code for
any tenant:

- **Picklists.** Every ``sap:picklist`` on an upsertable property of an upsertable set. Its values are read from
  PickListValueV2 as of today (the picklist version in force), with each value's ``status`` and its label in every
  locale the tenant's PickListValueV2 carries (``label_<locale>``, ``label_defaultValue`` as ``defaultValue``).
- **Codes.** Every set an upsertable property of an upsertable set references through its ``<prop>Nav`` navigation
  (sap.sf_tables.references) whose one non-date key is ``externalCode`` (FO objects, MDF objects) or ``code`` (Position),
  read over its whole history (fromDate 1900-01-01, toDate 9999-12-31) with the start date key, its end date
  (the same name with End for Start, when the type has it) and its status (``status``, else ``effectiveStatus``).

- **Legacy picklists.** A wanted picklist PickListValueV2 does not hold is read from the legacy sets: PicklistOption
  (``id``, the option id a legacy picklist field holds, ``externalCode``, ``status``, and the picklist's
  ``picklistId`` through its ``picklist`` navigation) with the PicklistLabel labels per locale, else the option's
  ``localeLabel``. SAP SuccessFactors API Reference Guide (OData V2), 2H 2026, 6.7.1.9.1 Legacy Picklists, p.312-318:
  a direct call needs Manage System Properties > Picklist Management and Picklists Mappings Set Up (p.312);
  PicklistOption.status is ACTIVE, OBSOLETED or DELETED (p.318), kept as A for ACTIVE. A refusal is kept in
  ``errors`` ("legacy_picklists") and those picklists stay unread: their columns keep the "values not read" note.

A read the destination refuses (permission, feature off) is kept in ``errors`` and the rest goes on.
Cached per tenant and system with the catalogue (api/services/sf_catalogue_cache.target_values).
"""
from __future__ import annotations

from sap.successfactors import DEFAULT, HISTORY_DATES, _LOCALE, _option_id

CODE_KEYS = ("externalCode", "code")
STATUS_PROPS = ("status", "effectiveStatus")
_DATE_TYPES = ("Edm.DateTime", "Edm.DateTimeOffset")
ACTIVE = "A"


def _type(cat: dict, name: str) -> dict:
    return cat["types"].get(cat["sets"][name]["type"]) or {"keys": [], "properties": {}}


def picklist_ids(cat: dict) -> list[str]:
    """Picklists an upsertable property of an upsertable set declares."""
    return sorted({p["picklist"] for n, s in cat["sets"].items() if s["upsertable"]
                   for p in _type(cat, n)["properties"].values() if p["picklist"] and p["upsertable"]})


def code_sets(cat: dict) -> dict[str, dict]:
    """{set: {code, start, end, status, attrs}}: the property names to read for each code list an upsertable property
    of an upsertable set refers to through its ``<prop>Nav`` navigation (a composite parent is not a code list).
    ``attrs`` are the code list's own properties a ``pairs`` rule compares a record against (FOEventReason.event)."""
    out = _code_lists(cat)
    for p in pairs(cat, out):
        out[p["code_set"]].setdefault("attrs", set()).add(p["attribute"])
    for f in fills(cat, out):
        out[f["code_set"]].setdefault("attrs", set()).add(f["field"])
    return {n: {**d, "attrs": sorted(d.get("attrs", ()))} for n, d in out.items()}


def _ref(cat: dict, props: dict, navs: dict, prop: str, lists) -> tuple[str, str] | None:
    """What a property's value names: ("picklist", id) for an sap:picklist, ("set", code list) for a ``<prop>Nav``
    to one of ``lists``; None otherwise."""
    from sap.sf_tables import AUDIT_PROPS, _target_set
    p = props.get(prop) or {}
    if p.get("picklist"):
        return ("picklist", p["picklist"])
    target = _target_set(cat, navs.get(prop + "Nav")) if prop not in AUDIT_PROPS else None
    return ("set", target) if target is not None and target in lists else None


def pairs(cat: dict, lists: dict | None = None) -> list[dict]:
    """Value pairs the destination's catalogue implies, in a stable order: a record of an upsertable set names a
    code of a list through ``via`` (EmpJob.eventReason to FOEventReason) and also holds ``field``, which names the
    same thing (the same sap:picklist, or a navigation to the same code list) as the list's own ``attribute``
    (FOEventReason.event, picklist event). The record's ``field`` must then be the value the code's row in force
    holds in ``attribute``. {set, via, code_set, field, attribute, kind: picklist | set}."""
    lists = _code_lists(cat) if lists is None else lists
    out = []
    for name in sorted(cat["sets"]):
        if not cat["sets"][name]["upsertable"]:
            continue
        t = _type(cat, name)
        props, navs = t["properties"], t.get("navigations", {})
        for via in sorted(props):
            r = _ref(cat, props, navs, via, lists)
            if not props[via]["upsertable"] or not r or r[0] != "set":
                continue
            ct = _type(cat, r[1])
            skip = set(ct["keys"]) | set(STATUS_PROPS) | set(HISTORY_DATES) | {lists[r[1]]["end"]}
            # a code list's default for a record (FOCompany.defaultLocation, FOJobCode.defaultJobLevel) is a
            # proposal the record may override, not a value it must hold
            theirs = {a: x for a in sorted(ct["properties"]) if a not in skip and not a.startswith("default")
                      and (x := _ref(cat, ct["properties"], ct.get("navigations", {}), a, lists))}
            for field in sorted(props):
                mine = _ref(cat, props, navs, field, lists) if field != via else None
                for a, x in theirs.items():
                    if mine and mine == x and mine != ("set", name):
                        out.append({"set": name, "via": via, "code_set": r[1], "field": field, "attribute": a,
                                    "kind": mine[0]})
    # a field two attributes of the list name alike (TimeAccountType's several pay components) pairs with neither:
    # the catalogue does not say which one the record must match
    n: dict[tuple, int] = {}
    for p in out:
        n[(p["set"], p["via"], p["field"])] = n.get((p["set"], p["via"], p["field"]), 0) + 1
    return [p for p in out if n[(p["set"], p["via"], p["field"])] == 1]


def fills(cat: dict, lists: dict | None = None) -> list[dict]:
    """Required fields SuccessFactors can fill on save from a code the record names: a required, writable, non-key
    property ``field`` of an upsertable set, and a code list the record references through ``via`` whose own type
    has a property of the same name (EmpJob.standardHours and Position.standardHours, through EmpJob.position).
    Whether the destination copies it is its configuration (a position-to-job sync rule), so a record without the
    field is a side effect to confirm, not an error, when its ``via`` code holds the value. {set, via, code_set,
    field}, in a stable order."""
    lists = _code_lists(cat) if lists is None else lists
    out = []
    for name in sorted(cat["sets"]):
        if not cat["sets"][name]["upsertable"]:
            continue
        t = _type(cat, name)
        props, navs = t["properties"], t.get("navigations", {})
        for via in sorted(props):
            r = _ref(cat, props, navs, via, lists)
            if not props[via]["upsertable"] or not r or r[0] != "set":
                continue
            theirs = _type(cat, r[1])
            for field in sorted(props):
                d = props[field]
                if (field != via and d["required"] and d["upsertable"] and field not in t["keys"]
                        and field in theirs["properties"] and field not in theirs["keys"]):
                    out.append({"set": name, "via": via, "code_set": r[1], "field": field})
    return out


def _code_lists(cat: dict) -> dict[str, dict]:
    from sap.sf_tables import references

    def writable(e: dict) -> bool:
        prop = _type(cat, e["after"])["properties"].get(e["via"].removesuffix("Nav")) or {}
        return cat["sets"][e["after"]]["upsertable"] and e["via"].endswith("Nav") and bool(prop.get("upsertable"))
    out: dict[str, dict] = {}
    for name in sorted({e["before"] for e in references(cat, cat["sets"]) if writable(e)}):
        t = _type(cat, name)
        props = t["properties"]
        code = [k for k in t["keys"] if k in CODE_KEYS]
        dates = [k for k in t["keys"] if k not in CODE_KEYS and (props.get(k) or {}).get("type") in _DATE_TYPES]
        if len(code) != 1 or len(code) + len(dates) != len(t["keys"]) or len(dates) > 1:
            continue
        start = dates[0] if dates else next((d for d in HISTORY_DATES if d in props), None)
        end = start.replace("Start", "End") if start and "Start" in start else "endDate" if start == "startDate" else None
        out[name] = {"code": code[0], "start": start, "end": end if end in props else None,
                     "status": next((s for s in STATUS_PROPS if s in props), None)}
    return out


def _text(v) -> str | None:
    return None if v is None or v != v or str(v).strip() == "" else str(v).strip()


def target_values(conn, cat: dict) -> dict:
    """{picklists: {picklist: {code: {status, optionId, labels: {locale: text}}}},
    codes: {set: {code, start, end, status (property names), rows: [{code, start, end, status}]}},
    errors: {picklists | set: message}} read from the destination through ``conn.read_entity_set``."""
    out: dict = {"picklists": {}, "codes": {}, "errors": {}}
    wanted = set(picklist_ids(cat))
    if wanted and "PickListValueV2" in cat["sets"]:
        have = _type(cat, "PickListValueV2")["properties"]
        labels = sorted(p for p in have if p == f"label_{DEFAULT}" or _LOCALE.search(p) and p.startswith("label_"))
        select = [p for p in ("PickListV2_id", "externalCode", "optionId", "status") if p in have] + labels
        try:
            df = conn.read_entity_set("PickListValueV2", select=select)
            for r in df.to_dict("records"):
                pl, code = _text(r.get("PickListV2_id")), _text(r.get("externalCode"))
                if pl in wanted and code is not None:
                    out["picklists"].setdefault(pl, {})[code] = {
                        "status": _text(r.get("status")), "optionId": _option_id(r.get("optionId")) or None,
                        "labels": {p[6:]: t for p in labels if (t := _text(r.get(p)))}}
        except Exception as e:  # noqa: BLE001 - the destination's answer is the result
            out["errors"]["picklists"] = str(e)[:300]
    if missing := wanted - set(out["picklists"]):
        _legacy_values(conn, cat, missing, out)
    # ponytail: every referenced list is read in full; on one test tenant EmployeeTime and TimeAccount (referenced
    # by writable time properties) were 167k of 199k rows. Add a per-system skip list if the cache row grows too big.
    for name, d in code_sets(cat).items():
        select = [p for p in (d["code"], d["start"], d["end"], d["status"], *d.get("attrs", ())) if p]
        try:
            df = (conn.read_entity_set(name, select=select, from_date="1900-01-01", to_date="9999-12-31")
                  if d["start"] else conn.read_entity_set(name, select=select))
        except Exception as e:  # noqa: BLE001
            out["errors"][name] = str(e)[:300]
            continue
        rows = [{**{k: _text(r.get(d[k])) if d[k] else None for k in ("code", "start", "end", "status")},
                 **({"attrs": {a: _text(r.get(a)) for a in d["attrs"]}} if d.get("attrs") else {})}
                for r in df.to_dict("records")]
        out["codes"][name] = {**d, "rows": [r for r in rows if r["code"] is not None]}
    return out


LEGACY_ACTIVE = "ACTIVE"  # PicklistOption.status, [G] p.318


def _legacy_values(conn, cat: dict, wanted: set[str], out: dict) -> None:
    """Fill ``out["picklists"]`` with the legacy options of ``wanted`` picklists (PicklistOption, PicklistLabel),
    reading only the properties the destination's $metadata names. Labels are best effort: a PicklistLabel refusal
    leaves each option its ``localeLabel`` (the API user's locale)."""
    from sap.successfactors import legacy_picklist_options
    if "PicklistOption" not in cat["sets"]:
        return
    t = _type(cat, "PicklistOption")
    names = {**t["properties"], **t.get("navigations", {})}
    select = [p for p in ("id", "externalCode", "status", "localeLabel", "picklist/picklistId")
              if p.split("/")[0] in names]
    try:
        kw = {"expand": ["picklist"]} if "picklist/picklistId" in select else {}
        options = conn.read_entity_set("PicklistOption", select=select, **kw).to_dict("records")
    except Exception as e:  # noqa: BLE001 - the destination's answer is the result (403 without picklist admin)
        out["errors"]["legacy_picklists"] = str(e)[:300]
        return
    labels: list[dict] = []
    if "PicklistLabel" in cat["sets"]:
        try:
            labels = conn.read_entity_set("PicklistLabel", select=["optionId", "locale", "label"]).to_dict("records")
        except Exception as e:  # noqa: BLE001
            out["errors"]["legacy_picklist_labels"] = str(e)[:300]
    local = {_option_id(o.get("id")): _text(o.get("localeLabel")) for o in options}
    for o in legacy_picklist_options(options, labels):
        if o["picklist"] not in wanted:
            continue
        status = _text(o.get("status"))
        lab = o["labels"] or ({DEFAULT: local[o["optionId"]]} if local.get(o["optionId"]) else {})
        out["picklists"].setdefault(o["picklist"], {})[str(o["externalCode"])] = {
            "status": ACTIVE if (status or LEGACY_ACTIVE).upper() == LEGACY_ACTIVE else status,
            "optionId": o["optionId"] or None, "labels": lab}


def active_values(values: dict, picklist: str, locale: str | None = None) -> dict[str, str | None]:
    """{value: label in ``locale``} of a picklist's active values (status A), each under its code and, when it has
    one, its optionId: a legacy picklist field holds the option id, an MDF one the code (as sap/sf_tables
    .picklist_values reads them). The label falls back as pick_label."""
    from sap.successfactors import pick_label
    out: dict[str, str | None] = {}
    for c, v in (values.get("picklists", {}).get(picklist) or {}).items():
        if (v.get("status") or ACTIVE) == ACTIVE:
            label = pick_label(v.get("labels") or {}, locale)[0]
            out[c] = label
            if v.get("optionId"):
                out[str(v["optionId"])] = label
    return out


def codes_on(values: dict, entity: str, date: str) -> set[str]:
    """Codes of ``entity`` in force on ``date`` (ISO): a row whose start is on or before it and whose end is after it
    or open, and whose status, when the set has one, is active."""
    d = values["codes"].get(entity) or {"rows": []}
    return {r["code"] for r in d["rows"] if (r["start"] or "")[:10] <= date
            and (not r["end"] or r["end"][:10] >= date) and (r["status"] or ACTIVE) == ACTIVE}
