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

# SAP-documented write routes for sets OData V2 does not write ([G], docs/load/gaps.md R7). First match wins.
NOMINATION = ("module API: NominationService upsertNomination (OData V4, /odatav4/talent/succession/"
              "NominationService.svc/v1/, isPoolNomination for a talent pool member), [G] p.3136-3138")
MODULE_API: tuple[tuple[tuple[str, ...], str], ...] = (
    (("NominationTarget", "Successor", "TalentPool"), NOMINATION),
    (("EmployeeTimeSheet*", "TimeRecording"),
     "module API: ExternalTimeData upsert (EmployeeTimeSheet and TimeRecording are query only), [G] 6.7.4.16.2.1 "
     "p.1574-1576, 6.7.4.16.2.6 p.1593"),
)
# A route Meridian sends itself: the set's records go to this entity on /upsert instead, when the destination
# has it upsertable ([G] p.1575: "must be used every time a customer wants to import external time data").
MODULE_SEND: tuple[tuple[tuple[str, ...], str], ...] = (
    (("EmployeeTimeSheet*", "TimeRecording"), "ExternalTimeData"),
)
# Sets whose SAP guide names a narrower write path than the destination's sap:upsertable says (slice L10). The guide
# wins: these are never sent to /upsert, whatever the catalogue. First match wins.
ONB_START = ("module API: initiateOnboardingForUser (an ONB2Process insert, update or delete does not start "
             "onboarding), [G] p.2501-2502, p.2527-2529")
# Role-based permission sets (slice L10f): security data, never in a plan unless the project's policy move_security is on
# (move_policy). A group is created with its full definition ([G] p.357, p.365-367); the definition sets
# (DGPeoplePool, DGFilter, DGExpression, DGField, DGFieldValue, DGFieldOperator, DynamicGroupDefinition) have no upsert
# of their own ([G] p.372-382: "use the DynamicGroup entity").
GROUP_PARTS = ("DGPeoplePool", "DGFilter", "DGExpression", "DGField", "DGFieldValue", "DGFieldOperator",
               "DynamicGroupDefinition")
SECURITY = ("DynamicGroup", "RBPRole", "RBPRule", "RBPBasicPermission", *GROUP_PARTS)
GROUP_ROUTE = ("module API: DynamicGroup upsert with the full group definition, one call per group, created without "
               "groupID, members as user names (std_username), [G] p.357-358, p.365-367")
# [G] 6.7.4.10 Global Benefits: each of these lists Query as its only operation (p.994-1156)
BENEFITS_QUERY_ONLY = (
    "Benefit", "BenefitEnrollment", "BenefitEnrollmentDependencyDetails", "BenefitInsuranceCoverage",
    "BenefitInsuranceCoverageDetails", "BenefitInsuranceCoverageOptions", "BenefitInsuranceEnrolleeOptions",
    "BenefitInsurancePlan", "BenefitInsurancePlanUK", "BenefitInsurancePlanUSA", "BenefitInsuranceProvider",
    "BenefitInsuranceRateChart", "BenefitInsuranceRateChartEnrollee", "BenefitInsuranceRateChartFixedAmount",
    "BenefitSchedulePeriod", "BenefitSchedules", "InsuranceBenefitDetails", "InsuranceEnrollmentFieldsConfiguration")
