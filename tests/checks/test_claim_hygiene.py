"""Claim hygiene: README and docs/market-positioning.md quote library numbers in a
product whose differentiator is "every number here is checkable" (docs/market-positioning.md:8-9).
They drifted anyway (8,114 vs 8,380 rules; 20 vs 21 classes; 9,791 vs 10,109 proofs) — the audits
found the stale claims and fixed them by hand, which is how they rotted a second time.

This test recomputes every quoted number from the tree and asserts the documents carry exactly
those values. A rule added, a class registered, a proof parametrized: the docs fail until they
are updated in the same commit. That is the whole point.

Run: pytest tests/checks/test_claim_hygiene.py
"""

from __future__ import annotations

import glob
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _rule_counts() -> tuple[int, int, int]:
    """(total, enabled, disabled) across every shipped rule YAML, sidecars included —
    the same traversal the rule audits measured with."""
    total = enabled = 0
    for f in glob.glob(str(ROOT / "checks/rules/*/*.yaml")):
        import yaml
        try:
            d = yaml.safe_load(open(f))
        except Exception:
            continue
        rules = d.get("rules", d) if isinstance(d, dict) else d
        if isinstance(rules, dict):
            rules = rules.get("rules", [])
        for r in rules or []:
            if isinstance(r, dict) and "check_class" in r:
                total += 1
                if r.get("enabled", True):
                    enabled += 1
    return total, enabled, total - enabled


def _collected(test_file: str) -> int:
    out = subprocess.run([sys.executable, "-m", "pytest", test_file, "--collect-only", "-q"],
                         cwd=ROOT, capture_output=True, text=True, timeout=600)
    m = re.search(r"(\d+) tests? collected", out.stdout)
    assert m, f"could not read a collection count from {test_file}:\n{out.stdout[-400:]}{out.stderr[-400:]}"
    return int(m.group(1))


@pytest.fixture(scope="module")
def numbers() -> dict:
    from checks.runner import REGISTRY
    total, enabled, disabled = _rule_counts()
    return {"classes": len(REGISTRY), "rules": total, "enabled": enabled, "disabled": disabled,
            "proofs": _collected("tests/checks/test_rule_proofs.py"),
            "integrity": _collected("tests/checks/test_rule_integrity.py")}


def test_registry_class_count_is_28(numbers):
    assert numbers["classes"] == 28  # guards the market-positioning row; REGISTRY changing means docs change


def test_rule_split_adds_up(numbers):
    assert numbers["enabled"] + numbers["disabled"] == numbers["rules"]


def test_readme_quotes_the_live_rule_total(numbers):
    txt = (ROOT / "README.md").read_text()
    assert f"**{numbers['rules']:,} validation rules**" in txt, \
        f"README:3 must carry the live count ({numbers['rules']:,})"
    assert f"— {numbers['enabled']:,} hand-authored plus {numbers['disabled']:,} derived" in txt, \
        "README:10 must carry the live enabled/derived split"


def test_market_positioning_table_quotes_live_numbers(numbers):
    txt = (ROOT / "docs/market-positioning.md").read_text()
    checks = [
        rf"\*\*{numbers['rules']:,} validation rules\*\*.*\({numbers['enabled']:,} hand-authored \+ {numbers['disabled']:,}",
        rf"{numbers['enabled']:,} hand-authored \+ {numbers['disabled']:,} DDIC-derived",
        rf"\*\*{numbers['classes']} check classes\*\*",
        rf"test_rule_proofs\.py` — {numbers['proofs']:,} cases",
        rf"test_rule_integrity\.py` — {numbers['integrity']:,} cases",
    ]
    for pat in checks:
        assert re.search(pat, txt), f"docs/market-positioning.md must carry /{pat}/ (live numbers)"


def test_stale_counts_are_gone(numbers):
    """The exact previous drift, banned from returning as prose."""
    for p in (ROOT / "README.md", ROOT / "docs/market-positioning.md"):
        txt = p.read_text()
        for stale in ("8,114", "5,395", "2,719", "20 check classes", "1,898 cases"):
            assert stale not in txt, f"{p.name} still quotes the stale {stale!r}"


