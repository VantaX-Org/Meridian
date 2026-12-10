import pandas as pd
import pyarrow as pa

from checks.types.exists_check import ExistsCheck


def test_numc_initial_value_is_not_a_reference():
    rule = {"id": "T", "field": "KNVP.PARNR", "check_class": "exists_check", "target_table": "KNVK",
            "target_fields": ["PARNR"], "_target_values": pa.array(["0000000012"], pa.large_string())}
    df = pd.DataFrame({"KNVP.PARNR": ["0000000000", "0000000012", "0000000099"]})
    ev = ExistsCheck(rule).evaluate(df)
    assert ev.population.tolist() == [False, True, True]
    assert ev.failing.tolist() == [False, False, True]
