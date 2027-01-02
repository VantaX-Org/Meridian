"""The SAP interface register, SAP's release state of each interface, the clean-core guard and the call ledger.

* **Register.** sap/interfaces.yaml lists every SAP interface Meridian calls: function modules (RFC) and the REST and
  OData paths of the cloud connectors, each with its SAP state, source, successor or documented alternative.
* **State from SAP's own files.** For an ABAP object the state is computed from the extract of SAP's release files
  in sap/dictionaries/sap_release_state/release_state.json (scripts/refresh_release_state.py, from
  github.com/SAP/abap-atc-cr-cv-s4hc, Apache-2.0). The rule, in order: released in the private-cloud/on-premise
  release file (objectReleaseInfo_PCELatest.json) gives ``released``; else SAP's classic API classification
  (objectClassifications_SAP.json) gives ``classicAPI`` or ``noAPI``; else the release file's own state
  (``notToBeReleased``, ``notToBeReleasedStable``, ``deprecated``); else ``not-listed``. The successor is the release
  file's, else the classification's. A typed state in the register that disagrees with the computed one is refused.
* **Guard.** One guard per connector (``InterfaceGuard``). Every RFC call goes through ``RFCConnector._rfc`` and every
  HTTP request through the hooks ``CloudSAPConnector`` puts on its client; both ask the guard first. Under the clean-
  core policy ``released`` a call to anything whose state is not released, classicAPI or documented-rest is refused
  before it is sent, with a sentence that names the interface, SAP's state and the successor.
* **Ledger.** The same guard counts each call per interface: calls, refusals, errors, first and last time, the
  technical user. ``recording()`` opens a scope (an extraction run); connectors made inside it count into it, and the
  run writes the rows to sap_interface_calls (api/services/interface_ledger.py).

Policies (per system, sap_systems.interface_policy; else the deployment's MERIDIAN_INTERFACE_POLICY; else ``any``):

* ``released``  released, classicAPI, documented-rest and documented-sql only
* ``classic``   everything SAP ships, except what SAP prohibits for third parties (SAP Note 3255746 for ODP over RFC),
                and no customer objects
* ``any``       everything, including names the register does not hold (counted as unregistered)

New S/4HANA Cloud systems start on ``released`` (``default_policy``); every other system, and every system that
existed before the setting, stays on the deployment default, so nothing changes for an existing install.
"""
from __future__ import annotations

import contextlib
import contextvars
import functools
import json
import os
import re
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Optional

import yaml

from .base import SAPConnectorError

_HERE = Path(__file__).resolve().parent
REGISTER_PATH = _HERE / "interfaces.yaml"
RELEASE_STATE_PATH = _HERE / "dictionaries/sap_release_state/release_state.json"

POLICIES = ("released", "classic", "any")
STATES = ("released", "classicAPI", "noAPI", "notToBeReleased", "notToBeReleasedStable", "deprecated", "not-listed",
          "customer", "documented-rest", "documented-sql", "unverified")
# What each policy lets through. "classic" is everything SAP ships; prohibited entries are refused separately.
POLICY_STATES: dict[str, frozenset[str]] = {
    "released": frozenset({"released", "classicAPI", "documented-rest", "documented-sql"}),
    "classic": frozenset(set(STATES) - {"customer"}),
    "any": frozenset(STATES) | {"unregistered"},
}
POLICY_ENV = "MERIDIAN_INTERFACE_POLICY"


class RegisterError(ValueError):
    """The register or the release-state extract is inconsistent."""


class InterfacePolicyError(SAPConnectorError):
    """A call the system's interface policy does not allow; raised before anything is sent."""


@dataclass(frozen=True)
class SapState:
    """An ABAP object's state as SAP's files give it."""
    state: str                       # the effective state (module docstring)
    successors: tuple[str, ...] = ()
    pce: str = ""                    # objectReleaseInfo_PCELatest.json
    pub: str = ""                    # objectReleaseInfoLatest.json
    classification: str = ""         # objectClassifications_SAP.json
    group: str = ""                  # the function group (S_RFC RFC_NAME with RFC_TYPE FUGR)