# ---------------------------------------------------------------------------------------------------------------------
# Every count the current-state documents state, recomputed from the tree. Each metric has the phrasings the documents
# use; every match in every scanned file must carry the live value. Dated registers are not scanned: the debt register
# quotes old figures as history (docs/diligence/roadmap-and-debt.md) and the demo script quotes fixture figures.
# ---------------------------------------------------------------------------------------------------------------------
CURRENT_STATE_DOCS = (
    "CLAUDE.md", "README.md", "docs/market-positioning.md", "docs/ARCHITECTURE.md", "docs/security/DATA_FLOW.md",
    "docs/load/architecture.md", "docs/load/gaps.md", "docs/diligence/README.md", "docs/diligence/architecture.md",
    "docs/diligence/security.md", "docs/diligence/quality.md", "docs/diligence/operations.md",
    "docs/diligence/data-governance.md", "docs/diligence/competitive-position.md",
)


def _counts_module():
    sys.path.insert(0, str(ROOT / "scripts"))
    import diligence_counts
    return diligence_counts


@pytest.fixture(scope="module")
def tree() -> dict:
    return live_tree()


def live_tree() -> dict:
    """The counts the documents state, from the tree (scripts/diligence_counts.py, which the diligence pack uses)."""
    dc = _counts_module()
    rules = dc.rules()
    heads = dc.migrations()["head"]
    assert len(heads) == 1, f"the migration chain must have one head, found {heads}"
    api = dc.api_shape()
    tests = dc.test_inventory(False)
    fam = ("ecc", "successfactors", "warehouse", "ariba", "concur")
    return {
        "modules": rules["modules"], "modules_by_system": rules["modules_by_system"], "rules_by_system": rules["by_system"],
        "families": {(rules["modules_by_system"][f], rules["by_system"][f]) for f in fam},
        "system_types": len(dc.system_types()), "routers": api["include_router_calls"],
        "route_modules": api["route_modules"], "head": heads[0], "migration_files": dc.migrations()["files"],
        "pytest_files": tests["pytest_files"], "playwright_files": tests["playwright_spec_files"],
        "beat": dc.beat_tasks(), "next": dc.frontend_versions()["next"],
    }


def _num(s: str) -> int:
    return int(s.replace(",", ""))


# metric -> phrasings; group 1 is the number the document states
PHRASES: dict[str, tuple[str, ...]] = {
    "modules": (r"\b(\d+) (?:SAP )?modules\b",),
    "system_types": (r"\b(\d+) SAP system types\b",),
    "check_classes": (r"\b(\d+) check(?:-type)? classes\b",),
    "routers": (r"\b(\d+) (?:registered routers|routers registered|`include_router` calls)",),
    "route_modules": (r"\b(\d+) route modules\b",),
    "head": (r"\bhead `?(\d{3})\b",),
    "migration_files": (r"\b(\d+) migration files\b", r"\b(\d+) Alembic migrations\b", r"\b(\d+) files, head\b"),
    "pytest_files": (r"\b([\d,]+) pytest files\b", r"\b([\d,]+) `test_\*\.py`"),
    "playwright_files": (r"\b(\d+) (?:Playwright )?spec files\b",),
    "beat": (r"\b(\d+) beat (?:tasks|schedule entries)\b", r"Beat schedule \| (\d+) entries"),
}


def _value(metric: str, tree: dict, numbers: dict) -> int:
    return numbers["classes"] if metric == "check_classes" else tree[metric] if metric != "head" else int(tree["head"])


def test_every_stated_count_is_the_live_count(tree, numbers):
    wrong, seen = [], set()
    for rel in CURRENT_STATE_DOCS:
        txt = (ROOT / rel).read_text()
        for metric, pats in PHRASES.items():
            want = _value(metric, tree, numbers)
            for pat in pats:
                for m in re.finditer(pat, txt):
                    seen.add(metric)
                    if _num(m.group(1)) != want:
                        line = txt.count("\n", 0, m.start()) + 1
                        wrong.append(f"{rel}:{line}: {m.group(0)!r} but the tree has {want:,} ({metric})")
    assert not wrong, "stale counts (recomputed from the tree):\n" + "\n".join(wrong)
    assert seen == set(PHRASES), f"no document states {set(PHRASES) - seen}: a phrasing changed, update PHRASES"


