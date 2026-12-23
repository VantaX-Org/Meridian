"""Pure logic of the field usage map: the five states and the field lineage hook."""
from __future__ import annotations

import pytest

from api.services import field_lineage as fl
from api.services import field_usage as fu
from sap.ddic import dictionary_for_system

D = dictionary_for_system("ecc")


@pytest.mark.parametrize("writes,read,filled,cd,want", [
    (5, True, 9, True, "used"),
    (5, False, 9, True, "written_not_read"),
    (0, True, 9, True, "used"),  # filled and read by a step or a rule
    (0, False, 9, True, "filled_never_changed"),
    (0, False, 0, True, "unused"),
    (0, False, None, True, "unknown"),  # no fill data
    (0, False, 9, False, "unknown"),  # change documents do not cover the table
    (5, False, None, True, "written_not_read"),
])
def test_states(writes, read, filled, cd, want):
    assert fu.state_of(writes, read, filled, cd) == want


def test_field_lineage_carries_usage_only_when_given():
    plain = fl.field_lineage("sd_customer_master", "ecc", D, {})
    assert all("usage" not in f for t in plain["tables"] for f in t["fields"])
    usage = {"KNA1.LAND1": {"state": "used", "write_events": 4, "write_steps": 1, "read_steps": 2, "last_write_at": None,
                            "fill_rate": 0.99, "excluded": False}}
    out = fl.field_lineage("sd_customer_master", "ecc", D, {}, usage=usage)
    rows = {f"{t['table']}.{f['field']}": f for t in out["tables"] for f in t["fields"]}
    assert rows["KNA1.LAND1"]["usage"]["state"] == "used" and rows["KNA1.NAME1"]["usage"] is None
    assert [{k: v for k, v in f.items() if k != "usage"} for t in out["tables"] for f in t["fields"]] == \
        [f for t in plain["tables"] for f in t["fields"]]