@dataclass(frozen=True)
class Interface:
    id: str
    kind: str                        # rfc | http | sql
    systems: tuple[str, ...]
    access: str
    state: str
    purpose: str = ""
    source: str = ""
    unverified: bool = False
    alternative: str = ""
    prohibited: str = ""
    note: str = ""
    called: bool = True
    guarded: bool = True
    called_by: tuple[str, ...] = ()
    backed_by: tuple[str, ...] = ()
    methods: tuple[str, ...] = ()
    paths: tuple[str, ...] = ()
    name_from_env: str = ""
    paths_from_env: str = ""         # HTTP: service paths the customer configures (comma-separated, ``X=path#set``)
    released_sets_only: bool = False  # HTTP: below such a path, only $metadata and sets named after a released view
    sap: Optional[SapState] = None   # RFC: what SAP's files say
    _patterns: tuple[re.Pattern[str], ...] = field(default=(), compare=False, repr=False)

    @property
    def successors(self) -> tuple[str, ...]:
        return self.sap.successors if self.sap else ()

    def authorisation(self) -> str:
        """The S_RFC authorisation an RFC entry needs, from SAP's function group where SAP's files name it."""
        if self.kind != "rfc":
            return ""
        if self.sap and self.sap.group:
            return f"S_RFC: RFC_TYPE FUGR, RFC_NAME {self.sap.group} (or RFC_TYPE FUNC, RFC_NAME {self.id}), ACTVT 16"
        return f"S_RFC: RFC_TYPE FUNC, RFC_NAME {self.id}, ACTVT 16 (the function group is not in SAP's files)"

    def matches(self, method: str, path: str) -> bool:
        if self.methods and method.upper() not in self.methods:
            return False
        if self.paths_from_env:
            return any(self._below(root, path) for root in configured_paths(self.paths_from_env))
        return any(p.search(path) for p in self._patterns)

    def _below(self, root: str, path: str) -> bool:
        """``path`` is the configured service ``root`` or below it; with ``released_sets_only`` only the service
        document, its $metadata and an entity set named after a CDS view SAP's file marks released."""
        if not (path == root or path.startswith(root + "/")):
            return False
        if not self.released_sets_only:
            return True
        rest = path[len(root):].strip("/")
        head = rest.split("/", 1)[0].split("(", 1)[0]
        return head in ("", "$metadata") or released_view(head)


def configured_paths(env: str) -> list[str]:
    """The service paths in the setting ``env``: ``path`` or ``NAME=path#EntitySet`` items, comma-separated."""
    out = []
    for item in (os.environ.get(env) or "").split(","):
        item = item.split("=", 1)[-1].split("#", 1)[0].strip().rstrip("/")
        if item.startswith("/"):
            out.append(item)
    return out


def released_view(name: str) -> bool:
    """True when SAP's private-cloud file (the extract) marks the CDS view ``name`` (any case) released."""
    st = sap_state("CDS_STOB", name.upper())
    return st is not None and st.state == "released"


# ── Release state ───────────────────────────────────────────────────────────────────────────────────────────────

@functools.lru_cache(maxsize=1)
def release_extract() -> dict[str, Any]:
    """The extract of SAP's release files (source block and objects)."""
    return json.loads(RELEASE_STATE_PATH.read_text(encoding="utf-8"))


