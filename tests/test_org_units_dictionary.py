"""Every table and field of sap/dictionaries/migration/org_units.yaml exists in the dictionary
(docs/phase2/W4-programme-spec.md section 6.2, 13 Spine)."""
import yaml

from tests._w4_dictionary import MIGRATION, fields

KINDS = {"company_code", "plant", "sales_org", "purchasing_org", "valuation_area", "controlling_area"}


def _load() -> dict:
    return yaml.safe_load((MIGRATION / "org_units.yaml").read_text())


def test_every_table_and_field_is_in_the_dictionary():
    units = _load()
    assert units
    for table, spec in units.items():
        f = fields(table)
        assert f is not None, f"{table} is not in sap/dictionaries/ecc6/tables"
        assert spec["field"] in f, f"{table}.{spec['field']} is not in the dictionary"


def test_every_kind_is_known_and_every_entry_complete():
    for table, spec in _load().items():
        assert set(spec) == {"field", "kind"}, table
        assert spec["kind"] in KINDS, (table, spec["kind"])
