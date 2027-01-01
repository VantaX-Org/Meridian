"""Where each SuccessFactors set of a move loads, and the route of a set OData does not write (slice L9).

**Wave.** The destination catalogue's references (sap.sf_tables.references: a ``<prop>Nav`` navigation, a
composite MDF child) plus any edges the mapping pack adds (``load_order``) are the default: a set loads in the
wave of the latest set it references, never before it. SF_MOVE_STAGES is the fallback: a set a stage names starts
in that stage, a set no stage names starts in the first stage of the module its sap:tagcollection names, and is
then moved after whatever it references. Every placement carries its reason.

**Route.** A set the destination marks not upsertable (sap:upsertable on the set, as the L1 pre-flight decides)
is never sent to /upsert. It gets a stated route: the module API SAP documents for it, an SF import, or the
archive file. SAP SuccessFactors API Reference Guide (OData V2), 2H 2026 ([G]),
https://help.sap.com/doc/a7c08a422cc14e1eaaffee83610a981d/2611/en-US/SF_HCM_OData_API_DEV.pdf.
"""
from __future__ import annotations

from typing import Iterable, Optional

# SAP-documented write routes for sets OData V2 does not write ([G], gaps.md R7). First match wins.
MODULE_API: tuple[tuple[tuple[str, ...], str], ...] = (
    (("NominationTarget", "Successor", "TalentPool"),
     "module API: NominationService upsertNomination (OData V4, isPoolNomination for talent pools), [G] p.3137"),
    (("ONB2Process",), "module API: initiateOnboardingForUser (an ONB2Process insert does not start onboarding), [G]"),
    (("EmployeeTimeSheet*", "TimeRecording"),
     "module API: ExternalTimeData upsert (EmployeeTimeSheet and TimeRecording are query only), [G] 6.7.4.16.2.1 "
     "p.1574-1576, 6.7.4.16.2.6 p.1593"),
)
# A route Meridian sends itself: the set's records go to this entity on /upsert instead, when the destination
# has it upsertable ([G] p.1575: "must be used every time a customer wants to import external time data").
MODULE_SEND: tuple[tuple[tuple[str, ...], str], ...] = (
    (("EmployeeTimeSheet*", "TimeRecording"), "ExternalTimeData"),
)
# An MDF object (the catalogue gives it the MDF system properties) goes in through Import and Export Data
# (KBA 2163074, https://userapps.support.sap.com/sap/support/knowledge/en/2163074: MDF and FO imports).
MDF_MARKER = "mdfSystem"
MDF_IMPORT = "SF import: Import and Export Data (MDF object), KBA 2163074"
ARCHIVE = "archive file"


def _match(name: str, patterns: Iterable[str]) -> bool:
    return any(name == p or (p.endswith("*") and name.startswith(p[:-1])) for p in patterns)


def route_of(entity: str, cat: Optional[dict]) -> Optional[str]:
    """None when the destination takes the set on /upsert (or the catalogue is not known); else its route."""
    s = (cat or {}).get("sets", {}).get(entity)
    if s is None or s.get("upsertable"):
        return None
    for patterns, route in MODULE_API:
        if _match(entity, patterns):
            return route
    props = ((cat or {})["types"].get(s["type"]) or {}).get("properties") or {}
    if any(p.startswith(MDF_MARKER) for p in props):
        return MDF_IMPORT
    return ARCHIVE


def module_send(entity: str, cat: Optional[dict]) -> Optional[str]:
    """The entity a module route writes ``entity``'s records to, when the destination takes it on /upsert."""
    for patterns, target in MODULE_SEND:
        if _match(entity, patterns) and ((cat or {}).get("sets", {}).get(target) or {}).get("upsertable"):
            return target
    return None


def _floor(entity: str, cat: Optional[dict]) -> tuple[int, str]:
    """The SF_MOVE_STAGES fallback wave and its reason."""
    from api.services.migration.instance_move import _OTHER_WAVE, _RAW_PERSON_PROPS, SF_MOVE_STAGES, stage_of
    from sap.sf_tables import module_for

    w = next((i for i, (_, _, sets) in enumerate(SF_MOVE_STAGES) if _match(entity, sets)), None)
    if w is not None:
        return w, f"stage {SF_MOVE_STAGES[w][0]}"
    s = (cat or {}).get("sets", {}).get(entity) or {}
    if set(s.get("keys") or ()) & set(_RAW_PERSON_PROPS):  # person data never loads before the person
        w = stage_of("PerPerson")
        return w, f"no stage names it: keyed by person, so with {SF_MOVE_STAGES[w][0]}"
    if s.get("tags"):
        mod = module_for(s["tags"])
        w = next((i for i, (_, mods, _) in enumerate(SF_MOVE_STAGES) if mod in mods), None)
        if w is not None:
            return w, f"no stage names it: first stage of its module {mod} ({SF_MOVE_STAGES[w][0]})"
    return stage_of(entity), f"no stage or module names it: {SF_MOVE_STAGES[_OTHER_WAVE][0]}"


def place(entities: Iterable[str], cat: Optional[dict], extra_edges: Iterable[dict] = ()) -> dict[str, dict]:
    """{entity: {wave, reason, rank}}. ``extra_edges`` are {before, after, reason} (a mapping pack's load_order).
    ``rank`` orders sets inside one wave: after what they reference (load_plan.derived_order)."""
    from api.services.migration.load_plan import derived_order
    from sap.sf_tables import references

    nodes = list(dict.fromkeys(entities))
    have = set(nodes)
    edges = references(cat, nodes) if cat else []
    edges += [{"before": e["before"], "after": e["after"], "via": f"mapping pack: {e.get('reason') or 'load_order'}",
               "required": True} for e in extra_edges if e.get("before") in have and e.get("after") in have]
    out: dict[str, dict] = {}
    staged: set[str] = set()
    for n in nodes:
        w, why = _floor(n, cat)
        out[n] = {"wave": w, "reason": why}
        if why.startswith("stage "):
            staged.add(n)
    changed = True
    while changed:  # waves only rise and are bounded by the last stage: this ends; a cycle shares one wave
        changed = False
        for e in edges:
            if not e["required"] and e["after"] in staged:
                continue  # a staged set fills an optional reference on the second pass (instance_move._second_passes)
            b, a = out[e["before"]], out[e["after"]]
            if b["wave"] > a["wave"]:
                a.update(wave=b["wave"], reason=f"after {e['before']} ({e['via']})")
                changed = True
    order = derived_order(nodes, edges)["order"]
    for i, n in enumerate(order):
        out[n]["rank"] = i
    return out
