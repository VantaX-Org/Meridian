"""Migration load plan: the order in which migration objects must be loaded into the target, derived from the DDIC.

An object depends on another when a field its rules read has a check table that the other object owns: a customer's
company-code data (KNB1.AKONT) points at a G/L account (SKB1), so G/L accounts load first. Nothing here is guessed:
every edge names the field, its check table and the DDIC text, and an edge is ``required`` only when SAP refuses the
record without the field (sap/dictionaries/migration/s4hana_mandatory.yaml). Other edges are ``reference``: the load
succeeds, but the reference is empty or rejected until the other object is in.

Key fields are ignored (MCHA.CHARG points at its own batch table, not at a dependency), and so are fields read from
another object's own tables (material rules read LFA1 for the vendor name; that is the vendor's data, not the
material's). Cycles are broken on reference edges, which are loaded as a delta after both objects; a cycle made only
of required edges is reported as one step loaded together. Check tables no object in the plan owns are listed as
prerequisites: configuration that must already be in the target, or master data from outside the plan.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Iterable, Optional

import yaml  # type: ignore[import-untyped]

from sap.ddic import Dictionary

# Employee Central loads in this order inside the object: foundation objects, then Position, then Person, then
# Employment, then Job. SuccessFactors canonical tables (sap/dictionaries/canonical/successfactors.yaml).
# Pay component and pay component group check each other (BASE_PAY_COMPONENT_GROUP / PAY_COMPONENT): components
# load first, then groups, and a component's base group is filled on a second pass.
EC_LOAD_ORDER: tuple[str, ...] = (
    "FOCOMPANY", "FO_LEGAL_ENTITY_LOCAL", "FOBUSINESSUNIT", "FODIVISION", "FODEPARTMENT", "FOCOSTCENTER",
    "FOLOCATIONGROUP", "FOGEOZONE", "FOLOCATION", "FOCORPORATEADDRESSDEFLT", "FOJOBFUNCTION", "FOPAYGRADE",
    "FOJOBCODE", "FO_JOB_CLASS_LOCAL", "FOPAYRANGE", "FOPAYGROUP", "FOFREQUENCY", "FOPAYCOMPONENT",
    "FOPAYCOMPONENTGROUP", "FOPAYSCALETYPE", "FOPAYSCALEAREA", "FOEVENTREASON",
    # Job Profile Builder: family, role, the role's job codes and the templates; a position-based profile
    # needs its PositionEntity, which needs the Position
    "FAMILYENTITY", "ROLEENTITY", "JOBCODEMAPPINGENTITY", "JOBDESCTEMPLATE",
    "POSITION", "POSITIONENTITY", "JOBPROFILE",
    "USERACCOUNT", "PERINFO", "PER_GLOBAL_INFO", "PEREMAIL", "PERPHONE", "PERADDRESS", "PEREMERGENCY",
    "PERSOCIALACCOUNT",
    "EMPEMPLOYMENT", "EMPGLOBALASSIGNMENT", "EMPWORKPERMIT",
    "EMPJOBHIST", "EMPJOBRELATIONSHIPS", "PAYMENTINFO_HEADER", "PAYMENTINFO",
)

# The tables each migration object owns. The first table is the object's anchor; an object is planned only when its
# anchor is in the dictionary. A table belongs to one object only.
OWNED_TABLES: dict[str, tuple[str, ...]] = {
    "fi_gl": ("SKA1", "SKB1"),
    "controlling": ("CSKS", "CEPC", "CSKA"),
    "business_partner": ("BUT000",),
    "sd_customer_master": ("KNA1", "KNB1", "KNVV"),
    "accounts_payable": ("LFA1", "LFB1"),
    "material_master": ("MARA", "MAKT", "MARM", "MEAN", "MARC", "MARD", "MBEW", "MVKE", "MLAN", "MLGN", "MLGT", "MDMA"),
    "batch_management": ("MCH1", "MCHA"),
    "asset_accounting": ("ANLA",),
    "production_planning": ("STKO", "PLKO", "CRHD"),
    "plant_maintenance": ("EQUI", "IFLOT"),
    "project_system": ("PROJ", "PRPS"),
    "internal_orders": ("AUFK",),
    "mm_purchasing": ("EKKO", "EINA"),
    "quality_management": ("QINF", "QALS"),
    "sd_sales_orders": ("VBAK",),
    "deliveries_billing": ("LIKP", "VBRK"),
    "accounts_receivable": ("BSID",),
    # SuccessFactors: Employment is the anchor, the order inside the object is EC_LOAD_ORDER.
    "employee_central": ("EMPEMPLOYMENT",) + tuple(t for t in EC_LOAD_ORDER if t != "EMPEMPLOYMENT"),
    "compensation": ("COMPINFO", "PAYCOMPNONREC", "RECURRINGDEDUCTION", "ONETIMEDEDUCTION"),
    "benefits": ("BENEFITENROLLMENT", "DEPENDENT"),
    "performance_goals": ("GOALPLAN", "PMREVIEWRESULT"),
    "succession_planning": ("SUCCESSIONCANDIDATE",),
    "time_attendance": ("TIMESHEET", "TIMEACCOUNT", "TIMEACCOUNTDETAIL", "EMPLOYEETIME"),
    "learning_management": ("LEARNINGASSIGNMENT", "LEARNINGCOMPLETION"),
    "recruiting_onboarding": ("JOBREQUISITION", "CANDIDATE", "JOBAPPLICATION", "JOBOFFER", "ONBOARDINGCANDIDATEINFO"),
    "payroll_integration": ("PAYRESULT", "BANK", "PAYMENTMETHOD", "PAYMENTMETHOD_COUNTRY"),
}

# SuccessFactors has no DDIC check tables between objects (a compensation record points at its user by USERID, which
# is a key, not a check-table field), so the edges between SF objects are stated here. Each names a real field.
# (before, after): [(field, table it needs loaded, required, reason)]
SF_EDGES: dict[tuple[str, str], list[tuple[str, str, bool, str]]] = {
    ("employee_central", "compensation"): [
        ("COMPINFO.USERID", "EMPEMPLOYMENT", True, "EmpCompensation is rejected for a user with no employment and job record")],
    ("employee_central", "benefits"): [
        ("BENEFITENROLLMENT.USERID", "EMPEMPLOYMENT", True, "A benefit enrolment is rejected for a user with no employment")],
    ("compensation", "benefits"): [
        ("BENEFITENROLLMENT.USERID", "COMPINFO", False, "Benefit eligibility and contributions are derived from pay")],
    ("employee_central", "performance_goals"): [
        ("GOALPLAN.USERID", "EMPEMPLOYMENT", True, "A goal is rejected for a user who does not exist")],
    ("compensation", "performance_goals"): [
        ("GOALPLAN.USERID", "COMPINFO", False, "Talent data loads after the full employee record, compensation included")],
    ("employee_central", "succession_planning"): [
        ("SUCCESSIONCANDIDATE.POSITION_ID", "POSITION", True, "A nomination is rejected for a position that does not exist")],
    ("compensation", "succession_planning"): [
        ("SUCCESSIONCANDIDATE.NOMINEE_ID", "COMPINFO", False, "Talent data loads after the full employee record, compensation included")],
    ("employee_central", "time_attendance"): [
        ("TIMESHEET.USERID", "EMPEMPLOYMENT", True, "Time off and time sheets are rejected for a user with no employment")],
    ("employee_central", "learning_management"): [
        ("LEARNINGASSIGNMENT.USERID", "EMPEMPLOYMENT", True, "A learning assignment needs the user loaded from Employee Central")],
    ("employee_central", "recruiting_onboarding"): [
        ("JOBREQUISITION.POSITION_NUMBER", "POSITION", True, "A requisition opened against a position needs the position loaded")],
    ("employee_central", "payroll_integration"): [
        ("PAYRESULT.USERID", "EMPEMPLOYMENT", True, "Payroll results belong to an employee with employment and job data")],
    ("compensation", "payroll_integration"): [
        ("PAYRESULT.USERID", "COMPINFO", False, "Payroll results follow the compensation they were paid from")],
}

_CUSTOMIZING = {"C", "G", "E", "S"}
_MANDATORY = Path(__file__).resolve().parents[3] / "sap" / "dictionaries" / "migration" / "s4hana_mandatory.yaml"


@lru_cache(maxsize=1)
def mandatory_fields() -> dict[str, str]:
    """TABLE.FIELD to the reason SAP refuses a record without it."""
    raw = yaml.safe_load(_MANDATORY.read_text()) or {}
    return {k: str((v or {}).get("reason") or "") for k, v in raw.items()}


@dataclass
class Evidence:
    field: str
    text: str
    check_table: str
    required: bool
    reason: Optional[str] = None


@dataclass
class Edge:
    before: str          # the object that loads first
    after: str           # the object that needs it
    kind: str            # required | reference
    evidence: list[Evidence]
    deferred: bool = False  # a reference edge inside a cycle: load as a delta after both objects


@dataclass
class Prerequisite:
    table: str
    text: str
    kind: str            # configuration | master_data | unclassified
    fields: list[str]


@dataclass
class PlanObject:
    module: str
    anchor: str
    anchor_text: str
    step: int = 0
    group: list[str] = field(default_factory=list)  # other objects in the same required cycle
    tables: list[str] = field(default_factory=list)  # the object's tables in the order they load
    prerequisites: list[Prerequisite] = field(default_factory=list)


@dataclass
class LoadPlan:
    objects: list[PlanObject]
    edges: list[Edge]
    unknown: list[str]   # requested modules Meridian has no load object for, or whose anchor the dictionary lacks


def _scc(nodes: list[str], succ: dict[str, set[str]]) -> list[list[str]]:
    """Tarjan's strongly connected components, iterative, in a stable order."""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on: set[str] = set()
    out: list[list[str]] = []
    counter = 0
    for root in nodes:
        if root in index:
            continue
        work = [(root, iter(sorted(succ.get(root, ()))))]
        index[root] = low[root] = counter
        counter += 1
        stack.append(root)
        on.add(root)
        while work:
            v, it = work[-1]
            nxt = next(it, None)
            if nxt is None:
                work.pop()
                if work:
                    low[work[-1][0]] = min(low[work[-1][0]], low[v])
                if low[v] == index[v]:
                    comp = []
                    while True:
                        w = stack.pop()
                        on.discard(w)
                        comp.append(w)
                        if w == v:
                            break
                    out.append(sorted(comp))
                continue
            if nxt not in index:
                index[nxt] = low[nxt] = counter
                counter += 1
                stack.append(nxt)
                on.add(nxt)
                work.append((nxt, iter(sorted(succ.get(nxt, ())))))
            elif nxt in on:
                low[v] = min(low[v], index[nxt])
    return out


