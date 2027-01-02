"""Technical-user authorisation templates, generated from the SAP interface register (sap/interfaces.yaml).

Every interface the register lists has one entry in sap/authorisations.yaml: the roles it belongs to (``read``,
``write``, ``load``) and the grants the technical user needs for it beyond what this module derives itself. A grant is
one of

* ``object``      an ABAP authorisation object with field values (PFCG role content);
* ``scenario``    an S/4HANA Cloud communication scenario (communication arrangement);
* ``permission``  a SuccessFactors role-based permission, matched to the entity sets Meridian reads or writes;
* ``scope``       an OAuth scope or API access right of a cloud service (Concur, Ariba, Fieldglass, BTP);
* ``setup``       a technical-user requirement that is not a grant (user type, client registration).

Each grant carries the public SAP source that documents it, or ``unverified: true``. An ABAP grant is cited only
when both the object's fields (``objects`` in the YAML) and the grant itself are cited.

Derived here, not typed: ``S_RFC`` for every function module of a role (``RFC_TYPE FUNC``; the function group for
``RFC_TYPE FUGR`` from SAP's own release files where they name it), and ``S_TABU_NAM`` per extraction module from the
tables the extraction registry reads (sap/extraction_registry.py). A SuccessFactors permission lists the entity sets
the extraction registry reads (read role) and the load targets write (write and load roles); an entity set no cited
permission covers gets an unverified row of its own, so none is left out.

``templates()`` gives every row for every system type and role; ``render_markdown`` and ``render_csv`` give the
documents scripts/gen_auth_templates.py writes (docs/sap/authorisations.md, docs/sap/auth/*.csv). The certification
evidence pack (api/services/certification_pack.py) renders the same rows for the installed version.
"""
from __future__ import annotations

import csv
import fnmatch
import functools
import io
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import yaml

from . import interface_register as ir

AUTH_PATH = Path(__file__).resolve().parent / "authorisations.yaml"
SF_TARGETS = Path(__file__).resolve().parent / "dictionaries/mapping_packs/targets/successfactors.yaml"
ROLES = ("read", "write", "load")
ABAP_TYPES = ("ecc", "s4hana_onprem", "ewm")
# the order system types appear in the documents
SYSTEM_TYPES = ("ecc", "s4hana_onprem", "ewm", "s4hana_cloud", "successfactors", "concur", "ariba", "fieldglass",
                "btp")
KINDS = ("object", "scenario", "permission", "scope", "setup")
MODULE_TABLES = "$module_tables"     # placeholder value: the tables of each extraction module
CONFIG_SCOPE = "configuration sync (sap/spro_tables.py)"
MERIDIAN = "meridian:"              # source prefix of a line that states what Meridian's code does


class AuthorisationError(ValueError):
    """sap/authorisations.yaml does not match the register or is incomplete."""


@dataclass(frozen=True)
class Row:
    """One line of a role template."""
    system_type: str
    role: str
    kind: str                      # object | scenario | permission | scope | setup
    name: str                      # the authorisation object, scenario, permission, scope or requirement
    field: str = ""                # ABAP: the field; else empty
    values: str = ""               # ABAP: the values, comma separated; scenario/permission: what it covers
    scope: str = ""                # the extraction module or entity set the line is for; empty: every use
    interfaces: str = ""           # register ids the line serves, comma separated
    required: bool = True          # False: only when the option named in ``note`` is used
    released_ok: bool = True       # every interface it serves is allowed under the clean-core policy "released"
    source: str = ""
    unverified: bool = False
    note: str = ""

    @property
    def status(self) -> str:
        if self.unverified or not self.source:
            return "unverified"
        return "meridian" if self.source.startswith(MERIDIAN) else "cited"


@dataclass(frozen=True)
class Grant:
    kind: str
    name: str
    values: dict[str, Any]
    covers: tuple[str, ...]
    entities: tuple[str, ...]
    roles: tuple[str, ...]
    systems: tuple[str, ...]
    source: str
    unverified: bool
    required: bool
    note: str


@dataclass(frozen=True)
class Entry:
    id: str
    roles: tuple[str, ...]
    required: bool
    note: str
    grants: tuple[Grant, ...]


