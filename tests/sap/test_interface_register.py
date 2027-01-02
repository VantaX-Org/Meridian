"""The SAP interface register (sap/interfaces.yaml) and SAP's release states computed from SAP's own files.

Slice C1: every function module and SAP REST path the code names is in the register, with a source or unverified.
Slice C2: the state of an ABAP object is computed from the extract of SAP/abap-atc-cr-cv-s4hc, and a typed state that
disagrees with it is refused.
"""
from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import pytest

from sap import interface_register as ir

ROOT = Path(__file__).resolve().parents[2]

# Where the code names SAP interfaces. Function modules: anywhere in the connector layer, the services, the routes
# (the write-back BAPI map) and the workers. SAP REST paths: the connector layer; in api/services only the SAP API
# prefixes, because /api/... there is Meridian's own API, the Aletheia engine or Ollama.
FM_DIRS = ("sap", "api/services", "api/routes", "workers")
REST_DIRS = {"sap": r"^/(odata|odatav4|sap/opu|api|oauth2?|profile|list|Users)(/|$)",
             "api/services": r"^/(odata|odatav4|sap/opu|profile|list/v4|oauth2?)(/|$)"}
# Quoted names shaped like a function module that are not one (each with its reason).
NOT_INTERFACES = {
    "RFC_USER": "the default RFC user name (SAP_RFC_USER), not a function",
    "RFC_CLOSED": "a pyrfc error text matched in sap/rfc.py",
    "RODPS_REPL_TEST": "the ODP subscriber type Meridian sends, not a function",
}
FM_SHAPE = re.compile(r"^(/[A-Z0-9]+/)?(BAPI|RFC|DDIF|RODPS|EM|HR|BBP|Z_MERIDIAN|SWNC|TH|SUSR|STFC|RPY)_[A-Z0-9_]+$")


def _py(dirs) -> list[Path]:
    return [p for d in dirs for p in (ROOT / d).rglob("*.py") if "__pycache__" not in p.parts]


def _strings(tree: ast.AST) -> list[tuple[int, str]]:
    """String constants and f-strings (placeholders as "x") of a module, with their line."""
    out = []
    for n in ast.walk(tree):
        if isinstance(n, ast.JoinedStr):
            out.append((n.lineno, "".join(v.value if isinstance(v, ast.Constant) else "x" for v in n.values)))
        elif isinstance(n, ast.Constant) and isinstance(n.value, str):
            out.append((n.lineno, n.value))
    return out


def _constants(tree: ast.Module) -> dict[str, str]:
    return {t.id: n.value.value for n in tree.body if isinstance(n, ast.Assign) and isinstance(n.value, ast.Constant)
            and isinstance(n.value.value, str) for t in n.targets if isinstance(t, ast.Name)}


def _rfc_names_called(path: Path, tree: ast.Module) -> list[tuple[int, str]]:
    """First arguments of .call(...), ._rfc(conn, ...), BAPICall(...) that are literals or module constants: a call
    site with a new name is caught even when the name has a shape FM_SHAPE does not know."""
    consts = _constants(tree)
    out = []
    for n in ast.walk(tree):
        if not isinstance(n, ast.Call):
            continue
        f = n.func
        name = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""
        idx = {"call": 0, "BAPICall": 0, "_rfc": 1}.get(name)
        if idx is None or len(n.args) <= idx:
            continue
        if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id == "redis":
            continue
        a = n.args[idx]
        if isinstance(a, ast.Constant) and isinstance(a.value, str):
            out.append((n.lineno, a.value))
        elif isinstance(a, ast.Name) and a.id in consts:
            out.append((n.lineno, consts[a.id]))
    return out


def test_every_function_module_in_the_code_is_in_the_register():
    reg = ir.register()
    missing = []
    for p in _py(FM_DIRS):
        tree = ast.parse(p.read_text(encoding="utf-8"))
        names = [(ln, s) for ln, s in _strings(tree) if FM_SHAPE.match(s)] + _rfc_names_called(p, tree)
        for ln, s in names:
            if s in NOT_INTERFACES or reg.rfc(s) is not None:
                continue
            if s.startswith("/") and not FM_SHAPE.match(s):  # an HTTP path passed to .call of another client
                continue
            missing.append(f"{p.relative_to(ROOT)}:{ln} {s}")
    assert not missing, ("function modules not in sap/interfaces.yaml (add an entry with its SAP state and source):\n"
                         + "\n".join(sorted(set(missing))))


