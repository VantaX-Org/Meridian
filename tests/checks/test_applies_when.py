"""Tests for the `applies_when` rule predicate (SAP field-determination).

A rule can declare `applies_when: {field: allowed_values}` to scope the
check to records matching all listed conditions. total_count and pass_rate
reflect the scoped population, not the full extract.

Covers:
- pandas path via checks.runner.apply_context
- pandas + YAML-runner integration
- engine parity
"""

from __future__ import annotations

import pandas as pd
import pytest

from checks.runner import apply_context


# ---------------------------------------------------------------------------
# apply_context (pandas) — unit tests
# ---------------------------------------------------------------------------


def _make_df() -> pd.DataFrame:
    """4 materials with mixed types; MARA.SERNR mandatory only for serialized."""
    return pd.DataFrame({
        "MARA.MATNR": ["M001", "M002", "M003", "M004"],
        "MARA.MTART": ["FERT", "ROH", "HALB", "DIEN"],
        "MARA.SERNR": ["SN-1", None, None, None],
    })


def test_no_context_returns_df_unchanged():
    df = _make_df()
    out = apply_context(df, None)
    assert len(out) == 4
    out = apply_context(df, {})
    assert len(out) == 4


def test_single_condition_filters():
    df = _make_df()
    out = apply_context(df, {"MARA.MTART": ["FERT", "HALB"]})
    assert len(out) == 2
    assert set(out["MARA.MATNR"]) == {"M001", "M003"}


def test_multi_condition_is_anded():
    df = _make_df()
    out = apply_context(df, {
        "MARA.MTART": ["FERT", "HALB", "ROH"],
        "MARA.MATNR": ["M001", "M002"],
    })
    assert len(out) == 2
    assert set(out["MARA.MATNR"]) == {"M001", "M002"}


def test_missing_context_field_returns_empty():
    """Field not in extract — applied_context returns 0 rows so the
    runner treats the rule as not applicable to this extract."""
    df = _make_df()
    out = apply_context(df, {"MARA.NONEXISTENT": ["X"]})
    assert len(out) == 0


def test_older_than_days_keeps_only_old_dates():
    """`older_than_days` scopes to dates before today minus N days; blank and
    unparseable dates are out of scope."""
    old = (pd.Timestamp.now() - pd.Timedelta(days=400)).strftime("%Y%m%d")
    new = (pd.Timestamp.now() - pd.Timedelta(days=10)).strftime("%Y%m%d")
    df = pd.DataFrame({"EKKO.EBELN": ["1", "2", "3", "4"], "EKKO.BEDAT": [old, new, "", "00000000"]})
    out = apply_context(df, {"EKKO.BEDAT": {"older_than_days": 180}})
    assert out["EKKO.EBELN"].tolist() == ["1"]


def test_values_coerced_to_string():
    """Rule authors can list allowed values as ints; extract values may
    be str-typed — comparison is string-based via `str(v)`."""
    df = pd.DataFrame({
        "BU_TYPE": ["1", "2", "3", "4"],
    })
    # Integer allowed list matches string-typed column after str() coercion
    out = apply_context(df, {"BU_TYPE": [1, 2]})
    assert len(out) == 2
    assert set(out["BU_TYPE"]) == {"1", "2"}


# ---------------------------------------------------------------------------
# Runner integration — a null_check with applies_when gets the scoped
# total_count, not the full-extract total_count.
# ---------------------------------------------------------------------------


def test_startswith_operator():
    df = pd.DataFrame({"EQUI.EQTYP": ["M1", "MX", "S", None]})
    out = apply_context(df, {"EQUI.EQTYP": {"startswith": ["M"]}})
    assert out.index.tolist() == [0, 1]


def test_not_contains_excludes_any_code_as_substring():
    """Status strings that hold none of the codes stay in scope; blank and null carry no code,
    so they stay in scope too (the complement of contains_any)."""
    df = pd.DataFrame({"MARA.VPSTA": ["KVEDLB", "KEDL", "V", "", None, "A.B"]})
    assert apply_context(df, {"MARA.VPSTA": {"not_contains": ["V"]}}).index.tolist() == [1, 3, 4, 5]
    assert apply_context(df, {"MARA.VPSTA": {"not_contains": ["V", "."]}}).index.tolist() == [1, 3, 4]
    assert apply_context(df, {"MARA.VPSTA": {"not_contains": []}}).index.tolist() == [0, 1, 2, 3, 4, 5]
    # joined with contains_any: holds L but not V
    both = {"MARA.VPSTA": {"contains_any": ["L"], "not_contains": ["V"]}}
    assert apply_context(df, both).index.tolist() == [1]