def derived_order(nodes: Iterable[str], edges: list[dict], fixed: Iterable[str] = ()) -> dict:
    """The load order of ``nodes`` from ``edges`` ({before, after, via, required}), as a topological sort.

    ``fixed`` is a hand-written order, kept as an override where it exists: a derived edge between two of its
    members that runs against it is dropped and listed in ``overridden``, and its members keep their written
    sequence. A cycle is never broken silently: its optional (not required) edges are deferred, loaded as a second
    pass, and listed; members still in a cycle after that load together, in one wave. Every cycle is in
    ``cycles`` ({sets, deferred, together}). ``wave`` is the longest chain of predecessors, from 1."""
    nodes = list(dict.fromkeys(nodes))
    have = set(nodes)
    rank = {n: i for i, n in enumerate(n for n in dict.fromkeys(fixed) if n in have)}
    kept: list[dict] = []
    overridden: list[dict] = []
    for e in edges:
        b, a = e["before"], e["after"]
        if b != a and b in have and a in have:
            (overridden if b in rank and a in rank and rank[b] > rank[a] else kept).append(e)
    chain = sorted(rank, key=rank.__getitem__)
    kept += [{"before": b, "after": a, "via": "hand-written order", "required": True} for b, a in zip(chain, chain[1:])]

    def succ(es: list[dict]) -> dict[str, set[str]]:
        out: dict[str, set[str]] = {}
        for e in es:
            out.setdefault(e["before"], set()).add(e["after"])
        return out

    cycles: list[dict] = []
    deferred: list[dict] = []
    for comp in _scc(nodes, succ(kept)):
        if len(comp) > 1:
            inside = set(comp)
            late = [e for e in kept if not e["required"] and e["before"] in inside and e["after"] in inside]
            deferred += late
            cycles.append({"sets": comp, "deferred": late})
    kept = [e for e in kept if not any(e is d for d in deferred)]
    comps = _scc(nodes, succ(kept))
    comp_of = {n: i for i, c in enumerate(comps) for n in c}
    for c in cycles:
        c["together"] = sorted({m for x in c["sets"] for m in comps[comp_of[x]] if len(comps[comp_of[x]]) > 1})
    preds: dict[int, set[int]] = {}
    for e in kept:
        if comp_of[e["before"]] != comp_of[e["after"]]:
            preds.setdefault(comp_of[e["after"]], set()).add(comp_of[e["before"]])
    step: dict[int, int] = {}
    for i in reversed(range(len(comps))):  # Tarjan gives components in reverse topological order
        step[i] = 1 + max((step[p] for p in preds.get(i, ())), default=0)
    wave = {n: step[comp_of[n]] for n in nodes}
    return {"order": sorted(nodes, key=lambda n: (wave[n], rank.get(n, len(rank)), n)), "wave": wave,
            "edges": kept, "deferred": deferred, "cycles": cycles, "overridden": overridden}


