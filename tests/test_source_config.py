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



# .INCLUDE/.APPEND structures: from the live DDIC, reported absent for the bundle

class _Conn:
    """DDIF_FIELDINFO_GET + DD02L as a connected system answers them."""

    def call(self, fm, **kw):
        assert fm == "DDIF_FIELDINFO_GET"
        return {"DFIES_TAB": [
            {"FIELDNAME": "KUNNR", "POSITION": 2, "KEYFLAG": "X", "DATATYPE": "CHAR", "LENG": 10},
            {"FIELDNAME": ".APPEND", "POSITION": 3, "PRECFIELD": "ZAKNA1"},
            {"FIELDNAME": "ZZTIER", "POSITION": 4, "DATATYPE": "CHAR", "LENG": 2, "PRECFIELD": "ZAKNA1",
             "FIELDTEXT": "Customer tier"},
        ]}

    def read_table_full(self, table, fields, keys, where="", max_rows=0):
        if table == "DD02L" and "ZAKNA1" in where:
            return pd.DataFrame({"TABNAME": ["ZAKNA1"], "TABCLASS": ["APPEND"]})
        return pd.DataFrame()


def test_live_ddic_names_the_append_structure():
    from sap.ddic_reader import read_tables
    tables, status = read_tables(_Conn(), ["KNA1"])
    assert tables["KNA1"]["includes"] == [{"name": "ZAKNA1", "row": ".APPEND", "tabclass": "APPEND"}]
    assert [f["name"] for f in tables["KNA1"]["fields"]] == ["KUNNR", "ZZTIER"]  # the .APPEND row is not a field
    live = ECC.overlay(tables)
    out = field_meanings(["KNA1"], live)
    (f,) = out["fields"]
    # dirty: the customer field sits in append ZAKNA1, with the DDIC as basis
    assert (f["field"], f["include"], f["include_basis"]) == ("ZZTIER", "ZAKNA1", "DDIF_FIELDINFO_GET DFIES-PRECFIELD")
    assert out["structures"]["KNA1"] == [{"name": "ZAKNA1", "row": ".APPEND", "tabclass": "APPEND"}]


def test_live_field_of_the_table_itself_has_no_include():
    out = field_meanings(["KNA1"], _live())
    # clean: live field without PRECFIELD is the table's own, said so, never guessed from a ZZ name
    assert (out["fields"][0]["include"], out["fields"][0]["include_basis"]) == (None, "live DDIC: field of the table itself")


def test_bundle_reports_structures_absent():
    from checks.source_config import _NO_INCLUDE_ROWS, _include
    out = field_meanings(["KNA1"], ECC)
    assert out["structures"] == {"KNA1": _NO_INCLUDE_ROWS} and _NO_INCLUDE_ROWS.startswith("absent:")
    assert _include(ECC.table("KNA1").fields["KUNNR"]) == {"include": None, "include_basis": _NO_INCLUDE_ROWS}