DOC_ROUTES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("ONB2Process",), ONB_START),
    (("ONB2ProcessTrigger",), "module API: written by initiateOnboardingForUser, never loaded on its own, [G] p.2527"),
    (("ONB2EquipmentActivity",),
     "archive file: SAP creates it through New Hire Activity creation, not through the API, [G] p.2505"),
    # runtime data of a process: each is keyed by, or points at, an ONB2Process (the catalogue's processNav,
    # ONB2Process_processId); the target makes a new processId when initiateOnboardingForUser starts the process
    # and creates its own tasks (p.2528). No SAP write route for them was found: a written gap (docs/load/gaps.md R7).
    (("ONB2ProcessTask", "ONB2ProcessUserTask", "ONB2ProcessResponsible", "ONB2BuddyActivity",
      "ONB2BuddyActivityResponsible", "ONB2EquipmentActivityResponsible", "ONB2ActivityNudgeDetails"),
     "archive file: runtime data of an onboarding process, which the target creates when initiateOnboardingForUser "
     "starts it, [G] p.2528; no SAP write route documented (gap)"),
    (("Compliance*",), "archive file: SAP documents Query only for the onboarding compliance sets, [G] p.2482-2509"),
    # [G] p.2978: Query only on the set; p.2961 sends a background inline on the Candidate insert (not built: gap)
    (("CandidateBackground_*",), "archive file: SAP documents Query only for CandidateBackground_*, [G] p.2978; "
                                 "a background goes in inline on the Candidate insert, p.2961 (not built)"),
    # Role-based permissions (slice L10f). Security data: loads only when the project's policy move_security is on.
    (("DynamicGroup",), GROUP_ROUTE),
    (("RBPRole",), "archive file: SAP recommends the Manage Permission Roles admin tool, not the API, to create "
                   "permission roles (only basic permissions, role assignments not verified), [G] p.348, p.350"),
    (("RBPRule",), "archive file: a role assignment names the target's own roleId and groupId, which the target makes "
                   "(system keys, [G] p.352, p.357); re-create it in Manage Permission Roles once roles and groups exist"),
    (GROUP_PARTS, "module API: part of a DynamicGroup definition, sent inside the group, never on its own, "
                  "[G] p.372-382"),
    # Global Benefits: the guide documents Query only ("This API is read-only. To create or edit data, please use
    # imports function") for these, whatever a tenant's sap:upsertable says
    (BENEFITS_QUERY_ONLY, "SF import: Import and Export Data (MDF object); SAP documents Query only for the Global "
                          "Benefits entities, [G] 6.7.4.10, p.994-1156 (BenefitEnrollment p.1033)"),
    # Succession (slice L10e). A nomination (a Successor row under its position or talent pool) goes in through the
    # V4 action; the V2 sets are Query only (NominationTarget p.3081, Successor p.3088, NomineeHistory p.3068).
    (("Successor",), NOMINATION),
    (("NominationTarget",), "module API: the nomination target is made by upsertNomination with its first nominee "
                            "(Successor step), never loaded on its own; V2 is Query only, [G] p.3081, p.3137"),
    (("NomineeHistory",), "archive file: NominationService cannot manage nomination history, [G] p.3136; "
                          "NomineeHistory is Query only, p.3068"),
    (("TalentRatings", "Calibration*"), "archive file: SAP documents Query only (TalentRatings [G] p.2600, "
                                        "calibration sets p.571-580)"),
    # PM and Comp forms (compensation worksheets are forms too: FormHeader.formTemplateType): FormHeader and
    # FormContent are Query only (p.2534, p.2539) and a form's sections are upserted only into a form the target
    # already holds (keyed by its formDataId and formContentId); createPerformanceReviewForm launches a new, empty
    # form (p.2635-2636), it does not load a past one. A migrated form has no target form: archive file.
    (("Form*",),
     "archive file: PM and Comp forms are Query only (FormHeader [G] p.2534, FormContent p.2539) and a section is "
     "upserted only into a form the target holds; no SAP API loads a past form"),
)
# The function import a module-API route calls, per set: built behind the load's guards (instance_move.load).
# GROUP_UPSERT: not a function import, one /upsert call per group with its full definition (sf_module_api.group_call)
GROUP_UPSERT = "upsert"
FUNCTION_OF = {"ONB2Process": "initiateOnboardingForUser", "DynamicGroup": GROUP_UPSERT, "Successor": "upsertNomination"}
# Learning (slice L10g): LMS data is not in the SF OData catalogue; SAP's Learning OData V4 services take it. No writer is
# built: docs/sf-learning-connector-design.md lists the documented calls.
LEARNING_MODULE = "learning_management"
LEARNING_ROUTE = ("module API (not built): SAP SuccessFactors Learning OData V4 services, assignments through "
                  "userService itemAssignments, completions through recordLearningEvents, [G] p.1823, p.2271, p.2392; "
                  "KBA 2931079; design in docs/sf-learning-connector-design.md")