def sap_state(object_type: str, name: str) -> Optional[SapState]:
    """SAP's state of one object (FUNC, TABL or CDS_STOB), or None when the extract does not hold it."""
    rec = release_extract()["objects"].get(f"{object_type}:{name}")
    if rec is None:
        return None
    pce, pub, cls = rec.get("pce") or {}, rec.get("pub") or {}, rec.get("cls") or {}
    if pce.get("state") == "released":
        state = "released"
    elif cls.get("state"):
        state = cls["state"]
    elif pce.get("state"):
        state = pce["state"]
    else:
        state = "not-listed"
    successors = tuple(s["name"] for s in (pce.get("successors") or cls.get("successors") or []))
    return SapState(state=state, successors=successors, pce=pce.get("state", ""), pub=pub.get("state", ""),
                    classification=cls.get("state", ""), group=pce.get("group") or cls.get("group") or "")


def source_label() -> str:
    """Where the states come from, short: repository and commit."""
    s = release_extract()["source"]
    return f"SAP/abap-atc-cr-cv-s4hc at {s['commit'][:7]}"


# ── Register ────────────────────────────────────────────────────────────────────────────────────────────────────

class Register:
    def __init__(self, entries: list[Interface]) -> None:
        self.entries = entries
        self.by_id = {e.id: e for e in entries}
        self._http = [e for e in entries if e.kind == "http"]

    def rfc(self, name: str) -> Optional[Interface]:
        """The register entry of a function module; the customer staging module is matched by its configured name."""
        e = self.by_id.get(name)
        if e is not None and e.kind == "rfc":
            return e
        for e in self.entries:
            if e.name_from_env and name and (os.environ.get(e.name_from_env) or "").strip() == name:
                return e
        return None

    def http(self, system_type: str, method: str, path: str) -> Optional[Interface]:
        """The first HTTP entry (file order) for this system type whose method and path pattern match."""
        for e in self._http:
            if (not system_type or system_type in e.systems) and e.matches(method, path):
                return e
        return None


def _entry(raw: dict[str, Any]) -> Interface:
    missing = {"id", "kind", "systems", "access", "state"} - set(raw)
    if missing:
        raise RegisterError(f"register entry {raw.get('id', '?')} has no {', '.join(sorted(missing))}")
    if raw["kind"] not in ("rfc", "http", "sql"):
        raise RegisterError(f"{raw['id']}: kind must be rfc, http or sql")
    if raw["state"] not in STATES:
        raise RegisterError(f"{raw['id']}: state {raw['state']!r} is not one of {', '.join(STATES)}")
    if not raw.get("source") and not raw.get("unverified"):
        raise RegisterError(f"{raw['id']}: every entry needs a source URL or unverified: true")
    if raw.get("source") and not str(raw["source"]).startswith("https://"):
        raise RegisterError(f"{raw['id']}: source must be an https URL")
    sap = None
    if raw["kind"] == "rfc" and not raw.get("name_from_env"):
        sap = sap_state("FUNC", raw["id"])
        if sap is None:
            raise RegisterError(f"{raw['id']}: not in the release-state extract; run scripts/refresh_release_state.py")
        if raw["state"] != "customer" and raw["state"] != sap.state:
            raise RegisterError(f"{raw['id']}: the register says {raw['state']}, SAP's files say {sap.state} "
                                f"({source_label()})")
    for cds in raw.get("backed_by") or []:
        st = sap_state("CDS_STOB", cds)
        if st is None or st.state != "released":
            raise RegisterError(f"{raw['id']}: backed_by {cds} is {st.state if st else 'not in the extract'}, "
                                "not released")
    paths = tuple(raw.get("paths") or ())
    if raw["kind"] == "http" and not paths and not raw.get("paths_from_env"):
        raise RegisterError(f"{raw['id']}: an http entry needs paths or paths_from_env")
    return Interface(
        id=raw["id"], kind=raw["kind"], systems=tuple(raw["systems"]), access=raw["access"], state=raw["state"],
        purpose=raw.get("purpose", ""), source=raw.get("source", ""), unverified=bool(raw.get("unverified")),
        alternative=raw.get("alternative", ""), prohibited=raw.get("prohibited", ""), note=raw.get("note", ""),
        called=raw.get("called", True), guarded=raw.get("guarded", True), called_by=tuple(raw.get("called_by") or ()),
        backed_by=tuple(raw.get("backed_by") or ()), methods=tuple(m.upper() for m in raw.get("methods") or ()),
        paths=paths, name_from_env=raw.get("name_from_env", ""), paths_from_env=raw.get("paths_from_env", ""),
        released_sets_only=bool(raw.get("released_sets_only")), sap=sap,
        _patterns=tuple(re.compile(p) for p in paths))