@dataclass(frozen=True)
class Catalogue:
    objects: dict[str, dict[str, Any]]
    common_tables: tuple[dict[str, Any], ...]
    entries: dict[str, Entry]
    s_rfc: str


def _cited(raw: dict[str, Any], where: str) -> tuple[str, bool]:
    if raw.get("meridian"):  # a statement about Meridian's own code, not about SAP: the file that shows it
        return f"{MERIDIAN}{raw['meridian']}", bool(raw.get("unverified"))
    src, unv = str(raw.get("source") or ""), bool(raw.get("unverified"))
    if not src and not unv:
        raise AuthorisationError(f"{where}: needs a public source or unverified: true")
    if src and not src.startswith("https://"):
        raise AuthorisationError(f"{where}: source must be an https URL")
    return src, unv


def _grant(raw: dict[str, Any], where: str, objects: dict[str, dict[str, Any]], entry_roles: tuple[str, ...]) -> Grant:
    kinds = [k for k in KINDS if k in raw]
    if len(kinds) != 1:
        raise AuthorisationError(f"{where}: a grant names exactly one of {', '.join(KINDS)}")
    kind = kinds[0]
    name = str(raw[kind])
    values = dict(raw.get("values") or {})
    if kind == "object":
        if name not in objects:
            raise AuthorisationError(f"{where}: object {name} is not in the objects catalogue")
        unknown = set(values) - set(objects[name]["fields"])
        if unknown:
            raise AuthorisationError(f"{where}: {name} has no field {', '.join(sorted(unknown))}")
    roles = tuple(raw.get("roles") or entry_roles)
    if bad := set(roles) - set(ROLES):
        raise AuthorisationError(f"{where}: unknown role {', '.join(sorted(bad))}")
    src, unv = _cited(raw, where)
    return Grant(kind=kind, name=name, values=values, covers=tuple(raw.get("covers") or ()),
                 entities=tuple(raw.get("entities") or ()), roles=roles, systems=tuple(raw.get("systems") or ()),
                 source=src, unverified=unv, required=bool(raw.get("required", True)), note=str(raw.get("note") or ""))


def load(path: Path = AUTH_PATH, register: Optional[ir.Register] = None) -> Catalogue:
    """Read sap/authorisations.yaml and check it against the register: one entry per register id, no entry for an
    id the register does not hold, every grant cited or marked unverified."""
    reg = register or ir.register()
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    objects: dict[str, dict[str, Any]] = {}
    for name, raw in (doc.get("objects") or {}).items():
        if not raw.get("fields"):
            raise AuthorisationError(f"object {name}: needs its fields")
        src, unv = _cited(raw, f"object {name}")
        objects[name] = {**raw, "source": src, "unverified": unv}
    if "S_RFC" not in objects or "S_TABU_NAM" not in objects:
        raise AuthorisationError("the objects catalogue needs S_RFC and S_TABU_NAM")
    entries: dict[str, Entry] = {}
    for iid, raw in (doc.get("interfaces") or {}).items():
        raw = raw or {}
        roles = tuple(raw.get("roles") or ())
        if bad := set(roles) - set(ROLES):
            raise AuthorisationError(f"{iid}: unknown role {', '.join(sorted(bad))}")
        grants = tuple(_grant(g, f"{iid} grant {i + 1}", objects, roles) for i, g in enumerate(raw.get("grants") or []))
        if not roles and grants:
            raise AuthorisationError(f"{iid}: grants but no roles")
        if not roles and not raw.get("note"):
            raise AuthorisationError(f"{iid}: an entry with no role must say why (note)")
        entries[iid] = Entry(iid, roles, bool(raw.get("required", True)), str(raw.get("note") or ""), grants)
    missing = sorted(set(reg.by_id) - set(entries))
    if missing:
        raise AuthorisationError("register interfaces without an authorisation entry in sap/authorisations.yaml: "
                                 + ", ".join(missing))
    extra = sorted(set(entries) - set(reg.by_id))
    if extra:
        raise AuthorisationError("authorisation entries for interfaces the register does not hold: " + ", ".join(extra))
    commons = tuple(doc.get("common_tables") or ())
    for c in commons:
        if not c.get("tables") or not c.get("scope") or not c.get("used_by"):
            raise AuthorisationError("a common_tables block needs tables, scope and used_by")
    return Catalogue(objects, commons, entries, objects["S_RFC"]["source"])