# OData V4 actions (not V2 function imports): the service path under the API host, from SAP's guide and checked
# against the service's own $metadata (GET). The V2 catalogue cannot list them; a destination that has the set the
# action writes is taken to have the service, and a 404 on the call fails the record with SAP's message.
V4_ACTIONS = {"upsertNomination": "/odatav4/talent/succession/NominationService.svc/v1"}  # [G] p.3137
# An MDF object (the catalogue gives it the MDF system properties) goes in through Import and Export Data
# (KBA 2163074, https://userapps.support.sap.com/sap/support/knowledge/en/2163074: MDF and FO imports).
MDF_MARKER = "mdfSystem"
MDF_IMPORT = "SF import: Import and Export Data (MDF object), KBA 2163074"
IMPORT_ROUTE = "SF import"  # every route an Admin Center import file carries (L13) starts so
ARCHIVE = "archive file"
# What an import file never carries: the MDF system fields and their OData names, which the system writes
# ([G] 6.4.1.1 "List of MDF System Fields", p.186-187: createdBy, createdDateTime, lastModifiedBy,
# lastModifiedDateTime and the mdfSystem* fields), and ``<field>_localized``, the API user's own view of a localised
# field, not a locale (sap.successfactors.picklist_option).
MDF_SYSTEM_PROPS = ("createdBy", "createdDateTime", "lastModifiedBy", "lastModifiedDateTime")
LOCALIZED = "_localized"
# Goals (slice LY). Goal_<plan> takes Insert ([G] p.2735, "Use Case 2: Create a goal", p.2739-2740: POST
# /odata/v2/Goal_<plan> with userId, type, flag, name and the plan's fields; SF answers the new id) and
# GoalMilestone_<plan> takes Insert with its goal's id in objId (p.2742-2744). A destination that marks the goal
# owner creatable but not upsertable cannot set it by /upsert, so its goals go in by Insert, and their milestones
# follow them (objId rewritten to the id the goal insert answered).
GOAL_SETS = ("Goal_*", "DevGoal_*")
GOAL_OWNER = ("userId", "type")  # sent by SAP's own insert samples (p.2740, p.3046)
GOAL_INSERT = "insert"
MILESTONES = "milestones"  # the goal's navigation to its milestones, [G] p.2737
GOAL_ROUTE = ("module API: Goal insert, POST /odata/v2/<goal set> with the owner (userId, type), one call per goal; "
              "SF answers the new id, [G] p.2739-2740")
MILESTONE_ROUTE = ("module API: milestone insert, POST /odata/v2/<milestone set> with objId the id its goal's insert "
                   "answered, [G] p.2743-2744")


def _match(name: str, patterns: Iterable[str]) -> bool:
    return any(name == p or (p.endswith("*") and name.startswith(p[:-1])) for p in patterns)


def route_of(entity: str, cat: Optional[dict]) -> Optional[str]:
    """None when the destination takes the set on /upsert (or the catalogue is not known); else its route. A set the
    SAP guide routes elsewhere (DOC_ROUTES) gets that route whatever the catalogue says."""
    for patterns, route in DOC_ROUTES:
        if _match(entity, patterns):
            return route
    if goal_insert(entity, cat):
        return MILESTONE_ROUTE if goal_of(entity, cat) != entity else GOAL_ROUTE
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


def _props(cat: Optional[dict], entity: str) -> dict:
    s = (cat or {}).get("sets", {}).get(entity)
    return ((cat or {}).get("types", {}).get(s["type"]) or {}).get("properties", {}) if s else {}


def goal_of(entity: str, cat: Optional[dict]) -> Optional[str]:
    """The goal set of ``entity``: itself for a goal set, else the goal set whose ``milestones`` navigation leads to
    its type (Goal_1 -> GoalMilestone_1, in the destination's own $metadata; [G] p.2737)."""
    if _match(entity, GOAL_SETS):
        return entity
    c = cat or {}
    s = c.get("sets", {}).get(entity)
    if s is None:
        return None
    return next((g for g in sorted(c["sets"]) if _match(g, GOAL_SETS) and s["type"] ==
                 ((c["types"].get(c["sets"][g]["type"]) or {}).get("navigations") or {}).get(MILESTONES)), None)