def load(path: Path = REGISTER_PATH) -> Register:
    """Read and check a register file. Raises RegisterError on any inconsistency."""
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    entries = [_entry(r) for r in doc.get("interfaces") or []]
    ids = [e.id for e in entries]
    if dupes := sorted({i for i in ids if ids.count(i) > 1}):
        raise RegisterError(f"duplicate register ids: {', '.join(dupes)}")
    return Register(entries)


@functools.lru_cache(maxsize=1)
def register() -> Register:
    return load()


# ── Policy ──────────────────────────────────────────────────────────────────────────────────────────────────────

def resolve_policy(value: Optional[str]) -> str:
    """The policy in force: the system's setting, else MERIDIAN_INTERFACE_POLICY, else any."""
    p = (value or os.environ.get(POLICY_ENV) or "any").strip().lower()
    if p not in POLICIES:
        raise InterfacePolicyError(f"interface policy {p!r} is not one of {', '.join(POLICIES)}")
    return p


def default_policy(system_type: str) -> Optional[str]:
    """The policy a newly registered system starts with: released for S/4HANA Cloud public edition, where SAP offers
    released APIs only; None (the deployment default) for every other type."""
    return "released" if system_type == "s4hana_cloud" else None


def allowed(iface: Optional[Interface], policy: str) -> bool:
    if policy == "any":
        return True
    if iface is None or iface.prohibited:
        return False
    return iface.state in POLICY_STATES[policy]


def refusal(name: str, iface: Optional[Interface], policy: str, table: str = "") -> str:
    """The sentence a refused call raises: the interface, SAP's state, the successor or alternative, the way out.
    The facts come first, so a shortened copy (run coverage keeps 300 characters) still names them."""
    on = f" for table {table}" if table else ""
    if iface is None:
        head = (f"Interface policy '{policy}' refused {name}{on} before it was sent: it is not in Meridian's SAP "
                "interface register (sap/interfaces.yaml).")
    else:
        origin = f" ({source_label()})" if iface.sap else (f" ({iface.source})" if iface.source else "")
        head = f"Interface policy '{policy}' refused {name}{on} before it was sent: SAP state {iface.state}{origin}."
        if iface.prohibited:
            head += f" Prohibited for third-party use by {iface.prohibited}."
        if iface.successors:
            head += f" Successor named by SAP: {', '.join(iface.successors)}."
        elif not iface.alternative:
            head += " SAP names no successor."
    if table and (t := sap_state("TABL", table)) is not None and t.state != "not-listed":
        head += f" Table {table}: {t.state}" + (f", successor {', '.join(t.successors)}." if t.successors else ".")
    if iface is not None and not iface.successors and iface.alternative:
        head += f" SAP names no successor; documented alternative: {iface.alternative}"
        head += "" if head.endswith(".") else "."
    return head + (" Change the system's interface policy (Connection settings) only if your SAP contract and Basis "
                   "team allow this interface.")


# ── Run coverage: which interface a table was read through ─────────────────────────────────────────────────────

