"""scripts/verify_module_prod.py with mocked HTTP and git: the pass path and each way it must fail."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "verify_module_prod", Path(__file__).resolve().parents[1] / "scripts" / "verify_module_prod.py")
vmp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(vmp)

PACK = """module: material_master
rules:
  - id: MM001
    message: Base unit missing
  - id: MM002
    message: Weight unit
  - id: MM900
    enabled: false
"""
SIDECAR = "module: material_master\nrules:\n  - id: MM-G1\n    enabled: false\n"
OTHER = "module: sd_customer_master\nrules:\n  - id: CM001\n"


def _git(files: dict[str, str], tag_sha: str = "abc123", head_sha: str = "abc123"):
    def git(*args: str) -> str:
        if args[0] == "ls-tree":
            return "\n".join(files) + "\n"
        if args[0] == "show":
            return files[args[1].split(":", 1)[1]]
        if args[0] == "rev-list":
            return tag_sha + "\n"
        if args[0] == "rev-parse":
            return head_sha + "\n"
        raise AssertionError(args)
    return git


def _files(field_fitness: bool = True) -> dict[str, str]:
    f = {
        "checks/rules/ecc/material_master.yaml": PACK,
        "checks/rules/ecc/material_master.generated.yaml": SIDECAR,
        "checks/rules/ecc/sd_customer_master.yaml": OTHER,
        "checks/rules/successfactors/column_map.yaml": "not: rules\n",
        "api/main.py": "",
    }
    if field_fitness:
        f["checks/field_fitness.py"] = ""
    return f


def _rule(rid: str, enabled: bool = True) -> dict:
    return {"name": f"{rid}: msg", "module": "material_master", "enabled": enabled, "source": "yaml"}


def _http(catalogue=None, findings=None, dqs=55.2, version="0.0.750", runs=True):
    catalogue = catalogue if catalogue is not None else [
        _rule("MM001"), _rule("MM002"), _rule("MM900", False), _rule("MM-G1", False)]
    findings = findings if findings is not None else [
        {"check_id": c, "module": "material_master", "details": {}}
        for c in ("MM001", "MM002", "MU-MARA-BISMT", "TR-MARA-MEINS-REQ")]
    calls: list[tuple[str, dict]] = []

    def http_get(base, path, token, params=None):
        calls.append((path, dict(params or {})))
        if path == "/health/live":
            assert token is None
            return {"status": "ok", "version": version}
        assert token == "tok"
        p = params or {}
        if path == "/api/v1/rules":
            assert p["source"] == "yaml"
            rows = [r for r in catalogue if r["module"] == p["module"]]
            return {"rules": rows[p["offset"]:p["offset"] + p["limit"]], "total": len(rows)}
        if path == "/api/v1/versions":
            assert p["status"] == "complete"
            if not runs or p["module"] != "material_master":
                return {"versions": [], "total": 0}
            return {"versions": [{"id": "v1", "run_at": "2026-12-04T10:00:00", "status": "complete",
                                  "metadata": {"modules": ["material_master"]},
                                  "dqs_summary": {"material_master": {"composite_score": dqs}}}], "total": 1}
        if path == "/api/v1/findings":
            assert p["version_id"] == "v1" and p["limit"] <= 200
            rows = [f for f in findings if f["module"] == p["module"]]
            return {"findings": rows[p["offset"]:p["offset"] + p["limit"]], "total": len(rows)}
        raise vmp.HttpError(f"GET {path} -> HTTP 404")
    http_get.calls = calls
    return http_get


def _run(monkeypatch, http=None, files=None, waived=frozenset(), **git_kw):
    monkeypatch.setattr(vmp, "git", _git(files if files is not None else _files(), **git_kw))
    monkeypatch.setattr(vmp, "http_get", http or _http())
    return vmp.verify("material_master", "http://x", "abc123", "tok", set(waived))


def _status(rep) -> dict[str, bool]:
    return {name: ok for ok, name, _ in rep.rows}


def test_all_pass(monkeypatch):
    rep = _run(monkeypatch)
    assert rep.ok, rep.render()
    text = rep.render()
    assert "YAML 4 rules" in text and "2/2 enabled rules evaluated" in text and "material_master 55.2" in text
    assert "RESULT: PASS" in text


def test_yaml_parse_ignores_column_map_and_reads_sidecar(monkeypatch):
    monkeypatch.setattr(vmp, "git", _git(_files()))
    rules = vmp.yaml_rules_at("abc123", list(_files()))
    assert ("ecc", "material_master", "MM-G1", False) in rules
    assert vmp.target_modules("customer_master", rules) == {"sd_customer_master"}
    assert vmp.target_modules("material_master", rules) == {"material_master"}


def test_commit_mismatch_fails(monkeypatch):
    rep = _run(monkeypatch, tag_sha="def456")
    assert not _status(rep)["version"] and not rep.ok


def test_dev_version_fails(monkeypatch):
    assert not _status(_run(monkeypatch, http=_http(version="0.0.0-dev")))["version"]


def test_catalogue_missing_rule_fails_and_extra_is_info(monkeypatch):
    cat = [_rule("MM001"), _rule("MM900", False), _rule("MM-G1", False), _rule("OLD1", False)]
    rep = _run(monkeypatch, http=_http(catalogue=cat, findings=[
        {"check_id": c, "module": "material_master", "details": {}} for c in ("MM001", "MU-X", "TR-X")]))
    st = _status(rep)
    assert not st["catalogue"] and st["coverage"]
    assert "MM002" in rep.render() and "1 extra not in YAML (info)" in rep.render()


def test_unevaluated_rule_fails(monkeypatch):
    rep = _run(monkeypatch, http=_http(findings=[
        {"check_id": c, "module": "material_master", "details": {}} for c in ("MM001", "MU-X", "TR-X")]))
    assert not _status(rep)["coverage"] and "missing e.g. MM002" in rep.render()


def test_errored_finding_fails(monkeypatch):
    rep = _run(monkeypatch, http=_http(findings=[
        {"check_id": "MM001", "module": "material_master", "details": {"error": "boom"}},
        {"check_id": "MM002", "module": "material_master", "details": {}},
        {"check_id": "MU-X", "module": "material_master", "details": {}},
        {"check_id": "TR-X", "module": "material_master", "details": {}}]))
    assert not _status(rep)["errors"]


def test_missing_dqs_fails(monkeypatch):
    assert not _status(_run(monkeypatch, http=_http(dqs=None)))["dqs"]


def test_no_complete_run_fails(monkeypatch):
    rep = _run(monkeypatch, http=_http(runs=False))
    assert not rep.ok and not _status(rep)["run"]


def test_family_required_only_when_at_commit(monkeypatch):
    f = [{"check_id": c, "module": "material_master", "details": {}} for c in ("MM001", "MM002")]
    assert not _status(_run(monkeypatch, http=_http(findings=f)))["family misuse"]
    rep = _run(monkeypatch, http=_http(findings=f), files=_files(field_fitness=False))
    assert rep.ok, rep.render()
    rep = _run(monkeypatch, http=_http(findings=f), waived={"misuse", "target_readiness"})
    assert rep.ok and "waived" in rep.render()


EXT_PACK = PACK + """  - id: MM1500
    check_class: extension_delta
