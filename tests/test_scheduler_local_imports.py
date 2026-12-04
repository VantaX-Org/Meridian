"""Function-local imports in the scheduler only run when their beat path fires, so a
renamed or removed target (e.g. the old ai_sync_quality.score_batch) slips past import
time. Resolve each one here so it fails in CI instead of in a nightly task."""
import ast
import importlib
from pathlib import Path

SCHEDULER = Path(__file__).resolve().parents[1] / "workers" / "scheduler.py"
REPO_PACKAGES = ("workers", "api", "db")


def _local_imports():
    tree = ast.parse(SCHEDULER.read_text())
    for fn in ast.walk(tree):
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for n in ast.walk(fn):
                if isinstance(n, ast.ImportFrom) and n.module and n.module.split(".")[0] in REPO_PACKAGES:
                    for a in n.names:
                        yield n.lineno, n.module, a.name


def test_scheduler_function_local_imports_resolve():
    found = list(_local_imports())
    assert found, "expected function-local repo imports in workers/scheduler.py"
    missing = []
    for lineno, module, name in found:
        mod = importlib.import_module(module)
        if not hasattr(mod, name):
            try:
                importlib.import_module(f"{module}.{name}")
            except ModuleNotFoundError:
                missing.append(f"scheduler.py:{lineno}: from {module} import {name}")
    assert not missing, "dead function-local imports:\n" + "\n".join(missing)
