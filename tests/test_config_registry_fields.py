"""Every field the wave 2 spine added to the configuration registries exists in the SAP dictionary (never invent a
field: docs/phase2/W2-semantic-spec.md section 10)."""
import json
from pathlib import Path

from sap.extraction_registry import ECC_EXTRACTIONS
from sap.spro_tables import SPRO_REGISTRY

TABLES = Path(__file__).resolve().parents[1] / "sap/dictionaries/ecc6/tables"
WAVE2 = {
    "NRIV": {"OBJECT", "SUBOBJECT", "NRRANGENR", "TOYEAR", "FROMNUMBER", "TONUMBER", "NRLEVEL", "EXTERNIND"},
    "T134": {"NUMKI", "NUMKE", "ENVOP"},
    "T077D": {"NUMKR"},
    "T077K": {"KTOKK", "NUMKR"},
    "TB001": {"NRRNG"},
    "T006": {"ZAEHL", "NENNR", "EXP10", "ADDKO", "ISOCODE", "PRIMARY", "ANDEC"},
    "T006A": {"MSEH6", "MSEHT"},
}


def _dictionary(table: str) -> set[str]:
    return {f["name"] for f in json.loads((TABLES / f"{table}.json").read_text())["fields"]}


def _registered() -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for targets in ECC_EXTRACTIONS.values():
        for t in targets:
            out.setdefault(t.source, set()).update(t.fields)
    for entries in SPRO_REGISTRY.values():
        for e in entries:
            out.setdefault(e["table"], set()).update(e["fields"])
    return out


def test_every_registered_wave2_field_is_in_the_dictionary():
    reg = _registered()
    for table, fields in WAVE2.items():
        assert table in reg, f"{table} is not registered"
        assert fields <= reg[table], (table, fields - reg[table])
        assert fields <= _dictionary(table), (table, fields - _dictionary(table))


def test_nriv_is_read_only_for_the_four_key_objects():
    nriv = [t for ts in ECC_EXTRACTIONS.values() for t in ts if t.source == "NRIV"]
    assert nriv and all(t.is_config for t in nriv)
    for t in nriv:
        for obj in ("MATERIALNR", "DEBITOR", "KREDITOR", "BU_PARTNER"):
            assert f"OBJECT = '{obj}'" in t.filter