def _table_edges(dictionary: Dictionary, names: list[str]) -> list[dict]:
    """Load-order edges between the dictionary tables ``names``: a field whose check table is another of them (an
    SF check table is the entity name, FOCompany for FOCOMPANY; a generated table's is its parent's table)."""
    by_upper = {n.upper(): n for n in names}
    out = []
    for n in names:
        t = dictionary.table(n)
        for f in t.fields.values() if t else ():
            ct = by_upper.get((f.check_table or "").upper())
            if ct and ct != n:
                out.append({"before": ct, "after": n, "via": f.qualified, "required": f.key})
    return out


def load_orders(dictionary: Optional[Dictionary] = None) -> dict[str, tuple[str, ...]]:
    """{module: its tables in load order}: OWNED_TABLES (Employee Central in EC_LOAD_ORDER) plus every SF table
    generated from the system's $metadata (sap/sf_tables.py) in the module its tags name, placed after the tables
    it references (derived_order). The hand-written order is the override; without a dictionary, or with no
    generated table, it is returned as written."""
    hand = {m: EC_LOAD_ORDER if m == "employee_central" else ts for m, ts in OWNED_TABLES.items()}
    if dictionary is None:
        return dict(hand)
    gen: dict[str, list[str]] = {}
    for t in dictionary.tables.values():
        if t.provenance == "generated:successfactors" and (t.module or "employee_central") in hand:
            gen.setdefault(t.module or "employee_central", []).append(t.name)
    out = dict(hand)
    for m, names in gen.items():
        nodes = [*hand[m], *sorted(n for n in names if n not in hand[m])]
        out[m] = tuple(derived_order(nodes, _table_edges(dictionary, nodes), hand[m])["order"])
    return out