@functools.lru_cache(maxsize=1)
def catalogue() -> Catalogue:
    return load()


# ── what Meridian reads and writes, from the code ───────────────────────────────────────────────────────────────

@functools.lru_cache(maxsize=None)
def _planned(system_type: str) -> tuple[tuple[str, tuple[str, ...]], ...]:
    """The extraction plan of every module of the system type (sap/extraction_plan.py plan_modules, which gives the
    tables a run reads so every rule can be evaluated), grouped by module."""
    from .ddic import dictionary_for_system
    from .extraction_plan import MODULES_BY_SYSTEM, PROCESS_EVENT_MODULES_BY_SYSTEM, plan_modules

    modules = list(dict.fromkeys([*MODULES_BY_SYSTEM.get(system_type, []),
                                  *PROCESS_EVENT_MODULES_BY_SYSTEM.get(system_type, ())]))
    by_module: dict[str, set[str]] = {}
    for table, plan in plan_modules(modules, dictionary_for_system(system_type), system_type=system_type).items():
        for m in plan.modules:
            by_module.setdefault(m, set()).add(table)
    return tuple((m, tuple(sorted(t))) for m, t in sorted(by_module.items()))


def module_tables(system_type: str) -> dict[str, list[str]]:
    """Extraction module -> the ABAP tables its extraction plan reads, for an ABAP system type; plus the customising
    tables the configuration sync reads over RFC (CONFIG_SCOPE)."""
    if system_type not in ABAP_TYPES:
        return {}
    out = {m: list(t) for m, t in _planned(system_type)}
    if system_type in ("ecc", "s4hana_onprem"):
        from .spro_tables import SPRO_REGISTRY

        cfg = sorted({e["table"] for es in SPRO_REGISTRY.values() for e in es
                      if e.get("read_method", "rfc_read_table") == "rfc_read_table" and e.get("connector", "ecc") == "ecc"})
        if cfg:
            out[CONFIG_SCOPE] = cfg
    return out


def sf_entities(role: str) -> list[str]:
    """SuccessFactors entity sets Meridian reads (read) or writes (write, load)."""
    if role == "read":
        from .extraction_registry import SF_EXTRACTIONS

        from .spro_tables import SPRO_REGISTRY

        cfg = {e["table"] for es in SPRO_REGISTRY.values() for e in es if e.get("connector") == "successfactors"}
        return sorted({t.source for ts in SF_EXTRACTIONS.values() for t in ts if t.status != "preview"} | cfg)
    doc = yaml.safe_load(SF_TARGETS.read_text(encoding="utf-8"))
    return sorted(doc.get("entities") or {})


# ── rows ────────────────────────────────────────────────────────────────────────────────────────────────────────

def _fmt(v: Any) -> str:
    return ", ".join(str(x) for x in v) if isinstance(v, (list, tuple)) else str(v)


def _released(ids: list[str], reg: ir.Register) -> bool:
    return all(ir.allowed(reg.by_id[i], "released") for i in ids)


def _object_rows(st: str, role: str, g: Grant, iface: ir.Interface, cat: Catalogue, reg: ir.Register,
                 required: bool) -> list[Row]:
    obj = cat.objects[g.name]
    unv = g.unverified or obj["unverified"] or not g.source
    src = g.source or obj["source"]
    rows = []
    scopes: list[tuple[str, dict[str, Any]]] = [("", g.values)]
    if any(v == MODULE_TABLES for v in g.values.values()):
        scopes = [(m, {k: (t if v == MODULE_TABLES else v) for k, v in g.values.items()})
                  for m, t in module_tables(st).items()]
    for scope, values in scopes:
        for f in obj["fields"]:
            if f not in values:
                continue
            rows.append(Row(st, role, "object", g.name, f, _fmt(values[f]), scope, iface.id, required,
                            _released([iface.id], reg), src, unv, g.note))
    return rows


