"""Every org key the extraction reads brings the customizing tables that map it to its company code."""

from sap import extraction_plan as ep
from sap.ddic import get_dictionary


def test_material_and_customer_plans_carry_company_code_hierarchy():
    plan = ep.plan_modules(["material_master", "sd_customer_master"], get_dictionary("ecc6"))
    assert {"BWKEY", "WERKS"} <= plan["T001W"].fields
    assert {"BWKEY", "BUKRS"} <= plan["T001K"].fields
    assert {"BUKRS", "BUTXT"} <= plan["T001"].fields
    assert {"VKORG", "BUKRS"} <= plan["TVKO"].fields
    assert "BUKRS" in plan["KNB1"].fields