def describe_read(path: str, table: str, reader: str = "") -> dict[str, Any]:
    """The run-coverage fields for one table: the interface it was read through and that interface's state, and the
    table's own state in SAP's files with the successor SAP names (so a reviewer sees, per table, what was used)."""
    # extraction path -> the register entry it reads through (the table readers and ODP over RFC name their function)
    path_interface = {"released_odata": "s4op.odata.released_views", "odp_odata": "odp.odata",
                      "odp": "RODPS_REPL_ODP_FETCH", "odata": "s4op.odata_v2.released_apis"}
    out: dict[str, Any] = {}
    if path == "table_reader":
        name = reader or "RFC_READ_TABLE"
    else:
        name = path_interface.get(path, "")
    if name:
        iface = register().by_id.get(name)
        out["interface"] = name
        out["interface_state"] = iface.state if iface else "unregistered"
    t = sap_state("TABL", table)
    if t is not None:
        out["table_state"] = t.state
        if t.successors:
            out["table_successor"] = list(t.successors)
    return out


# ── Ledger ──────────────────────────────────────────────────────────────────────────────────────────────────────

@dataclass
class _Row:
    interface: str
    kind: str
    method: str
    state: str
    system_type: str
    policy: str
    technical_user: str
    calls: int = 0
    refused: int = 0
    errors: int = 0
    first_at: Optional[datetime] = None
    last_at: Optional[datetime] = None


class CallLedger:
    """Calls per interface, thread-safe. ``rows()`` gives plain dicts for storage."""

    def __init__(self) -> None:
        self._rows: dict[tuple[str, ...], _Row] = {}
        self._lock = threading.Lock()

    def record(self, *, interface: str, kind: str, method: str, state: str, system_type: str, policy: str,
               technical_user: str, outcome: str, at: Optional[datetime] = None) -> None:
        """outcome: call (sent), refused (not sent), error (sent and failed: counted on top of the call)."""
        at = at or datetime.now(timezone.utc)
        key = (interface, method, system_type, technical_user, policy)
        with self._lock:
            row = self._rows.get(key)
            if row is None:
                row = self._rows[key] = _Row(interface, kind, method, state, system_type, policy, technical_user)
            if outcome == "call":
                row.calls += 1
            elif outcome == "refused":
                row.refused += 1
            elif outcome == "error":
                row.errors += 1
            row.first_at = min(row.first_at, at) if row.first_at else at
            row.last_at = max(row.last_at, at) if row.last_at else at

    def rows(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(vars(r)) for r in sorted(self._rows.values(), key=lambda r: (r.interface, r.method))]

    def drain(self) -> list[dict[str, Any]]:
        """The rows, emptied (a read process hands its counts to the parent this way)."""
        with self._lock:
            out = [dict(vars(r)) for r in self._rows.values()]
            self._rows.clear()
        return out

    def merge(self, rows: list[dict[str, Any]]) -> None:
        with self._lock:
            for r in rows:
                key = (r["interface"], r["method"], r["system_type"], r["technical_user"], r["policy"])
                cur = self._rows.get(key)
                if cur is None:
                    self._rows[key] = _Row(**r)
                    continue
                cur.calls, cur.refused, cur.errors = cur.calls + r["calls"], cur.refused + r["refused"], \
                    cur.errors + r["errors"]
                cur.first_at = min(x for x in (cur.first_at, r["first_at"]) if x) if (cur.first_at or r["first_at"]) else None
                cur.last_at = max(x for x in (cur.last_at, r["last_at"]) if x) if (cur.last_at or r["last_at"]) else None


_SCOPE: contextvars.ContextVar[Optional[CallLedger]] = contextvars.ContextVar("sap_interface_ledger", default=None)


@contextlib.contextmanager
def recording() -> Iterator[CallLedger]:
    """Count every SAP call of the connectors made inside this block into one ledger (one run)."""
    ledger = CallLedger()
    token = _SCOPE.set(ledger)
    try:
        yield ledger
    finally:
        _SCOPE.reset(token)


# ── Guard ───────────────────────────────────────────────────────────────────────────────────────────────────────

def _path_label(path: str) -> str:
    """An unregistered path, cut to its first two segments: later segments can hold keys or user ids."""
    parts = [p for p in path.split("/") if p][:2]
    return "/" + "/".join(parts) + ("/..." if len([p for p in path.split("/") if p]) > 2 else "")


