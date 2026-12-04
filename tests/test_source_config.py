"""Source configuration: customer fields come only from the dictionary, with meaning, fill and usage by group."""

import pandas as pd

from checks.source_config import field_meanings
from sap.ddic import get_dictionary

ECC = get_dictionary("ecc6")


def _live():
    kna1 = ECC.table("KNA1")
    fields = [{"name": f.name, "key": f.key, "type": f.type, "length": f.length} for f in kna1.fields.values()]
    fields.append({"name": "ZZTIER", "key": False, "type": "CHAR", "length": 2, "domain": "ZTIER",
                   "description": "Customer tier", "has_fixed_values": True})
    return ECC.overlay({"KNA1": {"fields": fields}}, {"ZTIER": {"fixed_values": [{"low": "A1", "text": "Gold"}]}})


def test_bundle_has_no_invented_custom_fields():
    out = field_meanings(["KNA1", "MARA", "NOPE"], ECC)
    assert out["fields"] == []  # MARA.ZEINR, SAP's own, is not a customer field
    assert out["absent_tables"] == ["NOPE"]


def test_live_custom_field_meaning_and_usage():
    frame = pd.DataFrame({"KUNNR": ["1", "2", "3", "4"], "KTOKD": ["Z001", "Z001", "Z002", "Z002"],
                          "ZZTIER": ["A1", "A1", "", None], "ZZGHOST": ["x"] * 4})
    out = field_meanings(["KNA1"], _live(), {"KNA1": frame})
    (f,) = out["fields"]
    assert (f["field"], f["label"], f["provenance"], f["values"]) == ("ZZTIER", "Customer tier", "live", {"A1": "Gold"})
    assert (f["filled"], f["fill_rate"], f["distinct"]) == (2, 0.5, 1)
    assert f["used_by"]["KTOKD"] == {"Z001": 2}
    assert out["undeclared_columns"] == {"KNA1": ["ZZGHOST"]}  # extracted but not in the dictionary: reported


def test_field_status_from_material_selection():
    out = field_meanings(["KNA1"], _live(), material_status={"KNA1.ZZTIER": {"FERT|M": "required"}})
    assert out["fields"][0]["field_status"] == {"MARA.MTART|MBRSH": {"FERT|M": "required"}}
    assert out["fields"][0]["extracted"] is False
