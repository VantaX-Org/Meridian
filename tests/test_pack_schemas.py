"""Every shipped mapping pack, canonical model, target map and rule pack fits its JSON Schema (slice S8).

Schemas: sap/dictionaries/mapping_packs/schema/{pack,canonical,target}.schema.json and
checks/rules/schema/rule_pack.schema.json, checked by api/services/json_schema.py (jsonschema when installed, else
its own small validator). A failure names the file and the JSON path."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from api.services import json_schema as js
from api.services.migration import mapping_packs as mp
from checks.rule_files import parsed

ROOT = Path(__file__).resolve().parents[1]
PACKS = ROOT / "sap" / "dictionaries" / "mapping_packs"
MAPPING = [*((p, "canonical" if p.name.startswith("canonical_") else "pack") for p in sorted(PACKS.glob("*.yaml"))),
           *((p, "target") for p in sorted((PACKS / "targets").glob("*.yaml")))]
RULES = [p for p in sorted((ROOT / "checks" / "rules").glob("*/*.yaml")) if p.name != "column_map.yaml"]


def _id(p: Path) -> str:
    return str(p.relative_to(ROOT))


@pytest.mark.parametrize(("path", "kind"), MAPPING, ids=[_id(p) for p, _ in MAPPING])
def test_mapping_file_fits_its_schema(path: Path, kind: str) -> None:
    assert js.errors(yaml.safe_load(path.read_text()), kind) == []


@pytest.mark.parametrize("path", RULES, ids=[_id(p) for p in RULES])
def test_rule_pack_fits_its_schema(path: Path) -> None:
    assert js.errors(parsed(path), "rule_pack") == []


def test_schemas_are_draft_2020_12() -> None:
    for name in js.SCHEMAS:
        assert js.schema(name)["$schema"] == "https://json-schema.org/draft/2020-12/schema"


def test_the_generated_sf_pack_fits() -> None:
    assert js.errors(mp.sf_to_sf_pack(), "pack") == []


@pytest.mark.parametrize(("kind", "doc"), [
    ("pack", {**mp.shipped()["sf_to_sf"], "mapps": []}),
    ("target", {"target": "x", "version": 1, "entities": {}, "load_ordr": []}),
    ("canonical", {"model": "x", "version": 1, "tables": {}, "tabels": {}}),
    ("rule_pack", {"module": "x", "target_state": "S4HANA", "rules": [], "rulez": []}),
])
def test_an_unknown_top_level_key_fails_with_its_path(kind: str, doc: dict) -> None:
    bad = next(k for k in doc if k in ("mapps", "load_ordr", "tabels", "rulez"))
    errs = js.errors(doc, kind)
    assert errs and all(e.startswith("$") for e in errs) and any(f"'{bad}'" in e for e in errs), errs


def test_a_nested_error_names_its_path() -> None:
    doc = {"model": "x", "version": 1, "tables": {"t": {"description": "", "keys": [], "fields": {
        "f": {"type": "string", "description": "a, b", "oops": None}}}}}
    errs = js.errors(doc, "canonical")
    assert len(errs) == 1 and errs[0].startswith("$.tables.t.fields.f") and "'oops'" in errs[0], errs


def test_parse_rejects_a_pack_outside_the_schema() -> None:
    body = {**mp.shipped()["sf_to_sf"], "mapps": []}
    with pytest.raises(mp.PackError, match=r"\$\.mapps"):
        mp.parse(json.dumps(body))
    assert mp.parse(json.dumps(mp.shipped()["sf_to_sf"]))["pack"] == "sf_to_sf"
