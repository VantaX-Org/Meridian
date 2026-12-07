"""Extension deltas view: the service evaluates the module's extension_delta rules on a run's frames."""
import pandas as pd

from api.services import extensions
from checks.frames import TableFrames
from sap.ddic import get_dictionary

DDIC = get_dictionary("ecc6")


def frame(table: str, **cols: list) -> pd.DataFrame:
    return pd.DataFrame({f"{table}.{k}": v for k, v in cols.items()})


def material_frames() -> TableFrames:
    # M1 is batch managed in plants 1000 and 2000 but not in 3000; M2 agrees everywhere.
    marc = frame("MARC", MATNR=["M1", "M1", "M1", "M2", "M2"], WERKS=["1000", "2000", "3000", "1000", "2000"],
                 XCHPF=["X", "X", "", "X", "X"], LVORM=[""] * 5)
    t001w = frame("T001W", WERKS=["1000", "2000", "3000"], NAME1=["Isando", "Durban", "Cape Town"],
                  BWKEY=["1000", "2000", "3000"], LAND1=["ZA"] * 3)
    makt = frame("MAKT", MATNR=["M1"], SPRAS=["E"], MAKTX=["Filter element"])
    return TableFrames({"MARC": marc, "T001W": t001w, "MAKT": makt}, DDIC)


def test_delta_rules_are_the_extension_delta_rules_of_each_module():
    assert len(extensions.delta_rules("material_master")) == 10
    assert len(extensions.delta_rules("sd_customer_master")) == 11


def test_summary_counts_the_outlier_plant_and_the_record():
    out = extensions.build(material_frames(), "material_master")
    xchpf = next(s for s in out["summary"] if s["field"] == "MARC.XCHPF")
    assert xchpf["evaluated"] and xchpf["records_compared"] == 2
    assert (xchpf["records_with_delta"], xchpf["extensions_flagged"]) == (1, 1)
    assert out["summary"][0]["field"] == "MARC.XCHPF"  # most flagged first
    assert out["records"] == [{"record": "M1", "record_text": "Filter element", "fields_with_delta": 1,
                               "fields": ["MARC.XCHPF"], "extensions_flagged": 1}]
    # rules whose tables the run did not extract are reported, not guessed
    mbew = next(s for s in out["summary"] if s["field"].startswith("MBEW."))
    assert mbew["evaluated"] is False


def test_record_matrix_marks_the_outlier_with_majority_and_plant_names():
    out = extensions.build(material_frames(), "material_master", record="M1")
    [m] = out["record"]["matrices"]
    assert m["table"] == "MARC" and m["org_keys"] == ["WERKS"]
    assert [u["id"] for u in m["org_units"]] == ["1000", "2000", "3000"]
    assert m["org_units"][2]["parts"][0] == {"field": "WERKS", "value": "3000", "text": "Cape Town",
                                              "text_source": "T001W.NAME1"}
    [f] = m["fields"]
    assert f["field"] == "MARC.XCHPF" and f["majority"] == "X"
    assert f["cells"]["3000"]["outlier"] is True and f["cells"]["1000"]["outlier"] is False


def test_record_without_delta_has_no_matrix():
    out = extensions.build(material_frames(), "material_master", record="M2")
    assert out["record"]["matrices"] == []


def test_customer_sales_area_names_its_company_code():
    knvv = frame("KNVV", KUNNR=["C1"] * 3, VKORG=["1000", "2000", "3000"], VTWEG=["10"] * 3, SPART=["00"] * 3,
                 KTGRD=["01", "01", "02"], LOEVM=[""] * 3)
    tvko = frame("TVKO", VKORG=["1000", "2000", "3000"], BUKRS=["ZA01", "ZA01", "NA01"], WAERS=["ZAR"] * 3)
    t001 = frame("T001", BUKRS=["ZA01", "NA01"], BUTXT=["Komatsu South Africa", "Komatsu Namibia"])
    tf = TableFrames({"KNVV": knvv, "TVKO": tvko, "T001": t001}, DDIC)
    out = extensions.build(tf, "sd_customer_master", record="C1")
    ktgrd = next(s for s in out["summary"] if s["field"] == "KNVV.KTGRD")
    assert ktgrd["extensions_flagged"] == 1
    [m] = out["record"]["matrices"]
    unit = next(u for u in m["org_units"] if u["id"].startswith("3000"))
    assert unit["parts"][0]["text"] == "Komatsu Namibia"
    assert unit["parts"][0]["text_source"] == "TVKO.BUKRS > T001.BUTXT"
