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
