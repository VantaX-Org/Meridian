"""Every write to a customer's SAP system goes through the live-write gate (api/services/live_write_gate.py).

Three static proofs over the source, no database and no SAP:

1. The write surface of sap/ is complete: every function there that sends an HTTP POST, PUT, PATCH, MERGE or DELETE,
   or commits a BAPI (BAPI_TRANSACTION_COMMIT), is in WRITE_SURFACE or reached only from one inside its module. A new
   write function in sap/ fails here until it is listed, and so falls under proof 2.
2. Every call of the write surface in api/ and workers/ sits lexically inside ``with live_write_gate.opened(...)``
   or inside a function the gate lists in SENDERS.
3. Every call of a SENDERS function sits inside ``with live_write_gate.opened(...)``, inside another sender, or
   hands it no connection at all (a literal None: a dry run, which cannot write).

Resolution follows each file's imports (``from sap import s4_load``, ``from api.services.migration import
instance_move as im``), so a write is found whatever name it is imported under.
"""
from __future__ import annotations

import ast
import functools
from pathlib import Path
from typing import Iterator, Optional

import pytest

from api.services import live_write_gate as gate

ROOT = Path(__file__).resolve().parents[1]
GATE = "api.services.live_write_gate"

# The connector write surface: module functions and connector methods that change data in SAP.
WRITE_FUNCS = frozenset({
    "sap.bapi_writeback.write_record",
    "sap.bapi_create.create",
    "sap.s4_load.load",
    "sap.s4_load.send_batch",
    "sap.ariba_load.load",
    "sap.concur_load.load",
    "sap.concur_load.load_users",
    "sap.concur_load.load_list_items",
    "sap.fieldglass.upload",
    # the staging load function module call (a customer FM that writes the Migration Cockpit staging tables)
    "api.services.migration.staging_load.load",
})
WRITE_METHODS = frozenset({
    "sap.successfactors.SuccessFactorsConnector.upsert",
    "sap.successfactors.SuccessFactorsConnector.insert",
    "sap.successfactors.SuccessFactorsConnector.delete",
    "sap.successfactors.SuccessFactorsConnector.call_function",
    "sap.successfactors.SuccessFactorsConnector.call_action",
    "sap.s4hana_cloud.S4HanaCloudConnector.update_entity",
    # SQL INSERTs into the Migration Cockpit's remote SAP HANA staging schema (the hana_sql staging path)
    "api.services.migration.staging_hana.HanaStaging.insert",
})
WRITE_SURFACE = WRITE_FUNCS | WRITE_METHODS
# Method names whose call is a write wherever it appears; insert and delete are too common a name, so they count only
# on a receiver that is a connection.
_ALWAYS = {"upsert", "update_entity", "call_function", "call_action"}
_ON_CONN = {"insert", "delete"}
_CONN_NAMES = {"conn", "connector"}
# the staging schema connection a HanaSqlWriter holds (self.db): its insert is a write
_DB_ATTRS = {"db"}
# the cloud loads are picked per target type (cloud_load._module): ``m.load(conn, ...)``
_LOAD_ON_CONN = {"load", "upload"}
_WRITE_HTTP = {"POST", "PUT", "PATCH", "MERGE", "DELETE"}
# POSTs that only read: each named with the reason
READ_POSTS = {
    "sap.ariba_load.read_status": "vendorDataRequests is a query: the POST body names the vendors to report on",
}


def _modname(p: Path) -> str:
    return ".".join(p.relative_to(ROOT).with_suffix("").parts).removesuffix(".__init__")


def _files(*tops: str) -> Iterator[Path]:
    for t in tops:
        yield from sorted((ROOT / t).rglob("*.py"))


def _aliases(tree: ast.AST, mod: str) -> dict[str, str]:
    """Local name -> dotted target, from every import in the file (function-level ones too) and its own defs."""
    out: dict[str, str] = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                out[a.asname or a.name.split(".")[0]] = a.name if a.asname else a.name.split(".")[0]
        elif isinstance(n, ast.ImportFrom) and n.module and n.level == 0:
            for a in n.names:
                out[a.asname or a.name] = f"{n.module}.{a.name}"
    for n in getattr(tree, "body", []):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.setdefault(n.name, f"{mod}.{n.name}")
    return out