def build_plan(modules: Iterable[str], dictionary: Dictionary, columns_of) -> LoadPlan:
    """The load plan of ``modules``. ``columns_of(module)`` returns the TABLE.FIELD set the module's rules read."""
    wanted = list(dict.fromkeys(modules))
    unknown = [m for m in wanted if m not in OWNED_TABLES or dictionary.table(OWNED_TABLES[m][0]) is None]
    planned = [m for m in wanted if m not in unknown]
    orders = load_orders(dictionary)  # generated SF tables join their module's object
    owned = {m: set(ts) for m, ts in orders.items()}
    owner = {t: m for m in planned for t in orders[m] if dictionary.table(t) is not None}
    all_owned = {t for ts in orders.values() for t in ts}
    mandatory = mandatory_fields()

    objects: dict[str, PlanObject] = {}
    found: dict[tuple[str, str], list[Evidence]] = {}
    for m in planned:
        anchor = dictionary.table(OWNED_TABLES[m][0])
        obj = PlanObject(module=m, anchor=anchor.name if anchor else "", anchor_text=(anchor.description if anchor else "") or "",
                         tables=[t for t in orders[m] if dictionary.table(t) is not None])
        prereq: dict[str, list[str]] = {}
        for q in sorted(columns_of(m)):
            f = dictionary.resolve(q)
            if f is None or f.key or not f.check_table or f.table not in owned[m]:
                continue  # unknown, a key, or read from a table this object does not own
            ct = f.check_table.upper()  # SF canonical check tables are entity names (FOCompany for FOCOMPANY)
            ct = next((t for t in all_owned if t.upper() == ct), ct)  # a generated table keeps the set's spelling
            if ct in owned[m]:
                continue  # a reference inside the object itself
            dep = owner.get(ct)
            if dep:
                req = q in mandatory
                found.setdefault((dep, m), []).append(Evidence(q, f.description or "", ct, req, mandatory.get(q) if req else None))
            elif ct not in all_owned:
                prereq.setdefault(ct, []).append(q)
        for ct, qs in sorted(prereq.items()):
            t = dictionary.table(ct)
            dc = t.delivery_class if t else None
            kind = "configuration" if dc in _CUSTOMIZING else "master_data" if dc == "A" else "unclassified"
            obj.prerequisites.append(Prerequisite(ct, (t.description if t else "") or "", kind, qs))
        objects[m] = obj

    for (b, a), evs in SF_EDGES.items():
        if b in objects and a in objects:
            for q, ct, req, why in evs:
                f = dictionary.resolve(q)
                found.setdefault((b, a), []).append(Evidence(q, (f.description if f else "") or "", ct, req, why))

    edges = [Edge(b, a, "required" if any(e.required for e in ev) else "reference", ev)
             for (b, a), ev in sorted(found.items())]

    # Break cycles on reference edges first; whatever cycle is left is loaded together.
    def succ_of(es: list[Edge]) -> dict[str, set[str]]:
        s: dict[str, set[str]] = {}
        for e in es:
            if not e.deferred:
                s.setdefault(e.before, set()).add(e.after)
        return s

    for comp in _scc(planned, succ_of(edges)):
        if len(comp) > 1:
            members = set(comp)
            for e in edges:
                if e.kind == "reference" and e.before in members and e.after in members:
                    e.deferred = True
    comps = _scc(planned, succ_of(edges))
    comp_of = {m: i for i, c in enumerate(comps) for m in c}

    # Step = longest chain of predecessors over the condensed graph (components come out of Tarjan in reverse
    # topological order, so walk them backwards).
    preds: dict[int, set[int]] = {}
    for e in edges:
        if not e.deferred and comp_of[e.before] != comp_of[e.after]:
            preds.setdefault(comp_of[e.after], set()).add(comp_of[e.before])
    step: dict[int, int] = {}
    for i in reversed(range(len(comps))):
        step[i] = 1 + max((step[p] for p in preds.get(i, ())), default=0)
    for m, obj in objects.items():
        obj.step = step[comp_of[m]]
        obj.group = [x for x in comps[comp_of[m]] if x != m]

    ordered = sorted(objects.values(), key=lambda o: (o.step, planned.index(o.module)))
    return LoadPlan(objects=ordered, edges=edges, unknown=unknown)
