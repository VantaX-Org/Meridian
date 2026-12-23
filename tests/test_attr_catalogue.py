"""The attribute catalogue files cite only tables and fields that exist in sap/dictionaries (W5 spec section 6.1;
STXH and STXL are absent from the dictionary and must stay uncited). Spine test; lane B adds its own to
tests/test_attr_sources.py."""
import json
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
TABLES = ROOT / "sap/dictionaries/ecc6/tables"
ABSENT = ("STXH", "STXL", "KSML", "CABNT", "CAWNT")


def _fields(table: str) -> set[str]:
    return {f["name"] for f in json.loads((TABLES / f"{table}.json").read_text())["fields"]}


def _cited() -> list[tuple[str, str]]:
    src = yaml.safe_load((ROOT / "sap/attr_sources.yaml").read_text())["modules"]["material_master"]
    tgt = yaml.safe_load((ROOT / "sap/attr_targets.yaml").read_text())
    out = [(src["object_table"], f) for f in src["object_key"]]
    for s in src["sources"]:
        if s["kind"] != "field":
            continue
        out += [(s["table"], f) for f in ([s["field"]] if "field" in s else s["fields"])]
        out += [(s["table"], f) for f in s.get("key", []) + ([s["language_field"]] if "language_field" in s else [])]
    for t, fs in src["classification"].items():
        out += [(t, f) for f in fs]
    for f in tgt["fields"]:
        out += [(f["table"], f["field"])] + ([(f["table"], f["unit_field"])] if "unit_field" in f else [])
    return out


def test_every_cited_field_is_in_the_dictionary():
    missing = [f"{t}.{f}" for t, f in _cited() if not (TABLES / f"{t}.json").exists() or f not in _fields(t)]
    assert not missing, missing


def test_absent_text_tables_are_not_cited():
    text = "".join((ROOT / f"sap/{n}.yaml").read_text() for n in ("attr_sources", "attr_targets", "attr_units"))
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    assert not [t for t in ABSENT if re.search(rf"\b{t}\b", code)]
    assert all(not (TABLES / f"{t}.json").exists() for t in ("STXH", "STXL")), "dictionary now has them: revisit decision 5"


def test_units_are_one_dimension_each_with_a_base():
    u = yaml.safe_load((ROOT / "sap/attr_units.yaml").read_text())["dimensions"]
    for name, d in u.items():
        codes = [x["code"] for x in d["units"]]
        assert len(codes) == len(set(codes)), name
        if name != "temperature":
            assert d["base"] in codes and all(x["factor"] for x in d["units"]), name
            assert [x["factor"] for x in d["units"] if x["code"] == d["base"]] == [1]
    tokens = [t for d in u.values() for x in d["units"] for t in x["tokens"]]
    # a token in two dimensions would be ambiguous: "m" is length, "mw" power; none may repeat
    assert len(tokens) == len(set(tokens)), sorted(t for t in set(tokens) if tokens.count(t) > 1)