def _dotted(e: ast.AST) -> Optional[str]:
    if isinstance(e, ast.Name):
        return e.id
    if isinstance(e, ast.Attribute):
        base = _dotted(e.value)
        return f"{base}.{e.attr}" if base else None
    return None


def _resolve(func: ast.AST, aliases: dict[str, str]) -> Optional[str]:
    d = _dotted(func)
    if not d:
        return None
    head, _, rest = d.partition(".")
    if head in aliases:
        return aliases[head] + (f".{rest}" if rest else "")
    return d


def _is_gate_open(call: ast.AST, aliases: dict[str, str]) -> bool:
    return isinstance(call, ast.Call) and _resolve(call.func, aliases) == f"{GATE}.opened"


class _Site:
    def __init__(self, file: str, line: int, target: str, chain: tuple[str, ...], gated: bool, call: ast.Call):
        self.file, self.line, self.target, self.chain, self.gated, self.call = file, line, target, chain, gated, call

    def __repr__(self) -> str:
        return f"{self.file}:{self.line} {self.target} in {'.'.join(self.chain[-1:]) or '<module>'}"


def _walk(tree: ast.Module, mod: str, aliases: dict[str, str]) -> list[tuple[ast.Call, tuple[str, ...], bool]]:
    """Every call with its enclosing qualified names (outermost first) and whether it is inside ``with opened``."""
    out = []
    stack: list[tuple[ast.AST, tuple[str, ...], bool]] = [(tree, (), False)]
    while stack:
        node, chain, gated = stack.pop()
        for child in ast.iter_child_nodes(node):
            c, g = chain, gated
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                c = chain + ((f"{chain[-1]}.{child.name}" if chain else f"{mod}.{child.name}"),)
            if isinstance(child, (ast.With, ast.AsyncWith)) and any(
                    _is_gate_open(i.context_expr, aliases) for i in child.items):
                g = True
            if isinstance(child, ast.Call):
                out.append((child, c, g))
            stack.append((child, c, g))
    return out


def _write_target(call: ast.Call, aliases: dict[str, str]) -> Optional[str]:
    target = _resolve(call.func, aliases)
    if target in WRITE_FUNCS:
        return target
    if isinstance(call.func, ast.Attribute):
        attr, recv = call.func.attr, call.func.value
        recv_name = recv.id if isinstance(recv, ast.Name) else None
        first = call.args[0] if call.args else None
        first_name = first.id if isinstance(first, ast.Name) else (
            first.attr if isinstance(first, ast.Attribute) else None)
        if attr in _ALWAYS:
            return f"<connector>.{attr}"
        if attr in _ON_CONN and recv_name in _CONN_NAMES:
            return f"<connector>.{attr}"
        if attr == "insert" and isinstance(recv, ast.Attribute) and recv.attr in _DB_ATTRS:
            return "<staging schema>.insert"
        if attr in _LOAD_ON_CONN and first_name in _CONN_NAMES and (target or "").split(".")[0] != "self":
            return f"<module>.{attr}"
    return None


def _parsed(*tops: str) -> Iterator[tuple[str, str, ast.Module, dict[str, str]]]:
    for p in _files(*tops):
        mod = _modname(p)
        tree = ast.parse(p.read_text(), str(p))
        yield str(p.relative_to(ROOT)), mod, tree, _aliases(tree, mod)


_SCAN = list(_parsed("api", "workers"))
_CALLS = [(file, aliases, call, chain, gated) for file, mod, tree, aliases in _SCAN
          for call, chain, gated in _walk(tree, mod, aliases)]


def _defs() -> dict[str, ast.AST]:
    out: dict[str, ast.AST] = {}
    for _, mod, tree, _a in _SCAN:
        stack: list[tuple[ast.AST, str]] = [(tree, mod)]
        while stack:
            node, prefix = stack.pop()
            for child in ast.iter_child_nodes(node):
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    q = f"{prefix}.{child.name}"
                    out[q] = child
                    stack.append((child, q))
    return out


def _in_sender(chain: tuple[str, ...]) -> bool:
    return any(q in gate.SENDERS for q in chain)