def test_every_stated_rule_count_is_a_live_rule_count(tree, numbers):
    """A comma-grouped rule count must be the total, the enabled or derived split, or one family's count."""
    live = {numbers["rules"], numbers["enabled"], numbers["disabled"], *tree["rules_by_system"].values()}
    wrong = []
    for rel in CURRENT_STATE_DOCS:
        txt = (ROOT / rel).read_text()
        for m in re.finditer(r"\b(\d{1,3}(?:,\d{3})+) (?:YAML |SAP )?(?:validation )?rules\b", txt):
            if _num(m.group(1)) not in live:
                wrong.append(f"{rel}:{txt.count(chr(10), 0, m.start()) + 1}: {m.group(0)!r}")
    assert not wrong, f"rule counts that are not live ({sorted(live)}):\n" + "\n".join(wrong)


def test_module_tables_carry_live_family_counts(tree):
    """README.md and CLAUDE.md tabulate modules per family: (modules, rules) per row, as on disk."""
    row = re.compile(r"^\|[^|\n]*\((\d+)\)[^|\n]*\|[^|\n]*\| ([\d,]+) \|\s*$", re.M)
    for rel in ("README.md", "CLAUDE.md"):
        rows = {(int(a), _num(b)) for a, b in row.findall((ROOT / rel).read_text())}
        assert rows == tree["families"], f"{rel} module table {sorted(rows)} != tree {sorted(tree['families'])}"
    assert sum(n for n, _ in tree["families"]) == tree["modules"]


def test_next_version_is_the_installed_one(tree):
    major = tree["next"].split(".")[0]
    for rel in CURRENT_STATE_DOCS:
        txt = (ROOT / rel).read_text()
        for m in re.finditer(r"Next\.js (\d+)(\.\d+\.\d+)?(?: dashboard \((\d+\.\d+\.\d+)\))?", txt):
            assert m.group(1) == major, f"{rel}: {m.group(0)!r}, frontend/package.json has {tree['next']}"
            full = (m.group(1) + m.group(2)) if m.group(2) else m.group(3)
            assert full in (None, tree["next"]), f"{rel}: {m.group(0)!r}, frontend/package.json has {tree['next']}"


def test_retired_claims_stay_retired():
    """Statements that were true of an older product and must not come back as prose."""
    banned = {
        "docs/ARCHITECTURE.md": ("are redundant", "not strictly required", "No tenant_id column required",
                                 "no access control depends on it"),
        "docs/diligence/architecture.md": ("Write-back is the only path that sends data towards SAP",),
        "docs/security/DATA_FLOW.md": ("No built-in GDPR DSAR tooling",),
        "README.md": ("29 modules", "33 migrations", "12 scheduled tasks"),
        "CLAUDE.md": ("29 modules", "~80"),
    }
    for rel, phrases in banned.items():
        txt = (ROOT / rel).read_text()
        for ph in phrases:
            assert ph not in txt, f"{rel} states the retired claim {ph!r}"


def test_load_docs_name_every_write_destination():
    """Each module that writes to SAP is named in the data-flow and load documents a reviewer reads."""
    writers = ("sap/s4_load.py", "sap/ariba_load.py", "sap/concur_load.py", "sap/fieldglass.py", "sap/bapi_writeback.py",
               "sap/bapi_create.py", "api/services/migration/staging_load.py", "api/services/migration/instance_move.py")
    for rel in ("docs/security/DATA_FLOW.md", "docs/load/architecture.md"):
        txt = (ROOT / rel).read_text()
        missing = [w for w in writers if w not in txt and w.split("/")[-1] not in txt]
        assert not missing, f"{rel} does not name {missing}"
    for w in writers:
        assert (ROOT / w).exists(), w


