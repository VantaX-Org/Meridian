"""Wave 5 touches api/services/rule_promotion.py by appending only (docs/phase2/W5-scale-aletheia-spec.md section 4.6)."""
import ast
import inspect
import subprocess
from pathlib import Path

import pytest

from api.services import rule_promotion as rp

ROOT = Path(__file__).resolve().parents[1]
GATE_NAMES = {"gate_candidate", "with_gate"}


def _main_source() -> str | None:
    out = subprocess.run(["git", "show", "origin/main:api/services/rule_promotion.py"], cwd=ROOT,
                         capture_output=True, text=True)
    return out.stdout if out.returncode == 0 else None


def test_existing_functions_unchanged():
    main = _main_source()
    if main is None:
        pytest.skip("origin/main is not available")
    now = ast.parse((ROOT / "api/services/rule_promotion.py").read_text())
    old = ast.parse(main)
    old_defs = {n.name: ast.get_source_segment(main, n) for n in old.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    src = (ROOT / "api/services/rule_promotion.py").read_text()
    now_defs = {n.name: ast.get_source_segment(src, n) for n in now.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    for name in ("classify", "enable", "revert", "drift"):
        assert now_defs[name] == old_defs[name], name
    assert rp.BUCKETS == ("promote", "review", "skip_unused", "needs_value_set")
    assert set(now_defs) - set(old_defs) <= GATE_NAMES  # only names of the gate block are new (none once main has it)
    assert "# ---- precision gate (Phase 2, Wave 5)" in src and src.rstrip().endswith(inspect.getsource(rp.with_gate).rstrip())


def test_gate_block_helpers():
    rule = {"id": "G1", "check_class": "null_check", "field": "MARA.MATKL", "enabled": False}
    assert rp.gate_candidate("material_master", rule)["enabled"] is True
    ev = rp.with_gate({"rate": 0.1}, {"id": "r", "status": "passed", "precision": 0.9, "precision_low": 0.8, "sample_size": 30})
    assert ev["gate"] == {"review_id": "r", "status": "passed", "precision": 0.9, "precision_low": 0.8, "sample_size": 30}
    assert rp.with_gate({}, None)["gate"] is None