def _s_rfc_rows(st: str, role: str, iface: ir.Interface, cat: Catalogue, reg: ir.Register,
                required: bool) -> list[Row]:
    name = f"value of {iface.name_from_env}" if iface.name_from_env else iface.id
    group = iface.sap.group if iface.sap else ""
    # the field names come from the catalogue (RFC_TYPE, RFC_NAME, ACTVT, in that order)
    f_type, f_name, f_actvt = cat.objects["S_RFC"]["fields"]
    note = (f"or {f_type} FUGR, {f_name} {group}: the function group in SAP's release files ({ir.source_label()})"
            if group else "the function group is not in SAP's release files; read it in SE37 if FUGR is needed")
    ok = _released([iface.id], reg)
    src, unv = cat.s_rfc, cat.objects["S_RFC"]["unverified"]
    return [Row(st, role, "object", "S_RFC", f_type, "FUNC", "", iface.id, required, ok, src, unv, note),
            Row(st, role, "object", "S_RFC", f_name, name, "", iface.id, required, ok, src, unv, note),
            Row(st, role, "object", "S_RFC", f_actvt, "16", "", iface.id, required, ok, src, unv, note)]


def _sf_rows(st: str, role: str, g: Grant, iface: ir.Interface, reg: ir.Register, required: bool,
             covered: set[str]) -> list[Row]:
    ents = [e for e in sf_entities(role) if any(fnmatch.fnmatchcase(e, p) for p in g.entities)]
    covered.update(ents)
    if g.entities and not ents:
        return []
    return [Row(st, role, "permission", g.name, "", ", ".join(ents) or _fmt(g.covers), "", iface.id, required,
                _released([iface.id], reg), g.source, g.unverified or not g.source, g.note)]


def rows_for(system_type: str, role: str, cat: Optional[Catalogue] = None,
             reg: Optional[ir.Register] = None) -> list[Row]:
    """Every line of the template for one system type and role, in register order."""
    reg = reg or ir.register()
    cat = cat or catalogue()
    out: list[Row] = []
    sf_covered: set[str] = set()
    sf_ifaces: list[str] = []
    for iface in reg.entries:
        e = cat.entries[iface.id]
        if system_type not in iface.systems or role not in e.roles or not iface.called:
            continue
        if iface.kind == "rfc":
            out += _s_rfc_rows(system_type, role, iface, cat, reg, e.required)
        for g in e.grants:
            if role not in g.roles or (g.systems and system_type not in g.systems):
                continue
            required = e.required and g.required
            if g.kind == "object":
                out += _object_rows(system_type, role, g, iface, cat, reg, required)
            elif g.kind == "permission" and system_type == "successfactors" and g.entities:
                sf_ifaces.append(iface.id)
                out += _sf_rows(system_type, role, g, iface, reg, required, sf_covered)
            else:
                out.append(Row(system_type, role, g.kind, g.name, "", _fmt(g.covers), "", iface.id, required,
                               _released([iface.id], reg), g.source, g.unverified or not g.source, g.note))
    if system_type == "successfactors" and sf_ifaces:
        for ent in sorted(set(sf_entities(role)) - sf_covered):
            out.append(Row(system_type, role, "permission", "(no documented permission found)", "", ent, ent,
                           ", ".join(sorted(set(sf_ifaces))), True, True, "", True,
                           "check the entity's permission in the SAP SuccessFactors API reference guide"))
    if system_type in ABAP_TYPES and role == "read" and out:
        src = cat.objects["S_TABU_NAM"]
        for c in cat.common_tables:
            if c.get("systems") and system_type not in c["systems"]:
                continue
            for f, v in (("ACTVT", "03"), ("TABLE", _fmt(c["tables"]))):
                out.append(Row(system_type, role, "object", "S_TABU_NAM", f, v, c["scope"], "RFC_READ_TABLE",
                               bool(c.get("required", True)), _released(["RFC_READ_TABLE"], reg), src["source"],
                               src["unverified"], f"read by {c['used_by']}"))
    return out


def templates(cat: Optional[Catalogue] = None, reg: Optional[ir.Register] = None) -> dict[tuple[str, str], list[Row]]:
    """(system type, role) -> rows, for every pair that calls more than metadata and sign-in (a role of probes alone,
    EWM write for instance, is no role)."""
    reg = reg or ir.register()
    out = {}
    for st in SYSTEM_TYPES:
        for role in ROLES:
            rows = rows_for(st, role, cat, reg)
            used = {i for r in rows for i in r.interfaces.split(", ")}
            if any(reg.by_id[i].access not in ("metadata", "auth") for i in used):
                out[(st, role)] = rows
    return out


