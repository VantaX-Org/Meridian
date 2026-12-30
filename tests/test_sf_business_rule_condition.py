"""EC1339: a SuccessFactors business rule If that compares an HRIS model field node, not its .Value, to Null or a
literal. The node is never Null, so a derive-if-empty rule written that way never fires. Synthetic fixtures."""
import pandas as pd
import yaml

from checks.frames import TableFrames
from checks.runner import run_rule
from sap.ddic import get_dictionary

RULE = next(r for r in yaml.safe_load(open("checks/rules/successfactors/employee_central.yaml"))["rules"]
            if r["id"] == "EC1339")

ROWS = [  # (left, operator, right, flagged)
    ("Job Information Model.Job Title", "is equal to", "Null", True),  # the node: never Null
    ("Employment Details Model.Seniority Start Date", "is not equal to", "Null", True),
    ("Job Information Model.Department.Value", "is equal to", "Null", False),  # the value: correct
    ("Job Information Model.Job Classification.Value.Job Title.Default Value", "is equal to", "Null", False),
    ("Job Information Model.Pay Grade", "is not equal to", "Job Information Model.Pay Grade.Previous Value", False),
    ("Context.Is Mass Changes", "is equal to", "Yes", False),  # not an HRIS model field
]


def test_flags_only_a_model_field_node_compared_to_null_or_a_literal():
    df = pd.DataFrame({"SF_RULE_CONDITION.RULE_ID": [f"R{i}" for i in range(len(ROWS))],
                       "SF_RULE_CONDITION.LINE": ["1"] * len(ROWS),
                       "SF_RULE_CONDITION.LEFT_OPERAND": [r[0] for r in ROWS],
                       "SF_RULE_CONDITION.OPERATOR": [r[1] for r in ROWS],
                       "SF_RULE_CONDITION.RIGHT_OPERAND": [r[2] for r in ROWS]})
    frames = TableFrames({"SF_RULE_CONDITION": df}, get_dictionary("s4hana"), module="employee_central")
    _, res = run_rule(dict(RULE), frames, {})
    assert res is not None and not res.error, res and res.error
    assert (res.affected_count, res.total_count) == (sum(r[3] for r in ROWS), len(ROWS))
    assert RULE["severity"] == "high" and RULE["fix_map"]["__other__"] == "Compare <Field>.Value, not <Field>."
