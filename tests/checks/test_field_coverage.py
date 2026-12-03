"""docs/field-coverage/*.md must match what scripts/field_coverage.py generates."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_field_coverage_docs_up_to_date():
    result = subprocess.run(
        [sys.executable, "scripts/field_coverage.py", "--check"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, (
        "Field-coverage docs are stale; run `python scripts/field_coverage.py`.\n"
        + result.stdout
        + result.stderr
    )


def test_every_field_has_an_enabled_rule_or_a_stated_exclusion():
    """Each object's docs (kept current by the test above) report 100% decided coverage."""
    short = []
    for doc in sorted((ROOT / "docs" / "field-coverage").glob("*.md")):
        row = next((l for l in doc.read_text().splitlines() if "counted as decided" in l), "")
        if "**100.0%**" not in row:
            short.append(f"{doc.stem}: {row or 'row missing'}")
    assert not short, "Fields lack an enabled rule and an EXCLUDED reason:\n" + "\n".join(short)
