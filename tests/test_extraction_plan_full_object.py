"""A licensed object's master tables are extracted with every column, so a populated field no enabled rule
reads (and every field the identity-mapped S/4 load file carries) still reaches cleaning and the load file."""

from sap import extraction_plan as ep
from sap.ddic import get_dictionary


def test_object_master_tables_planned_with_every_ddic_field():
    d = get_dictionary("ecc6")
    plan = ep.plan_modules(["material_master", "sd_customer_master"], d)
    for t in ("MARA", "MARC", "MARD", "MBEW", "MVKE", "MLAN", "MAKT", "MARM", "MEAN", "MLGN", "MLGT",
              "KNA1", "KNB1", "KNVV", "KNVP", "KNVI", "KNVK", "ADRC"):
        missing = set(d.table(t).fields) - set(plan[t].columns()) - plan[t].object_fields
        assert not missing, f"{t} drops {sorted(missing)[:10]}"
    # transactional reads stay narrow and windowed
    assert len(plan["VBAK"].fields) < len(d.table("VBAK").fields)


def test_wide_read_capped_by_sap_row_count():
    """MARC with all 239 fields at 18.5M rows was OOM-killed at 64 GiB: over the cell budget only the
    planned columns are read, and the coverage counts the ones left out."""
    d = get_dictionary("ecc6")
    p = ep.plan_modules(["material_master"], d)["MARC"]
    t = d.table("MARC")
    cols = [c for c in p.columns() if c in t.fields]
    every, left = ep.wide_columns(cols, p.object_fields, t, 300_000)
    assert left == 0 and set(every) == set(t.fields) and every[:len(cols)] == cols
    narrow, left = ep.wide_columns(cols, p.object_fields, t, 18_467_790)
    assert narrow == cols and left == len(set(t.fields) - set(cols)) > 0
    assert ep.wide_columns(cols, p.object_fields, t, None)[1] == 0  # filtered read: no SAP count


def test_target_design_reads_only_its_fields():
    """Once a target workbook marks fields on the object's tables, MARA/MARC read the workbook fields plus
    rule-planned fields and keys, not every DDIC column."""
    import copy
    from dataclasses import replace
    d = copy.deepcopy(get_dictionary("ecc6"))
    mara = d.tables["MARA"]
    mara.fields["MTART"] = replace(mara.fields["MTART"], provenance="workbook")
    plan = ep.plan_modules(["material_master"], d)
    assert not plan["MARA"].object_fields and not plan["MARC"].object_fields
    assert "MTART" in plan["MARA"].columns()
    assert len(plan["MARA"].columns()) < len(mara.fields)
    # customer has no target design here: still every column
    assert ep.plan_modules(["sd_customer_master"], d)["KNA1"].object_fields


def test_wide_read_skips_empty_columns():
    """Object columns that hold no data are not read; a failed probe still reads the column."""
    import pandas as pd

    from sap.extraction_plan import column_has_data, initial_literal, wide_columns

    class F:
        def __init__(self, name, type_, length=4):
            self.name, self.type, self.length = name, type_, length

    class T:
        fields = {n: F(n, "CHAR") for n in ("MATNR", "FULL", "EMPTY", "BROKEN")}

    def read(table, fields, where=None, max_rows=0):
        name = fields[0]
        if name == "BROKEN":
            raise RuntimeError("probe rejected")
        return pd.DataFrame({name: ["x"]} if name == "FULL" else {name: []})

    probe = lambda f: column_has_data(read, "MARC", T.fields[f])  # noqa: E731
    cols, left_out = wide_columns(["MATNR"], {"FULL", "EMPTY", "BROKEN"}, T, 1000, has_data=probe)
    assert cols == ["MATNR", "BROKEN", "FULL"] and left_out == 1
    assert initial_literal(F("X", "NUMC", 3)) == "'000'"
    assert initial_literal(F("X", "QUAN")) == "0"
    assert initial_literal(F("X", "CHAR")) == "' '"
