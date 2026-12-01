"""A licensed object's master tables are extracted with every column, so a populated field no enabled rule
reads (and every field the identity-mapped S/4 load file carries) still reaches cleaning and the load file."""

from sap import extraction_plan as ep
from sap.ddic import get_dictionary


def test_object_master_tables_planned_with_every_ddic_field():
    d = get_dictionary("ecc6")
    plan = ep.plan_modules(["material_master", "sd_customer_master"], d)
    for t in ("MARA", "MARC", "MARD", "MBEW", "MVKE", "MLAN", "MAKT", "MARM", "MEAN", "MLGN", "MLGT",
              "KNA1", "KNB1", "KNVV", "KNVP", "KNVI", "KNVK", "ADRC"):
        missing = set(d.table(t).fields) - set(plan[t].columns())
        assert not missing, f"{t} drops {sorted(missing)[:10]}"
    # transactional reads stay narrow and windowed
    assert len(plan["VBAK"].fields) < len(d.table("VBAK").fields)