def test_every_sap_rest_path_in_the_code_is_in_the_register():
    reg = ir.register()
    missing = []
    for d, prefix in REST_DIRS.items():
        shape = re.compile(prefix)
        for p in _py([d]):
            for ln, s in _strings(ast.parse(p.read_text(encoding="utf-8"))):
                if " " in s or "\n" in s or not shape.match(s):
                    continue
                path = s.split("?", 1)[0]
                if not any(e.kind == "http" and any(pt.search(path) for pt in e._patterns) for e in reg.entries):
                    missing.append(f"{p.relative_to(ROOT)}:{ln} {s}")
    assert not missing, "SAP REST paths not in sap/interfaces.yaml:\n" + "\n".join(sorted(set(missing)))


def test_the_scan_catches_a_new_unreleased_function_and_path(tmp_path):
    """The two scans above fail for a module that adds an unregistered interface (the acceptance test of C1)."""
    src = ('from sap.base import BAPICall\n'
           'X = "SWNC_COLLECTOR_GET_AGGREGATES"\n'
           'def f(conn):\n    conn.call(X)\n    conn.execute_bapi(BAPICall("Z_NEW_READER", {}))\n'
           'PATH = "/odata/v3/Brand"\n')
    tree = ast.parse(src)
    reg = ir.register()
    called = {s for _, s in _rfc_names_called(tmp_path / "m.py", tree)}
    assert called == {"SWNC_COLLECTOR_GET_AGGREGATES", "Z_NEW_READER"}
    assert all(reg.rfc(s) is None for s in called)
    assert reg.http("successfactors", "GET", "/odata/v3/Brand") is None


def test_every_entry_has_a_source_or_is_marked_unverified(tmp_path):
    for e in ir.register().entries:
        assert e.source.startswith("https://") or e.unverified, e.id
    bad = tmp_path / "r.yaml"
    bad.write_text("interfaces:\n  - {id: RFC_PING, kind: rfc, systems: [ecc], access: metadata, state: classicAPI}\n")
    with pytest.raises(ir.RegisterError, match="source URL or unverified"):
        ir.load(bad)


def test_called_by_files_name_the_interface():
    """The register's called_by is checked, so it cannot drift from the code."""
    for e in ir.register().entries:
        for f in e.called_by:
            text = (ROOT / f).read_text(encoding="utf-8")
            if e.kind in ("rfc", "sql"):
                assert e.id in text or (e.name_from_env and e.name_from_env in text), f"{e.id} not named in {f}"
            elif e.paths_from_env:  # the customer's own service paths: the file reads the setting that holds them
                assert e.paths_from_env in text, f"{e.paths_from_env} not read in {f}"
            else:
                strings = [s for _, s in _strings(ast.parse(text))]
                assert any(p.search(s) for p in e._patterns for s in strings), f"no {e.id} path in {f}"


def test_http_matching_is_specific_first_and_per_system():
    reg = ir.register()
    assert reg.http("successfactors", "POST", "/odata/v2/upsert").id == "sf.odata_v2.upsert"
    assert reg.http("successfactors", "GET", "/odata/v2/EmpJob/$metadata").id == "sf.odata_v2.metadata"
    assert reg.http("successfactors", "GET", "/odata/v2/EmpJob").id == "sf.odata_v2"
    assert reg.http("concur", "GET", "/odata/v2/EmpJob") is None  # an SF path is not a Concur interface
    assert reg.http("s4hana_onprem", "GET", "/sap/opu/odata/sap/API_PRODUCT_SRV/A_Product").id == \
        "s4op.odata_v2.released_apis"
    assert reg.http("s4hana_onprem", "GET", "/sap/opu/odata/sap/ZCUSTOM_SRV/Items").id == "s4op.odata_v2.other"
    assert reg.http("s4hana_cloud", "POST", "/sap/opu/odata4/sap/api_product/srvd_a2x/sap/a_product/0001/$batch").id \
        == "s4hc.odata"


# ── C2: SAP's release states, computed ─────────────────────────────────────────────────────────────────────────

