#!/usr/bin/env python3
"""Post-deploy verification that one module is live and correct on a NXT Meridian deployment.

Read-only: every request is a GET. Exit 0 only when every check passes; any check that cannot be proven fails.

Usage:
    export MERIDIAN_TOKEN=...   # an API key or bearer token of a user with "view" permission
    export MERIDIAN_BASE_URL=http://meridian.example.invalid   # the deployment under test; no default
    python scripts/verify_module_prod.py --module material_master \\
        --expect-commit 3c1b2e6f6

MERIDIAN_TOKEN is sent as ``Authorization: Bearer <token>``. Create it the normal way (Admin, API keys, or a
user's own session token). This script never logs in and never mints a token.

Checks:
  1. version   /health/live reports version X.Y.Z; git tag vX.Y.Z must resolve to --expect-commit.
  2. catalogue every rule id parsed from the YAML packs (checks/rules/**, at --expect-commit) is in
               GET /api/v1/rules?source=yaml for the module. Catalogue extras are reported, not failed (the
               API seeds missing rules at start and never deletes, so a stale extra is possible).
  3. run       the latest complete run of the module: every enabled catalogue rule has a finding, no finding
               carries an error, and every module in the run has a DQS (dqs_summary[m].composite_score).
  4. families  rule families that exist at --expect-commit must show up in the run: misuse (MU-*) and
               target readiness (TR-*) when checks/field_fitness.py is present; extension-delta rules when an
               extension_delta source file is present. Waive one with --allow-missing-family when the module
               legitimately has none (the waiver is printed in the report).

Traps this avoids: a 401/403/404 is a failure, never proof a route exists; rule counts come from parsed YAML,
never grep; nothing is read off the box (prod runs a .pyc image).
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[1]
RULES_ROOT = "checks/rules"
_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)  # safe either way; C is ~10x faster on 7.5 MB
NOT_RULES = {"column_map.yaml"}  # same exclusion as checks/rule_files.py

# module argument -> how to pick the YAML modules it covers
MODULE_ALIASES = {
    "successfactors": ("category", "successfactors"),
    "customer_master": ("module", "sd_customer_master"),
    "material_master": ("module", "material_master"),
}

# family -> (marker path substring at the commit, finding check_id prefix or None when unknown, applies to)
FAMILIES = {
    "misuse": ("checks/field_fitness.py", "MU-", None),
    "target_readiness": ("checks/field_fitness.py", "TR-", None),
    # extension-delta rules have no id prefix; they are found by check_class in the YAML at the commit
    "extension_delta": (None, "check_class:extension_delta", {"customer_master", "material_master"}),
}


class Report:
    def __init__(self) -> None:
        self.rows: list[tuple[bool, str, str]] = []

    def add(self, ok: bool, name: str, detail: str) -> bool:
        self.rows.append((ok, name, detail))
        return ok

    @property
    def ok(self) -> bool:
        return bool(self.rows) and all(r[0] for r in self.rows)

    def render(self) -> str:
        lines = [f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}" for ok, name, detail in self.rows]
        lines.append(f"RESULT: {'PASS' if self.ok else 'FAIL'} ({sum(r[0] for r in self.rows)}/{len(self.rows)})")
        return "\n".join(lines)


class HttpError(Exception):
    pass


def http_get(base_url: str, path: str, token: str | None, params: dict | None = None) -> dict:
    """GET a JSON body. Any non-200 or non-JSON answer raises HttpError (a 401 proves nothing)."""
    url = base_url.rstrip("/") + path
    if params:
        url += "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            status, body = r.status, r.read()
    except urllib.error.HTTPError as e:
        raise HttpError(f"GET {path} -> HTTP {e.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise HttpError(f"GET {path} -> {e}") from None
    if status != 200:
        raise HttpError(f"GET {path} -> HTTP {status}")
    try:
        return json.loads(body)
    except ValueError:
        raise HttpError(f"GET {path} -> not JSON") from None


def git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(REPO), *args], check=True, capture_output=True, text=True).stdout


def tree_at(commit: str) -> list[str]:
    return git("ls-tree", "-r", "--name-only", commit).splitlines()


def _yaml_rule_dicts(commit: str, paths: list[str]):
    """(category, module, rule dict) for every rule in the YAML packs at the commit, read the way
    api/services/tenant_seed.py seeds the catalogue."""
    for p in paths:
        parts = p.split("/")
        if not (p.startswith(RULES_ROOT + "/") and len(parts) == 4 and p.endswith(".yaml") and parts[3] not in NOT_RULES):
            continue
        doc = yaml.load(git("show", f"{commit}:{p}"), Loader=_LOADER) or {}
        if not isinstance(doc, dict):
            continue
        module = doc.get("module") or Path(parts[3]).stem
        for r in doc.get("rules") or []:
            if isinstance(r, dict) and r.get("id"):
                yield parts[2], module, r


def yaml_rules_at(commit: str, paths: list[str]) -> list[tuple[str, str, str, bool]]:
    """(category, module, rule id, enabled) for every rule in the YAML packs at the commit."""
    return [(c, m, str(r["id"]), bool(r.get("enabled", True))) for c, m, r in _yaml_rule_dicts(commit, paths)]


def rule_ids_of_class(commit: str, paths: list[str], mods: set[str], check_class: str) -> set[str]:
    """Enabled rule ids of one check_class for the YAML modules at the commit."""
    return {str(r["id"]) for _, m, r in _yaml_rule_dicts(commit, paths)
            if m in mods and r.get("check_class") == check_class and r.get("enabled", True)}


def target_modules(module: str, rules: list[tuple[str, str, str, bool]]) -> set[str]:
    kind, value = MODULE_ALIASES.get(module, ("module", module))
    return {m for c, m, _, _ in rules if (c if kind == "category" else m) == value}


def paged(base_url: str, path: str, token: str | None, key: str, params: dict, limit: int) -> list[dict]:
    items: list[dict] = []
    while True:
        body = http_get(base_url, path, token, {**params, "limit": limit, "offset": len(items)})
        page = body.get(key) or []
        items += page
        if not page or len(items) >= int(body.get("total") or 0):
            return items


def check_version(rep: Report, base_url: str, expect: str) -> None:
    try:
        version = http_get(base_url, "/health/live", None).get("version")
    except HttpError as e:
        rep.add(False, "version", str(e))
        return
    if not version or version.startswith("0.0.0"):
        rep.add(False, "version", f"deployed version unknown ({version!r})")
        return
    try:
        tagged = git("rev-list", "-n1", f"v{version}").strip()
        expected = git("rev-parse", expect).strip()
    except subprocess.CalledProcessError as e:
        rep.add(False, "version", f"deployed v{version}; git could not resolve tag or commit: {e.stderr.strip()}")
        return
    rep.add(tagged == expected, "version", f"deployed v{version} = {tagged[:10]}, expected {expected[:10]}")


def verify(module: str, base_url: str, expect_commit: str, token: str | None,
           waived: frozenset[str] | set[str] = frozenset()) -> Report:
    rep = Report()
    check_version(rep, base_url, expect_commit)

    paths = tree_at(expect_commit)
    rules = yaml_rules_at(expect_commit, paths)
    mods = target_modules(module, rules)
    if not mods:
        rep.add(False, "catalogue", f"no YAML rules for module {module!r} at {expect_commit[:10]}")
        return rep
    yaml_ids = {(m, rid) for _, m, rid, _ in rules if m in mods}

    # 2. catalogue vs YAML
    try:
        cat = [r for m in sorted(mods)
               for r in paged(base_url, "/api/v1/rules", token, "rules", {"module": m, "source": "yaml"}, 1000)]
    except HttpError as e:
        rep.add(False, "catalogue", str(e))
        return rep
    cat_ids = {(r.get("module"), str(r.get("name") or "").split(":")[0]) for r in cat}
    missing = sorted(yaml_ids - cat_ids)
    extra = sorted(cat_ids - yaml_ids)
    rep.add(not missing, "catalogue",
            f"YAML {len(yaml_ids)} rules over {len(mods)} module(s), catalogue {len(cat_ids)}, missing {len(missing)}"
            + (f" e.g. {', '.join(r for _, r in missing[:5])}" if missing else "")
            + (f"; {len(extra)} extra not in YAML (info)" if extra else ""))

    # 3. latest complete run
    try:
        runs = [v for m in sorted(mods) for v in http_get(base_url, "/api/v1/versions", token, {
            "module": m, "status": "complete", "sort": "-run_at", "limit": 1}).get("versions") or []]
    except HttpError as e:
        rep.add(False, "run", str(e))
        return rep
    if not runs:
        rep.add(False, "run", f"no complete run for {', '.join(sorted(mods))}")
        return rep
    run = max(runs, key=lambda v: v.get("run_at") or "")
    run_mods = mods & set((run.get("metadata") or {}).get("modules") or [])
    vid = run["id"]
    rep.add(True, "run", f"latest complete run {vid} at {run.get('run_at')} covers {', '.join(sorted(run_mods))}"
            + (f"; not in this run: {', '.join(sorted(mods - run_mods))}" if mods - run_mods else ""))

    try:
        findings = [f for m in sorted(run_mods) for f in paged(
            base_url, "/api/v1/findings", token, "findings", {"version_id": vid, "module": m}, 200)]
    except HttpError as e:
        rep.add(False, "coverage", str(e))
        return rep
    found = {(f.get("module"), f.get("check_id")) for f in findings}
    enabled = {k for k in cat_ids if k[0] in run_mods} & {
        (r.get("module"), str(r.get("name") or "").split(":")[0]) for r in cat if r.get("enabled")}
    unevaluated = sorted(enabled - found)
    rep.add(not unevaluated, "coverage",
            f"{len(enabled) - len(unevaluated)}/{len(enabled)} enabled rules evaluated"
            + (f", missing e.g. {', '.join(r for _, r in unevaluated[:5])}" if unevaluated else ""))
    errored = sorted({f.get("check_id") for f in findings if (f.get("details") or {}).get("error")})
    rep.add(not errored, "errors", f"{len(errored)} of {len(findings)} findings errored"
            + (f" e.g. {', '.join(errored[:5])}" if errored else ""))
    dqs = (run.get("dqs_summary") or {})
    no_dqs = sorted(m for m in run_mods if (dqs.get(m) or {}).get("composite_score") is None)
    rep.add(bool(run_mods) and not no_dqs, "dqs",
            ", ".join(f"{m} {dqs[m]['composite_score']}" for m in sorted(run_mods) if m not in no_dqs)
            + (f"; no DQS for {', '.join(no_dqs)}" if no_dqs else "") or "run covers no target module")

    # 4. families present at the commit must show up in the run
    for fam, (marker, prefix, applies) in FAMILIES.items():
        if applies and module not in applies:
            continue
        if prefix.startswith("check_class:"):
            ids = rule_ids_of_class(expect_commit, paths, mods, prefix.split(":", 1)[1])
            present, match = bool(ids), (lambda c, ids=ids: c in ids)
        else:
            present, match = any(marker in p for p in paths), (lambda c, prefix=prefix: c.startswith(prefix))
        if not present:
            rep.add(True, f"family {fam}", f"not present at {expect_commit[:10]}, not required")
            continue
        n = sum(1 for f in findings if match(str(f.get("check_id") or "")))
        if n:
            rep.add(True, f"family {fam}", f"{n} {prefix}* findings in run")
        else:
            rep.add(fam in waived, f"family {fam}", f"0 {prefix}* findings in run"
                    + (" (waived by --allow-missing-family)" if fam in waived else ""))
    return rep


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 epilog="Token: set MERIDIAN_TOKEN (sent as a Bearer token, view permission).")
    ap.add_argument("--module", required=True, help="successfactors, customer_master, material_master, or a raw module")
    ap.add_argument("--base-url", default=os.environ.get("MERIDIAN_BASE_URL"),
                    help="deployment URL; defaults to $MERIDIAN_BASE_URL (no built-in default)")
    ap.add_argument("--expect-commit", default="origin/main", help="commit the deployment should be (default origin/main)")
    ap.add_argument("--allow-missing-family", action="append", default=[], choices=sorted(FAMILIES),
                    help="waive one family that legitimately has no rules for this module (repeatable)")
    a = ap.parse_args(argv)
    if not a.base_url:
        print("Set MERIDIAN_BASE_URL or pass --base-url; there is no default host.", file=sys.stderr)
        return 2
    token = os.environ.get("MERIDIAN_TOKEN")
    if not token:
        print("MERIDIAN_TOKEN is not set; the API checks need a view-permission token.", file=sys.stderr)
        return 2
    rep = verify(a.module, a.base_url, a.expect_commit, token, set(a.allow_missing_family))
    print(f"Module {a.module} on {a.base_url}, expected commit {a.expect_commit}")
    print(rep.render())
    return 0 if rep.ok else 1


if __name__ == "__main__":
    sys.exit(main())