def test_every_gaps_register_citation_resolves():
    """Code cites the in-repo register as docs/load/gaps.md with a reference tag [Rn] or a gap number; each must exist."""
    reg = (ROOT / "docs/load/gaps.md").read_text()
    tags = set(re.findall(r"^- \*\*\[(R\d+)\]", reg, re.M))
    gaps = set(re.findall(r"^### (\d+)\.", reg, re.M))
    assert tags == {f"R{i}" for i in range(1, 15)} and gaps == {str(i) for i in range(1, 16)}
    out = subprocess.run(["git", "grep", "-n", "gaps\\.md", "--", ".", ":!docs/load/gaps.md"],
                         cwd=ROOT, capture_output=True, text=True).stdout.splitlines()
    assert out, "no code cites docs/load/gaps.md"
    bad = []
    for ln in out:
        if "gaps.md" in ln and "docs/load/gaps.md" not in ln and not ln.startswith("docs/load/"):  # a sibling link
            bad.append(f"{ln[:160]} (cite docs/load/gaps.md)")
        for ref in re.findall(r"docs/load/gaps\.md,? \[?((?:R\d+|\d+)(?:\]?(?:,| and) \[?R\d+)*)\]?", ln):
            for one in re.findall(r"R\d+|\d+", ref):
                if one not in (tags if one.startswith("R") else gaps):
                    bad.append(f"{ln[:160]}: {one} is not in docs/load/gaps.md")
    assert not bad, "\n".join(bad)


@pytest.mark.skipif(not __import__("os").environ.get("MERIDIAN_TEST_DB_URL"),
                    reason="MERIDIAN_TEST_DB_URL not set: the row-level security figures are measured on a live database")
def test_row_level_security_figures_are_live():
    """The RLS figures the security and architecture documents state, measured on a database migrated to this tree's
    head. A new tenant table without FORCE, or one more table, fails here until the documents say so."""
    dc = _counts_module()
    r = dc.rls()
    if r["alembic_head"] != dc.migrations()["head"]:
        pytest.skip(f"test database at {r['alembic_head']}, tree at {dc.migrations()['head']}: migrate it first")
    n, forced = r["tenant_tables_rls_enabled"], r["tenant_tables_rls_forced"]
    assert r["tenant_tables_without_rls"] == [] and n == r["tables_with_tenant_id"]
    sec = (ROOT / "docs/diligence/security.md").read_text()
    for row in (f"| Tables in `public` | {r['tables']} |", f"| Tables with a `tenant_id` column | {n} |",
                f"| ...RLS enabled | {n} |", f"| ...RLS forced | {forced} ", f"The {len(r['rls_tables'])} tables with RLS"):
        assert row in sec, f"docs/diligence/security.md must carry {row!r}"
    not_forced = sorted(r["tenant_tables_rls_not_forced"])
    for rel in ("docs/diligence/architecture.md", "docs/ARCHITECTURE.md"):
        txt = (ROOT / rel).read_text()
        assert f"{n} of {n}" in txt and f"{forced}" in txt, f"{rel} must state {n} of {n} enabled and {forced} forced"
        assert all(f"`{t}`" in txt for t in not_forced), f"{rel} must name the tables not forced: {not_forced}"


def test_migration_object_coverage_table_is_live():
    """docs/migration-object-coverage.md tabulates rules per object (hand-authored plus DDIC-derived): each cell is live."""
    import yaml
    per_module: dict[str, int] = {}
    for f in glob.glob(str(ROOT / "checks/rules/*/*.yaml")):
        d = yaml.safe_load(open(f))
        if isinstance(d, dict) and d.get("rules"):
            per_module[d.get("module")] = per_module.get(d.get("module"), 0) + len(d["rules"])
    txt = (ROOT / "docs/migration-object-coverage.md").read_text()
    cells = re.findall(r"\| \*?\*?([a-z_0-9]+)\*?\*? \| \*?\*?([\d,]+)\*?\*? ", txt)
    assert len(cells) >= 28, "the coverage table lost its rows"
    wrong = [f"{m}: {n} stated, {per_module.get(m)} in the tree" for m, n in cells if per_module.get(m) != _num(n)]
    assert not wrong, "docs/migration-object-coverage.md:\n" + "\n".join(wrong)