def counts(tpl: dict[tuple[str, str], list[Row]]) -> dict[str, int]:
    """Distinct grants (name, field, values, scope) over every template: cited and unverified."""
    seen: dict[tuple[str, ...], str] = {}
    for rows in tpl.values():
        for r in rows:
            key = (r.system_type, r.role, r.kind, r.name, r.field, r.values, r.scope)
            seen[key] = "unverified" if "unverified" in (seen.get(key), r.status) else r.status
    vals = list(seen.values())
    return {"rows": len(vals), "cited": vals.count("cited"), "meridian": vals.count("meridian"),
            "unverified": vals.count("unverified")}


# ── documents ───────────────────────────────────────────────────────────────────────────────────────────────────

CSV_COLUMNS = ("system_type", "role", "kind", "name", "field", "values", "scope", "interfaces", "required",
               "released_ok", "status", "source", "note")


def render_csv(rows: list[Row]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(CSV_COLUMNS)
    for r in rows:
        w.writerow([r.system_type, r.role, r.kind, r.name, r.field, r.values, r.scope, r.interfaces,
                    "yes" if r.required else "optional", "yes" if r.released_ok else "no", r.status, r.source,
                    r.note])
    return buf.getvalue()


def csv_name(system_type: str, role: str) -> str:
    return f"{system_type}_{role}.csv"


_TITLES = {"ecc": "SAP ECC", "s4hana_onprem": "SAP S/4HANA (on premise, private cloud)", "ewm": "SAP EWM",
           "s4hana_cloud": "SAP S/4HANA Cloud Public Edition", "successfactors": "SAP SuccessFactors",
           "concur": "SAP Concur", "ariba": "SAP Ariba", "fieldglass": "SAP Fieldglass", "btp": "SAP BTP"}
_ROLE_TEXT = {"read": "extraction and analysis, no change", "write": "live write-back of approved corrections",
              "load": "migration load into a destination"}
# The credential Meridian logs on with for each role (api/services/write_credential.py): the read user never writes,
# and every live write goes through the live-write gate with the system's write credential.
ROLE_CREDENTIAL = {"read": "read credential (the system's connection)",
                   "write": "write credential (Systems, write credential)",
                   "load": "write credential (Systems, write credential)"}
# ABAP activities that change data (ACTVT 01 create, 02 change, 06 delete): never in a read role
CHANGE_ACTIVITIES = frozenset({"01", "02", "06"})


def _cell(s: str) -> str:
    return s.replace("|", "\\|").replace("\n", " ")


def render_markdown(tpl: dict[tuple[str, str], list[Row]], cat: Optional[Catalogue] = None,
                    reg: Optional[ir.Register] = None) -> str:
    cat = cat or catalogue()
    reg = reg or ir.register()
    n = counts(tpl)
    unv = sorted({(r.kind, r.name, r.field, r.values if r.kind != "object" else "") for rows in tpl.values()
                  for r in rows if r.status == "unverified"})
    lines = [
        "# Technical-user authorisations for every SAP system Meridian connects to",
        "",
        "Author: NXT Jidoku",
        "",
        "Generated by `python3 scripts/gen_auth_templates.py` from the SAP interface register (`sap/interfaces.yaml`) "
        "and the authorisation catalogue (`sap/authorisations.yaml`). Do not edit by hand: `--check` fails when this "
        "file or a role file under `docs/sap/auth/` no longer matches the code.",
        "",
        "Each system type has up to three roles, and Meridian holds two credentials per system, so a read user can "
        "never change data. The read role goes to the extraction user of the system's connection. The write and load "
        "roles go to a second, separate technical user, the system's write credential (set on the system page under "
        "Write credential, sealed with the deployment data key); every live write logs on with it through the "
        "live-write gate, and a system without one is refused every live write. The write user may hold both write and "
        "load roles; it must not be the extraction user. No read role line carries a change activity (ACTVT 01, 02 or "
        "06); tests/sap/test_authorisations.py holds the templates to this.",
        "",
        "| Role | What it is for | Meridian logs on with |",
        "|---|---|---|",
        *[f"| `{r}` | {_ROLE_TEXT[r]} | {ROLE_CREDENTIAL[r]} |" for r in ROLES],
        "",
        "Every line has a status. **cited**: a public SAP page documents it (the source column; the note says when "
        "only a search-engine extract of that page could be read). **meridian**: the line states what Meridian's "
        "own code does (the file is named), not an SAP fact. **unverified**: no public SAP source was found, or the "
        "object's field names come from non-SAP sources only; confirm it on your release (SU21, SU24 and SU53 for "
        "ABAP, the SAP documentation of the service for cloud systems) before you rely on it. An ABAP line is cited "
        "only when both the object's fields and the reason the interface needs it are. The column *released* says whether every interface the line serves is "
        "allowed under the clean-core interface policy `released` (see `docs/sap/interface-register.md`); a line "
        "marked *no* is not needed on a system that runs under that policy.",
        "",
        f"Grants: {n['rows']} distinct lines, {n['cited']} cited to a public SAP source, {n['meridian']} stating "
        f"Meridian's own code, {n['unverified']} unverified.",
        "",
        "## Role files",
        "",
        "Each role is also a table in `docs/sap/auth/<system type>_<role>.csv` with the same columns, ready to "
        "build the role from. SAP does not publicly document the file format of a PFCG role upload, so no upload "
        "file is generated: create the role in PFCG and enter the objects and values from the table (or from "
        "SU24 proposals for the listed function modules).",
        "",
        "| System type | Role | File | Lines | Unverified |",
        "|---|---|---|---|---|",
    ]
    for (st, role), rows in tpl.items():
        lines.append(f"| {_TITLES[st]} | `{role}` | `docs/sap/auth/{csv_name(st, role)}` | {len(rows)} | "
                     f"{sum(1 for r in rows if r.status == 'unverified')} |")
    lines += ["", "## Authorisation objects (ABAP)", "", "| Object | Fields | Source |", "|---|---|---|"]
    for name, o in sorted(cat.objects.items()):
        lines.append(f"| `{name}` | {', '.join(o['fields'])} | "
                     f"{o['source'] or '**unverified**'} |")
    for (st, role), rows in tpl.items():
        lines += ["", f"## {_TITLES[st]}: `{role}`", ""]
        lines += ["| Kind | Name | Field | Values | Scope | Interfaces | Required | Released | Status | Source | "
                  "Note |", "|---|---|---|---|---|---|---|---|---|---|---|"]
        for r in rows:
            lines.append("| " + " | ".join(_cell(x) for x in (
                r.kind, f"`{r.name}`" if r.kind == "object" else r.name, r.field, r.values, r.scope, r.interfaces,
                "yes" if r.required else "optional", "yes" if r.released_ok else "no",
                r.status if r.status == "cited" else "**unverified**", r.source, r.note)) + " |")
    no_role = [(iid, e) for iid, e in cat.entries.items() if not e.roles or not reg.by_id[iid].called]
    lines += ["", "## Interfaces that need no grant", "",
              "Register entries that no template lists, and why.", "", "| Interface | Why |", "|---|---|"]
    for iid, e in no_role:
        why = e.note or ("named in the code but never called" if not reg.by_id[iid].called else "")
        lines.append(f"| `{iid}` | {_cell(why)} |")
    lines += ["", "## What is unverified", "",
              "Each line below has no public SAP source that this generator could cite. Confirm it on the system "
              "before use.", ""]
    for kind, name, field, values in unv:
        lines.append(f"- {kind} `{name}`" + (f" field {field}" if field else "")
                     + (f": {values}" if values and kind != "object" else ""))
    return "\n".join(lines) + "\n"


def documents(cat: Optional[Catalogue] = None, reg: Optional[ir.Register] = None) -> dict[str, str]:
    """Relative path -> content of every generated document."""
    tpl = templates(cat, reg)
    out = {"docs/sap/authorisations.md": render_markdown(tpl, cat, reg)}
    for (st, role), rows in tpl.items():
        out[f"docs/sap/auth/{csv_name(st, role)}"] = render_csv(rows)
    return out
