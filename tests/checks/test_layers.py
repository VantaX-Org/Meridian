"""Organisational layers in the check engine (docs/phase2/W5-scale-aletheia-spec.md section 8.3).

The two small changes to lane A's files (checks/overrides.py, checks/runner.py) live in docs/phase2/w5-lane-c-engine.patch.
These tests apply that patch to the spine's copies of the two files in a temporary directory and run the patched code, so
they hold whatever state lane A's files are in; the layer logic itself is checks/layers.py."""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest

from checks import layers
from checks.frames import TableFrames
from sap.ddic import get_dictionary

ROOT = Path(__file__).resolve().parents[2]
SPINE = "8d7285dce"
D = get_dictionary("s4hana")


@pytest.fixture(scope="module")
def patched(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("patched")
    (tmp / "checks").mkdir()
    for f in ("overrides", "runner"):
        got = subprocess.run(["git", "show", f"{SPINE}:checks/{f}.py"], cwd=ROOT, capture_output=True, text=True)
        if got.returncode:
            pytest.skip("the spine commit is not in this clone")
        (tmp / "checks" / f"{f}.py").write_text(got.stdout)
    ap = subprocess.run(["git", "apply", "-p1", str(ROOT / "docs/phase2/w5-lane-c-engine.patch")], cwd=tmp, capture_output=True, text=True)
    assert ap.returncode == 0, ap.stderr
    mods = {}
    for f in ("overrides", "runner"):
        spec = importlib.util.spec_from_file_location(f"w5_patched_{f}", tmp / "checks" / f"{f}.py")
        m = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = m
        spec.loader.exec_module(m)
        mods[f] = m
    return type("P", (), mods)


# LFB1: company code 1000 (ZA) 2 vendors, 2000 (DE) 1, 3000 (US) 3; AKONT blank on 1000/2000 vendors 2 and on 3000 vendor 1
def frames():
    rows = [("V1", "1000", "140000"), ("V2", "1000", ""), ("V3", "2000", ""), ("V4", "3000", ""), ("V5", "3000", "140000"),
            ("V6", "3000", "140000")]
    df = pd.DataFrame({"LFB1.LIFNR": [r[0] for r in rows], "LFB1.BUKRS": [r[1] for r in rows], "LFB1.AKONT": [r[2] for r in rows]})
    return TableFrames({"LFB1": df}, D, module="vendor_master")


RULE = {"id": "T1", "field": "LFB1.AKONT", "check_class": "null_check", "severity": "medium", "dimension": "completeness",
        "message": "Reconciliation account is required"}


def entry(layer, kind, values, action, **more):
    return {"layer": layer, "kind": kind, "field": "LFB1.BUKRS", "values": values, "action": action, "severity": None,
            "body": None, **more}


def run(patched, rule, entries=None, fr=None):
    r = {**rule, **({"_layers": entries} if entries is not None else {})}
    return patched.runner.run_rule(r, fr or frames(), {})


def test_country_overrides_region_overrides_global(patched):
    emea = entry("EMEA", "region", ["1000", "2000"], "severity", severity="high")
    za = entry("ZA", "country", ["1000"], "severity", severity="critical")
    rule, res = run(patched, RULE, [emea, za])
    by = {x["layer"]: x for x in res.details["layers"]}
    assert {k: (v["total"], v["affected"]) for k, v in by.items()} == {"global": (3, 1), "EMEA": (1, 1), "ZA": (2, 1)}
    assert (by["ZA"]["severity"], by["EMEA"]["severity"]) == ("critical", "high")  # the record's own, most specific entry
    assert "severity" not in by["global"] and res.severity == "medium"  # the merged result keeps the base severity
    assert rule["_layers"] == [emea, za]


def test_merged_result_keeps_the_rule_id_and_exact_counts(patched):
    entries = [entry("EMEA", "region", ["1000", "2000"], "severity", severity="high")]
    _, merged = run(patched, RULE, entries)
    _, plain = run(patched, RULE)
    assert merged.check_id == "T1" and (merged.total_count, merged.affected_count) == (plain.total_count, plain.affected_count) == (6, 3)
    assert merged.pass_rate == plain.pass_rate and merged.passed is False
    assert sum(x["total"] for x in merged.details["layers"]) == merged.total_count
    assert sorted(merged.failing_record_keys) == sorted(plain.failing_record_keys)
    n = len(merged.failing_record_keys)
    assert len(merged.failing_record_values) == n and len(merged._input_digests) == n  # still parallel to the keys
    assert dict(zip(merged.failing_record_keys, merged.failing_record_values)) == dict(zip(plain.failing_record_keys, plain.failing_record_values))


def test_disabled_layer_leaves_the_population(patched):
    entries = [entry("EMEA", "region", ["1000", "2000"], "body", body={"message": "EMEA: a reconciliation account is required"}),
               entry("ZA", "country", ["1000"], "disable")]
    _, res = run(patched, RULE, entries)
    # ZA's two records are not judged at all, and not by EMEA's entry either although ZA sits in EMEA; DE is judged by it
    assert res.details["layer_excluded"] == {"ZA": 2}
    by = {x["layer"]: (x["total"], x["affected"]) for x in res.details["layers"]}
    assert by == {"global": (3, 1), "EMEA": (1, 1)} and (res.total_count, res.affected_count) == (4, 2)
    assert not any("V1" in k or "V2" in k for k in res.failing_record_keys)


def test_rule_without_org_field_refuses_layer_entries():
    assert layers.org_field(list(D.table("MARA").fields), "MARA") is None
    assert layers.org_field(list(D.table("LFB1").fields), "LFB1") == "LFB1.BUKRS"
    assert layers.org_field(["MARC.WERKS", "MARC.MATNR"], "MARC") == "MARC.WERKS"
    assert layers.org_field(["LAND1", "NAME1"], "LFA1") == "LFA1.LAND1"
    assert layers.rule_org_field({"field": "MARA.MATKL", "check_class": "null_check"}, D) is None
    assert layers.rule_org_field(RULE, D) == "LFB1.BUKRS"


def test_unresolved_layer_is_reported_not_applied():
    assert layers.resolve_values("LFB1.BUKRS", "country", "ZA", [], {}) is None  # no T001 anywhere
    cfg = {"T001": [{"BUKRS": "1000", "LAND1": "ZA"}, {"BUKRS": "2000", "LAND1": "DE"}, {"BUKRS": "3000", "LAND1": "US"}],
           "T001W": [{"WERKS": "P100", "LAND1": "DE"}]}
    assert layers.resolve_values("LFB1.BUKRS", "region", "EMEA", ["ZA", "DE"], cfg) == ["1000", "2000"]
    assert layers.resolve_values("MARC.WERKS", "country", "DE", [], cfg) == ["P100"]
    assert layers.resolve_values("LFA1.LAND1", "country", "ZA", [], {}) == ["ZA"]  # LAND1 needs no table


class _Empty:
    def fetchall(self):
        return []


class _Session:
    def execute(self, *_a, **_k):
        return _Empty()

    def rollback(self):
        pass


def test_flag_off_means_no_layers(patched, monkeypatch):
    from api.config import settings

    called = []
    monkeypatch.setattr(layers, "load_for_overrides", lambda s, t=None: called.append(1) or ({"T1": [entry("ZA", "country", ["1000"], "disable")]}, ["XX"]))
    monkeypatch.setattr(settings, "rule_layers", False)
    assert patched.overrides.load_overrides(_Session()) == {} and not called
    monkeypatch.setattr(settings, "rule_layers", True)
    out = patched.overrides.load_overrides(_Session())
    assert out["T1"]["layers"][0]["layer"] == "ZA" and out[layers.UNRESOLVED_KEY] == {"codes": ["XX"]}
    kept = patched.overrides.apply([RULE], out)
    assert kept[0]["_layers"] == out["T1"]["layers"]
    # a layer entry alone never switches on a rule that ships disabled
    assert patched.overrides.apply([{**RULE, "enabled": False}], {"T1": {"layers": out["T1"]["layers"]}}) == []
    # and with the flag off the rule runs as it always did
    monkeypatch.setattr(settings, "rule_layers", False)
    assert "_layers" not in patched.overrides.apply([RULE], patched.overrides.load_overrides(_Session()))[0]


def test_layers_are_part_of_the_rule_hash(patched):
    plain, layered = patched.runner.logic_hash(RULE), patched.runner.logic_hash({**RULE, "_layers": [entry("ZA", "country", ["1000"], "disable")]})
    assert plain != layered and plain == patched.runner.logic_hash({**RULE, "_as_of": "x"})  # other _ keys still do not count


def test_a_condition_with_operators_on_the_org_field_is_left_unlayered():
    rule = {**RULE, "applies_when": {"LFB1.BUKRS": {"not_in": ["9999"]}}}
    assert layers.variants(rule, [entry("ZA", "country", ["1000"], "disable")], {}) == [rule]


def test_the_patch_is_small():
    lines = (ROOT / "docs/phase2/w5-lane-c-engine.patch").read_text().splitlines()
    assert sum(1 for x in lines if x.startswith("+") and not x.startswith("+++")) < 30