def goal_insert(entity: str, cat: Optional[dict]) -> bool:
    """Whether ``entity`` goes in by Insert: its goal set marks the goal owner creatable but not upsertable, so
    /upsert cannot set it (a goal set), or it is a set of that goal set's milestones (their objId is the new goal id).
    Decided from the destination's own $metadata; False without it."""
    g = goal_of(entity, cat)
    props = _props(cat, g) if g else {}
    owner = [props[p] for p in GOAL_OWNER if p in props]
    return bool(owner) and ((cat or {})["sets"][g].get("creatable", True)
                            and any(not p.get("upsertable", True) and p.get("creatable", True) for p in owner))


def import_only(entity: str, cat: Optional[dict]) -> bool:
    """A set the destination does not take on /upsert that loads from an Admin Center import file (L13)."""
    s = (cat or {}).get("sets", {}).get(entity)
    return bool(s) and not s.get("upsertable") and (route_of(entity, cat) or "").startswith(IMPORT_ROUTE)


def import_columns(cat: dict, entity: str) -> list[str]:
    """The columns of an import-only set, in $metadata order: every property but the MDF system fields, a
    ``_localized`` view and a binary one. Its $metadata marks none upsertable (the set is not), so the flags cannot say."""
    keys = (cat["types"].get(cat["sets"][entity]["type"]) or {}).get("keys", [])
    return [p for p, v in _props(cat, entity).items()  # a key stays (mdfSystemEffectiveStartDate of a dated object)
            if p in keys or (p not in MDF_SYSTEM_PROPS and not p.startswith(MDF_MARKER) and not p.endswith(LOCALIZED)
                             and v["type"] != "Edm.Binary" and "password" not in p.lower())]


def sent_props(cat: Optional[dict], entity: str) -> Optional[set[str]]:
    """The properties a set's route writes when its $metadata upsertable flags do not say it: an import-only set's
    ``import_columns``; a goal insert's upsertable properties plus the owner it can only create (userId, type). None:
    the set's /upsert flags apply."""
    if import_only(entity, cat):
        return set(import_columns(cat or {}, entity))
    if goal_insert(entity, cat):
        return {p for p, v in _props(cat, entity).items()
                if v.get("upsertable", True) or (p in GOAL_OWNER and v.get("creatable", True))}
    return None


def goal_edges(cat: Optional[dict], entities: Iterable[str]) -> list[dict]:
    """Order edges that put each inserted goal set before its milestones: a milestone's objId is the id its goal's
    insert answers. The $metadata navigation is a one-to-many child, which sf_tables.references does not order."""
    have = set(entities)
    return [{"before": g, "after": e, "reason": "a milestone's objId is its goal's new id ([G] p.2743-2744)"}
            for e in sorted(have) if goal_insert(e, cat) and (g := goal_of(e, cat)) != e and g in have]


def function_of(entity: str, cat: Optional[dict]) -> Optional[str]:
    """The function import a set loads through (FUNCTION_OF), when the destination has it (or its catalogue is not
    known); else None, and the set goes to the archive file. A goal set the destination cannot upsert the owner of,
    and its milestones, load by Insert (GOAL_INSERT)."""
    if goal_insert(entity, cat):
        return GOAL_INSERT
    fn = FUNCTION_OF.get(entity)
    if fn == GROUP_UPSERT:  # an upsert, not a function import: the destination must take the set on /upsert
        s = (cat or {}).get("sets", {}).get(entity)
        return fn if cat is None or (s and s.get("upsertable")) else None
    if fn in V4_ACTIONS:
        return fn if cat is None or entity in (cat.get("sets") or {}) else None
    if fn and cat is not None and fn not in (cat.get("functions") or {}):
        return None
    return fn


def is_security(entity: str) -> bool:
    return _match(entity, SECURITY)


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