def _write_sites(calls: Optional[list] = None) -> list[_Site]:
    sites = []
    for file, aliases, call, chain, gated in _CALLS if calls is None else calls:
        t = _write_target(call, aliases)
        if t:
            sites.append(_Site(file, call.lineno, t, chain, gated, call))
    return sites


# sender methods by name: [(class, qualified name)]; a call of that name counts for every class the file names (two
# staging writers share ``write``)
_METHOD_SENDERS: dict[str, list[tuple[str, str]]] = {}
for _s in sorted(gate.SENDERS):
    if _s.split(".")[-2][:1].isupper():
        _METHOD_SENDERS.setdefault(_s.rsplit(".", 1)[1], []).append((_s.split(".")[-2], _s))


def _senders_of(call: ast.Call, aliases: dict[str, str], file: str) -> list[str]:
    target = _resolve(call.func, aliases)
    if target in gate.SENDERS:
        return [target]
    if isinstance(call.func, ast.Attribute) and call.func.attr in _METHOD_SENDERS:
        return [q for cls, q in _METHOD_SENDERS[call.func.attr] if cls in _text(file)]
    return []


@functools.lru_cache(maxsize=None)
def _text(file: str) -> str:
    return (ROOT / file).read_text()


def _conn_is_none(call: ast.Call, fn: ast.AST) -> bool:
    """The call hands the sender a literal None for its connection parameter (conn or connector)."""
    args = getattr(fn, "args", None)
    if args is None:
        return False
    names = [a.arg for a in args.posonlyargs + args.args]
    if names and names[0] in ("self", "cls"):
        names = names[1:]
    for i, a in enumerate(call.args):
        if i < len(names) and names[i] in _CONN_NAMES and isinstance(a, ast.Constant) and a.value is None:
            return True
    return any(k.arg in _CONN_NAMES and isinstance(k.value, ast.Constant) and k.value.value is None
               for k in call.keywords)


def test_the_scan_finds_the_writes_it_is_meant_to():
    sites = _write_sites()
    kinds = {s.target for s in sites}
    # a scan that finds nothing proves nothing: these are the write calls known today
    for t in ("sap.bapi_writeback.write_record", "sap.bapi_create.create", "sap.s4_load.load", "sap.fieldglass.upload",
              "api.services.migration.staging_load.load", "<connector>.upsert", "<connector>.update_entity",
              "<connector>.call_function", "<connector>.call_action", "<connector>.insert", "<connector>.delete",
              "<module>.load", "<staging schema>.insert"):
        assert t in kinds, f"the scan no longer finds {t}: {sorted(kinds)}"
    assert len(sites) >= 14


def _calls_of(src: str, mod: str = "api.services.probe") -> list:
    tree = ast.parse(src)
    aliases = _aliases(tree, mod)
    return [("probe.py", aliases, c, chain, g) for c, chain, g in _walk(tree, mod, aliases)]


@pytest.mark.parametrize("src", [
    "from sap.bapi_writeback import write_record as w\ndef f(conn):\n    w(conn, 'm', 'k', {}, apply=True)\n",
    "from sap import s4_load\ndef f(conn):\n    s4_load.load(conn, {}, {}, {})\n",
    "def f(connector):\n    connector.upsert('User', [])\n",
    "def f(connector):\n    connector.delete('User(1)')\n",
    "def f(conn):\n    conn.update_entity('A_BusinessPartner', '1', {})\n",
    "def f(conn, m):\n    m.load(conn, {})\n",
    "class W:\n    def write(self):\n        self.db.insert('/1LT/DSX', ['A'], [('1',)])\n",
    # a with block that is not the gate does not count
    "import contextlib\nfrom sap import fieldglass as fg\ndef f(conn):\n    with contextlib.nullcontext():\n"
    "        fg.upload(conn, {}, b'')\n",
])
def test_the_scan_catches_a_bypass(src):
    bypass = [x for x in _write_sites(_calls_of(src)) if not x.gated and not _in_sender(x.chain)]
    assert len(bypass) == 1, src


def test_the_scan_accepts_a_write_inside_the_gate():
    src = ("from api.services import live_write_gate as gate\nfrom sap.bapi_writeback import write_record\n"
           "def f(s):\n    with gate.opened(s, 'bapi_fix', 't', target_id='x', subject='y') as conn:\n"
           "        write_record(conn, 'm', 'k', {}, apply=True)\n")
    sites = _write_sites(_calls_of(src))
    assert len(sites) == 1 and sites[0].gated