class InterfaceGuard:
    """The one check every SAP call of a connector passes: policy first, then the count.

    Made with the connector (in the caller's thread, so it joins the ledger of an open ``recording()``); the
    connector's connection parameters bind the policy and technical user (``bind``)."""

    def __init__(self, system_type: str = "") -> None:
        self.system_type = system_type
        self.policy_setting = ""
        self.technical_user = ""
        self.ledger = _SCOPE.get() or CallLedger()

    def bind(self, policy: str = "", user: str = "") -> None:
        self.policy_setting = policy or ""
        self.technical_user = user or ""
        if (scoped := _SCOPE.get()) is not None:
            self.ledger = scoped

    @property
    def policy(self) -> str:
        return resolve_policy(self.policy_setting)

    def _record(self, interface: str, kind: str, method: str, state: str, outcome: str) -> None:
        self.ledger.record(interface=interface, kind=kind, method=method, state=state, system_type=self.system_type,
                           policy=self.policy, technical_user=self.technical_user, outcome=outcome)

    @contextlib.contextmanager
    def rfc(self, function: str, table: str = "") -> Iterator[None]:
        """Around one RFC call: refuse it (InterfacePolicyError) or count it, and count a failure."""
        policy = self.policy
        iface = register().rfc(function)
        name = iface.id if iface else function
        state = iface.state if iface else "unregistered"
        if not allowed(iface, policy):
            self._record(name, "rfc", "RFC", state, "refused")
            raise InterfacePolicyError(refusal(function, iface, policy, table))
        self._record(name, "rfc", "RFC", state, "call")
        try:
            yield
        except BaseException:
            self._record(name, "rfc", "RFC", state, "error")
            raise

    @contextlib.contextmanager
    def sql(self, interface: str) -> Iterator[None]:
        """Around one SQL statement on a database SAP documents for the purpose (the Migration Cockpit's remote SAP
        HANA staging schema): refuse it or count it, as ``rfc`` does, by the register entry's id."""
        policy = self.policy
        iface = register().by_id.get(interface)
        iface = iface if iface is not None and iface.kind == "sql" else None
        state = iface.state if iface else "unregistered"
        if not allowed(iface, policy):
            self._record(interface, "sql", "SQL", state, "refused")
            raise InterfacePolicyError(refusal(interface, iface, policy))
        self._record(interface, "sql", "SQL", state, "call")
        try:
            yield
        except BaseException:
            self._record(interface, "sql", "SQL", state, "error")
            raise

    def on_request(self, request: Any) -> None:
        """httpx request hook: refuse before sending, or count."""
        method, path = request.method, request.url.path
        iface = register().http(self.system_type, method, path)
        name = iface.id if iface else f"(unregistered) {_path_label(path)}"
        state = iface.state if iface else "unregistered"
        request.extensions["meridian_interface"] = (name, state)
        policy = self.policy
        if not allowed(iface, policy):
            self._record(name, "http", method, state, "refused")
            raise InterfacePolicyError(refusal(f"{method} {_path_label(path) if iface is None else path}", iface,
                                               policy))
        self._record(name, "http", method, state, "call")

    def on_response(self, response: Any) -> None:
        """httpx response hook: an HTTP error status counts as an error of that interface."""
        if response.status_code >= 400:
            name, state = response.request.extensions.get("meridian_interface") or ("(unregistered)", "unregistered")
            self._record(name, "http", response.request.method, state, "error")

    def attach(self, client: Any) -> None:
        """Put the hooks on an httpx client (idempotent)."""
        hooks = client.event_hooks
        if self.on_request not in hooks.setdefault("request", []):
            hooks["request"].append(self.on_request)
            hooks.setdefault("response", []).append(self.on_response)
        client.event_hooks = hooks
