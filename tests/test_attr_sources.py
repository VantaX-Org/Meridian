"""Lane B: what attribute extraction reads is in the dictionary AND extracted by the registry (W5 spec 6.1, 6.2)."""
import json
import re
from pathlib import Path

import yaml

from api.services import attr_extraction as svc
from sap.extraction_registry import get_extraction_targets

ROOT = Path(__file__).resolve().parents[1]
TABLES = ROOT / "sap/dictionaries/ecc6/tables"


def _fields(table: str) -> set[str]:
    return {f["name"] for f in json.loads((TABLES / f"{table}.json").read_text())["fields"]}


def _registry() -> dict[str, set[str]]:
    return {t.source: set(t.fields) for t in get_extraction_targets("ecc", "material_master")}


def test_every_cited_field_is_in_the_dictionary():
    src = yaml.safe_load((ROOT / "sap/attr_sources.yaml").read_text())["modules"]["material_master"]
    tgt = yaml.safe_load((ROOT / "sap/attr_targets.yaml").read_text())
    cited = [(src["object_table"], f) for f in src["object_key"]]
    for s in src["sources"]:
        if s["kind"] == "field":
            cited += [(s["table"], f) for f in ([s["field"]] if "field" in s else s["fields"]) + s.get("key", [])]
            cited += [(s["table"], s["language_field"])] if "language_field" in s else []
    cited += [(t, f) for t, fs in src["classification"].items() for f in fs]
    for f in tgt["fields"]:
        cited += [(f["table"], f["field"])] + ([(f["table"], f["unit_field"])] if "unit_field" in f else [])
    missing = [f"{t}.{f}" for t, f in cited if not (TABLES / f"{t}.json").exists() or f not in _fields(t)]
    assert not missing, missing


def test_the_service_reads_only_what_the_registry_extracts():
    """Every field the service queries or a target cites is extracted for material_master."""
    reg = _registry()
    src = yaml.safe_load((ROOT / "sap/attr_sources.yaml").read_text())["modules"]["material_master"]
    tgt = yaml.safe_load((ROOT / "sap/attr_targets.yaml").read_text())
    need = {("MAKT", "MAKTX"), ("MAKT", "SPRAS"), ("MAKT", "MATNR")}
    need |= {(s["table"], f) for s in src["sources"] if s["kind"] == "field" and "fields" in s for f in s["fields"] + s["key"]}
    need |= {(t, f) for t, fs in src["classification"].items() for f in fs}
    need |= {(f["table"], f["field"]) for f in tgt["fields"]} | {(f["table"], f["unit_field"]) for f in tgt["fields"] if "unit_field" in f}
    missing = sorted(f"{t}.{f}" for t, f in need if f not in reg.get(t, set()))
    assert not missing, missing


def test_registry_filters_name_dictionary_fields_and_class_types():
    for t in get_extraction_targets("ecc", "material_master"):
        for col in re.findall(r"\b([A-Z]{3,6})\s*(?:=|IN)\b", t.filter or ""):
            assert col in _fields(t.source), (t.source, col)
    flt = {t.source: t.filter for t in get_extraction_targets("ecc", "material_master")}
    assert all("KLART" in flt[x] for x in ("AUSP", "KSSK", "KLAH", "INOB")) and flt["CABN"] is None and flt["CAWN"] is None


def _code(rel: str) -> str:
    """Source without docstrings and comments, so a docstring may say why a table is absent."""
    import ast

    tree = ast.parse((ROOT / rel).read_text())
    for n in ast.walk(tree):
        if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and ast.get_docstring(n):
            n.body = n.body[1:] or [ast.Pass()]
    return ast.unparse(tree)


def test_absent_text_tables_are_not_cited_anywhere_in_lane_b():
    absent = r"\b(STXH|STXL|KSML|CABNT|CAWNT)\b"
    for rel in ("api/services/attr_extraction.py", "api/services/aletheia_extract.py", "api/routes/attributes.py"):
        assert not re.search(absent, _code(rel)), rel
    for rel in ("sap/attr_sources.yaml", "sap/attr_targets.yaml"):
        code = "\n".join(x for x in (ROOT / rel).read_text().splitlines() if not x.lstrip().startswith("#"))
        assert not re.search(absent, code), rel
    assert not any((TABLES / f"{t}.json").exists() for t in ("STXH", "STXL")), "dictionary has them now: revisit decision 5"


def test_field_targets_take_type_and_length_from_the_dictionary():
    t = {x["id"]: x for x in svc.field_targets()}
    assert t["MARA.NORMT"]["length"] == 18 and t["MARA.NORMT"]["format"] == "CHAR"
    assert t["MARA.BRGEW"]["decimals"] == 3 and t["MARA.BRGEW"]["unit_field"] == "GEWEI"
    assert svc.sources("material_master") and svc.sources("nothing") == []