def test_every_sap_write_call_is_inside_the_gate_or_a_sender():
    bypass = [s for s in _write_sites() if not s.gated and not _in_sender(s.chain)]
    assert not bypass, ("SAP write calls outside `with live_write_gate.opened(...)` and outside every "
                        f"live_write_gate.SENDERS function: {bypass}")


def test_every_sender_exists_and_is_called_only_through_the_gate():
    defs = _defs()
    missing = sorted(s for s in gate.SENDERS if s not in defs)
    assert not missing, f"live_write_gate.SENDERS names functions that do not exist: {missing}"
    bad, seen = [], set()
    for file, aliases, call, chain, gated in _CALLS:
        for s in _senders_of(call, aliases, file):
            if chain and chain[-1] == s:
                continue
            seen.add(s)
            if gated or _in_sender(chain) or _conn_is_none(call, defs[s]):
                continue
            bad.append(f"{file}:{call.lineno} {s}")
    assert not bad, f"senders called outside the gate with a connection: {bad}"
    assert seen == set(gate.SENDERS), f"senders nobody calls (remove them): {sorted(set(gate.SENDERS) - seen)}"


def _sap_primitive(fn: ast.AST) -> bool:
    """The function itself sends an HTTP write or commits a BAPI (not counting nested defs)."""
    for n in ast.walk(fn):
        if n is not fn and isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if isinstance(n, ast.Call):
            lits = [a.value for a in n.args[:1] if isinstance(a, ast.Constant) and isinstance(a.value, str)]
            if isinstance(n.func, ast.Attribute) and n.func.attr in ("send", "_request_with_retry", "request") \
                    and lits and lits[0].upper() in _WRITE_HTTP:
                return True
            if isinstance(n.func, ast.Attribute) and n.func.attr == "call" and n.args and (
                    (isinstance(n.args[0], ast.Constant) and n.args[0].value == "BAPI_TRANSACTION_COMMIT")
                    or (isinstance(n.args[0], ast.Name) and n.args[0].id == "COMMIT")):
                return True
        if isinstance(n, ast.IfExp):
            for side in (n.body, n.orelse):
                if isinstance(side, ast.Constant) and str(side.value).upper() in _WRITE_HTTP:
                    return True
    return False


def test_the_write_surface_of_sap_is_complete():
    problems = []
    for file, mod, tree, _a in _parsed("sap"):
        funcs: dict[str, ast.AST] = {}

        def visit(node: ast.AST, prefix: str) -> None:
            for child in ast.iter_child_nodes(node):
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    q = f"{prefix}.{child.name}"
                    if not isinstance(child, ast.ClassDef):
                        funcs[q] = child
                    visit(child, q)
        visit(tree, mod)

        def callers(q: str) -> list[str]:
            name = q.rsplit(".", 1)[1]
            out = []
            for cq, fn in funcs.items():
                if cq == q or q.startswith(cq + "."):
                    continue
                for n in ast.walk(fn):
                    if isinstance(n, ast.Call) and ((isinstance(n.func, ast.Name) and n.func.id == name) or (
                            isinstance(n.func, ast.Attribute) and n.func.attr == name)):
                        out.append(cq)
                        break
            return out

        def covered(q: str, depth: int = 0) -> bool:
            # a nested def belongs to its outer function
            outer = next((p for p in funcs if q.startswith(p + ".") and p in WRITE_SURFACE), None)
            if q in WRITE_SURFACE or outer:
                return True
            up = callers(q)
            return bool(up) and depth < 6 and all(covered(c, depth + 1) for c in up)

        for q, fn in funcs.items():
            if _sap_primitive(fn) and q not in READ_POSTS and not covered(q):
                problems.append(f"{file}: {q}")
    assert not problems, ("sap/ functions that write to SAP and are not in WRITE_SURFACE (add them, and gate "
                          f"their callers): {problems}")


@pytest.mark.parametrize("name", sorted(WRITE_METHODS))
def test_write_methods_exist(name):
    import importlib
    mod, cls, meth = name.rsplit(".", 2)
    assert hasattr(getattr(importlib.import_module(mod), cls), meth)