def test_states_come_from_sap_files():
    assert ir.sap_state("FUNC", "RFC_READ_TABLE").state == "noAPI"
    assert ir.sap_state("FUNC", "BAPI_TRANSACTION_COMMIT").state == "released"
    mara = ir.sap_state("TABL", "MARA")
    assert mara.state == "notToBeReleased" and mara.successors[0] == "I_PRODUCT"
    # a classic BAPI stays classicAPI although the private-cloud file will not release it for ABAP Cloud
    sd = ir.sap_state("FUNC", "BAPI_MATERIAL_SAVEDATA")
    assert (sd.state, sd.pce, sd.successors) == ("classicAPI", "notToBeReleased", ("I_PRODUCTTP_2",))
    assert ir.sap_state("FUNC", "BAPI_MATERIAL_GETINTNUMBER").state == "noAPI"
    assert ir.sap_state("FUNC", "BAPI_BUPA_ROLE_ADD").successors == ("BAPI_BUPA_ROLE_ADD_2",)
    assert ir.sap_state("FUNC", "BAPI_CUSTOMER_CHANGEFROMDATA1").state == "not-listed"
    assert ir.sap_state("FUNC", "RFC_READ_TABLE").group == "SDTX"  # the S_RFC function group, from SAP's file


def test_a_typed_state_that_disagrees_with_sap_fails(tmp_path):
    bad = tmp_path / "r.yaml"
    bad.write_text("interfaces:\n  - {id: RFC_READ_TABLE, kind: rfc, systems: [ecc], access: read, state: released,"
                   " source: 'https://github.com/SAP/abap-atc-cr-cv-s4hc'}\n")
    with pytest.raises(ir.RegisterError, match="the register says released, SAP's files say noAPI"):
        ir.load(bad)


def test_a_backing_cds_view_must_be_released(tmp_path):
    bad = tmp_path / "r.yaml"
    bad.write_text("interfaces:\n  - {id: x, kind: http, systems: [btp], access: read, state: released, paths: ['/x'],"
                   " backed_by: [I_NOT_IN_THE_EXTRACT], unverified: true}\n")
    with pytest.raises(ir.RegisterError, match="not released"):
        ir.load(bad)


def test_the_extract_names_its_origin_and_licence():
    src = ir.release_extract()["source"]
    assert re.fullmatch(r"[0-9a-f]{40}", src["commit"]) and src["licence"] == "Apache-2.0"
    assert set(src["files"]) == {"pce", "pub", "cls"} and all(re.fullmatch(r"[0-9a-f]{64}", f["sha256"])
                                                             for f in src["files"].values())
    lic = (ROOT / "sap/dictionaries/sap_release_state/LICENSE").read_text()
    assert "Apache License" in lic and "Version 2.0" in lic
    assert "abap-atc-cr-cv-s4hc" in (ROOT / "THIRD_PARTY_NOTICES.md").read_text()


def test_the_extract_holds_every_object_meridian_uses():
    """A new table in the extraction registry or a new function in the register needs a refresh of the extract
    (scripts/refresh_release_state.py), otherwise its state would be unknown."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("refresh", ROOT / "scripts/refresh_release_state.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    have = set(json.loads(ir.RELEASE_STATE_PATH.read_text())["objects"])
    missing = sorted(f"{t}:{n}" for t, n in mod.wanted() if f"{t}:{n}" not in have)
    assert not missing, f"run scripts/refresh_release_state.py: {missing}"


def test_sixty_read_tables_are_not_to_be_released_each_with_a_successor():
    objs = ir.release_extract()["objects"]
    ntr = [k for k, v in objs.items() if k.startswith("TABL:") and (v.get("pce") or {}).get("state") == "notToBeReleased"]
    assert len(ntr) == 60
    assert all(ir.sap_state("TABL", k.split(":", 1)[1]).successors for k in ntr)


# ── the guard sits in one place ────────────────────────────────────────────────────────────────────────────────

def test_every_rfc_call_in_the_connector_goes_through_the_guard():
    """sap/rfc.py sends RFC calls only inside RFCConnector._rfc; every other path calls self._rfc or self.call."""
    tree = ast.parse((ROOT / "sap/rfc.py").read_text(encoding="utf-8"))
    guard = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "_rfc")
    inside = {id(n) for n in ast.walk(guard)}
    stray = [n.lineno for n in ast.walk(tree) if isinstance(n, ast.Attribute) and n.attr == "call"
             and id(n) not in inside and not (isinstance(n.value, ast.Name) and n.value.id == "self")]
    assert not stray, f"RFC calls outside the guard at sap/rfc.py lines {stray}"
