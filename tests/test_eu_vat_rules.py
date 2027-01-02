"""BKT286/BKT287: EU VAT check digit on vendor and customer VAT numbers, scoped to the countries
whose check-digit rule eu_vat implements. VAT values are published python-stdnum examples."""
import pandas as pd
import yaml

from checks.frames import TableFrames
from checks.runner import run_rule
from checks.types.format_check import EU_VAT_CHECKSUM_COUNTRIES
from sap.ddic import get_dictionary

DDIC = get_dictionary("ecc6")
RULES = {r["id"]: r for r in yaml.safe_load(open("checks/rules/ecc/banking_tax.yaml"))["rules"]}


def fire(rid: str, table: str, df: pd.DataFrame) -> tuple[int, int]:
    _, res = run_rule(dict(RULES[rid]), TableFrames({table: df}, DDIC, module="banking_tax"), None)
    assert res is not None and not res.error, res
    return res.affected_count, res.total_count


def test_scope_matches_the_validator():
    land = {"EL" if c == "GR" else c for c in RULES["BKT286"]["applies_when"]["LFA1.LAND1"]}
    assert land == set(EU_VAT_CHECKSUM_COUNTRIES)
    assert RULES["BKT287"]["applies_when"]["KNA1.LAND1"] == RULES["BKT286"]["applies_when"]["LFA1.LAND1"]


def test_vendor_vat_check_digit():
    df = pd.DataFrame({"LFA1.LIFNR": ["1", "2", "3", "4", "5"], "LFA1.LAND1": ["AT", "AT", "IT", "CH", "AT"],
                       "LFA1.STCEG": ["ATU13585627", "ATU13585628", "IT00743110157", "CHE123", ""]})
    assert fire("BKT286", "LFA1", df) == (1, 3)   # CH out of scope, blank not counted


def test_vendor_vat_check_digit_new_states():
    df = pd.DataFrame({"LFA1.LIFNR": ["1", "2", "3"], "LFA1.LAND1": ["ES", "BG", "IE"],
                       "LFA1.STCEG": ["ESB64717838", "BG175074751", "IE6433435OA"]})
    assert fire("BKT286", "LFA1", df) == (1, 3)


def test_customer_vat_check_digit():
    df = pd.DataFrame({"KNA1.KUNNR": ["1", "2", "3"], "KNA1.LAND1": ["GR", "NL", "FR"],
                       "KNA1.STCEG": ["EL094259216", "NL004495446B01", "FR40303265045"]})
    assert fire("BKT287", "KNA1", df) == (1, 3)