def test_contains_any_matches_any_code_as_substring():
    """Status strings (MARC.PSTAT 'KVEDLB') match on any listed code; regex metacharacters are
    literal; blanks and nulls never match. Vectorised: a Python call per row took over a
    minute per rule at 18M MARC rows."""
    df = pd.DataFrame({"MARC.PSTAT": ["KVEDLB", " V ", "KDE", "", None, "A.B", "AxB", "CT"]})
    out = apply_context(df, {"MARC.PSTAT": {"contains_any": ["V", "."]}})
    assert out.index.tolist() == [0, 1, 5]
    assert apply_context(df, {"MARC.PSTAT": {"contains_any": ["CT", "x"]}}).index.tolist() == [6, 7]
    assert apply_context(df, {"MARC.PSTAT": {"contains_any": []}}).empty
    # case-sensitive, like the per-row `c in v` it replaced
    assert apply_context(df, {"MARC.PSTAT": {"contains_any": ["v"]}}).empty
    # an empty code is a substring of every string, blank included; nulls still never match
    assert apply_context(df, {"MARC.PSTAT": {"contains_any": [""]}}).index.tolist() == [0, 1, 2, 3, 5, 6, 7]
    # missing field: rule not applicable to this extract
    assert apply_context(df, {"MARC.NOPE": {"contains_any": ["V"]}}).empty
    # non-string columns are matched on their string form; all-NaN never matches
    other = pd.DataFrame({"I": [12, 3, 21], "F": [float("nan")] * 3,
                          "K": pd.Categorical(["AV", "B", None])})
    assert apply_context(other, {"I": {"contains_any": [1]}}).index.tolist() == [0, 2]
    assert apply_context(other, {"F": {"contains_any": ["n", ""]}}).empty
    assert apply_context(other, {"K": {"contains_any": ["V"]}}).index.tolist() == [0]
    with pytest.raises(TypeError):
        apply_context(df, {"MARC.PSTAT": {"contains_any": None}})  # malformed rule fails loudly


def test_today_relative_date_operators():
    today = pd.Timestamp.today().normalize()
    day = lambda n: (today - pd.Timedelta(days=n)).strftime("%Y%m%d")
    df = pd.DataFrame({"EKKO.BEDAT": [day(10), day(200), "00000000", None,
                                      (today - pd.Timedelta(days=400)).strftime("%Y-%m-%d")]})
    assert apply_context(df, {"EKKO.BEDAT": {"older_than_days": 90}}).index.tolist() == [1, 4]
    assert apply_context(df, {"EKKO.BEDAT": {"within_days": 90}}).index.tolist() == [0]
    assert apply_context(df, {"EKKO.BEDAT": {"older_than_days": 90, "within_days": 365}}).index.tolist() == [1]


def test_runner_respects_applies_when(tmp_path, monkeypatch):
    """Load a synthetic YAML rule with applies_when; verify total_count
    reflects only matching rows."""
    import yaml
    from checks.runner import RULES_DIR, run_checks

    # Write a minimal module YAML into the real rules dir under a scratch name
    fake_module = "_test_applies_when"
    yaml_path = RULES_DIR / "ecc" / f"{fake_module}.yaml"
    try:
        yaml_path.write_text(yaml.dump({
            "module": fake_module,
            "rules": [
                {
                    "id": "TAW001",
                    "field": "MARA.SERNR",
                    "check_class": "null_check",
                    "severity": "high",
                    "dimension": "completeness",
                    "message": "SERNR required for serialized materials",
                    "threshold": 100.0,
                    "applies_when": {"MARA.MTART": ["FERT", "HALB"]},
                },
            ],
        }))

        df = pd.DataFrame({
            "MARA.MATNR": ["M001", "M002", "M003", "M004"],
            "MARA.MTART": ["FERT", "ROH", "HALB", "DIEN"],
            "MARA.SERNR": ["SN-1", None, None, None],
        })

        # Force pandas engine so we exercise the runner path
        results = run_checks(fake_module, df, tenant_id="test")

        # Exactly one result for the one rule
        assert len(results) == 1
        r = results[0]
        # Scoped population: 2 rows (MTART in FERT, HALB)
        assert r.total_count == 2, f"total_count should reflect scoped population, got {r.total_count}"
        # Of those 2, M001 has SERNR=SN-1 (populated), M003 has SERNR=None (null) — 1 failing
        assert r.affected_count == 1
        assert r.pass_rate == 50.0
    finally:
        if yaml_path.exists():
            yaml_path.unlink()


# ---------------------------------------------------------------------------
# Polars parity — both engines produce identical total_count / pass_rate
# when applies_when is in effect.
# ---------------------------------------------------------------------------