"""


def test_extension_delta_found_by_check_class(monkeypatch):
    files = {**_files(), "checks/rules/ecc/material_master.yaml": EXT_PACK}
    cat = [_rule("MM001"), _rule("MM002"), _rule("MM900", False), _rule("MM-G1", False), _rule("MM1500")]
    base = [{"check_id": c, "module": "material_master", "details": {}} for c in ("MM001", "MM002", "MU-1", "TR-1")]
    rep = _run(monkeypatch, files=files, http=_http(findings=base, catalogue=cat))
    assert not _status(rep)["family extension_delta"], rep.render()
    hit = base + [{"check_id": "MM1500", "module": "material_master", "details": {}}]
    rep = _run(monkeypatch, files=files, http=_http(findings=hit, catalogue=cat))
    assert _status(rep)["family extension_delta"], rep.render()
    # no extension_delta rule at the commit: not required
    assert _status(_run(monkeypatch))["family extension_delta"]


def test_auth_failure_is_failure_not_proof(monkeypatch):
    def http_get(base, path, token, params=None):
        if path == "/health/live":
            return {"version": "0.0.750"}
        raise vmp.HttpError(f"GET {path} -> HTTP 401")
    rep = _run(monkeypatch, http=http_get)
    assert not rep.ok and "HTTP 401" in rep.render()


def test_main_requires_token(monkeypatch, capsys):
    monkeypatch.delenv("MERIDIAN_TOKEN", raising=False)
    assert vmp.main(["--module", "material_master", "--base-url", "http://x"]) == 2


def test_main_exit_codes(monkeypatch):
    monkeypatch.setenv("MERIDIAN_TOKEN", "tok")
    monkeypatch.setattr(vmp, "git", _git(_files()))
    monkeypatch.setattr(vmp, "http_get", _http())
    assert vmp.main(["--module", "material_master", "--base-url", "http://x", "--expect-commit", "abc123"]) == 0
    monkeypatch.setattr(vmp, "http_get", _http(dqs=None))
    assert vmp.main(["--module", "material_master", "--base-url", "http://x", "--expect-commit", "abc123"]) == 1


def test_http_get_raises_on_401(monkeypatch):
    import urllib.error

    def boom(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, None)
    monkeypatch.setattr(vmp.urllib.request, "urlopen", boom)
    with pytest.raises(vmp.HttpError, match="HTTP 401"):
        vmp.http_get("http://x", "/api/v1/rules", "tok")
