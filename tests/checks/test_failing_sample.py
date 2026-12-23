"""checks.runner.failing_sample: the uniform sample behind the precision gate."""
import numpy as np
import pandas as pd

from checks.frames import TableFrames
from checks.runner import failing_sample, run_rule
from sap.ddic import get_dictionary

D = get_dictionary("s4hana")
RULE = {"id": "T1", "module": "accounts_payable", "check_class": "null_check", "field": "LFA1.LAND1",
        "severity": "high", "dimension": "completeness", "message": "Country is mandatory"}


def _frames(n: int, blank_every: int = 1, **extra) -> TableFrames:
    df = pd.DataFrame({"LFA1.LIFNR": [f"{i:08d}" for i in range(n)],
                       "LFA1.LAND1": ["" if i % blank_every == 0 else "ZA" for i in range(n)], **extra})
    return TableFrames({"LFA1": df}, D)


def test_sample_is_uniform_beyond_the_key_cap():
    n = 300_000
    s = failing_sample(RULE, _frames(n), None, 500, seed=7)
    pos = np.array([int(k.rsplit("=", 1)[1]) for k in s["keys"]])
    assert s["hits"] == n and len(pos) == 500 and not s["census"]
    assert (pos > 100_000).sum() > 250  # a first-100,000 sample would hold none
    assert abs(pos.mean() - n / 2) < n * 0.06


def test_same_seed_same_sample_and_another_seed_differs():
    f = _frames(5_000)
    a, b = failing_sample(RULE, f, None, 30, 1), failing_sample(RULE, f, None, 30, 1)
    assert a["keys"] == b["keys"] and a["values"] == b["values"]
    assert failing_sample(RULE, f, None, 30, 2)["keys"] != a["keys"]


def test_counts_match_run_rule_with_scope_and_population():
    n = 400
    rule = {**RULE, "applies_when": {"LFA1.KTOKK": ["KRED"]}}
    f = _frames(n, blank_every=3, **{"LFA1.KTOKK": ["KRED" if i % 2 == 0 else "LIEF" for i in range(n)],
                                       "LFA1.LOEVM": ["X" if i % 10 == 0 else "" for i in range(n)]})
    _, res = run_rule(rule, f)
    s = failing_sample(rule, f, None, 25, 3)
    assert (s["population"], s["hits"]) == (res.total_count, res.affected_count)
    assert 0 < s["population"] < n  # the scope and the deleted vendors left records out
    assert len(s["keys"]) == 25 and not s["census"]
    assert failing_sample(rule, f, None, 10_000, 3)["census"] is True


def test_sensitive_columns_are_masked():
    f = _frames(20, **{"LFA1.NAME1": [f"Person {i}" for i in range(20)]})
    rule = {**RULE, "field": "LFA1.NAME1", "check_class": "regex_check", "pattern": "^X$"}
    s = failing_sample(rule, f, None, 5, 1)
    assert s["evaluated"] and {v["LFA1.NAME1"] for v in s["values"]} == {"\u2022\u2022\u2022"}


def test_a_rule_that_cannot_run_reports_why():
    s = failing_sample({**RULE, "field": "LFA1.NOPE9"}, _frames(10), None, 5, 1)
    assert s["evaluated"] is False and s["reason"] and s["keys"] == []
