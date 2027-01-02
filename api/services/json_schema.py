"""JSON Schema (draft 2020-12) validation of the shipped YAML: mapping packs and rule packs.

``jsonschema`` is used when it is installed. Without it, a small validator covers the keywords the schema files under
sap/dictionaries/mapping_packs/schema and checks/rules/schema use: type, required, properties, additionalProperties,
patternProperties, items, enum, const, minItems, $ref to the document's own $defs, anyOf and oneOf. Each error is
"<json path>: <message>", the path from ``$`` (``$.maps[3].to``).
"""
from __future__ import annotations

import functools
import json
import re
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SCHEMAS = {
    "pack": ROOT / "sap" / "dictionaries" / "mapping_packs" / "schema" / "pack.schema.json",
    "canonical": ROOT / "sap" / "dictionaries" / "mapping_packs" / "schema" / "canonical.schema.json",
    "target": ROOT / "sap" / "dictionaries" / "mapping_packs" / "schema" / "target.schema.json",
    "rule_pack": ROOT / "checks" / "rules" / "schema" / "rule_pack.schema.json",
}
_TYPES: dict[str, Any] = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None),
                          "number": (int, float), "integer": int}


@functools.lru_cache(maxsize=None)
def schema(name: str) -> dict:
    return json.loads(SCHEMAS[name].read_text())


def errors(doc: Any, name: str) -> list[str]:
    """Every way ``doc`` breaks schema ``name`` (a key of SCHEMAS); empty when it conforms."""
    s = schema(name)
    try:
        import jsonschema  # type: ignore[import-untyped]
    except ImportError:
        return _errors(doc, s, s, "$")
    return [f"${''.join(f'[{p}]' if isinstance(p, int) else f'.{p}' for p in e.absolute_path)}: {e.message}"
            for e in jsonschema.Draft202012Validator(s).iter_errors(doc)]


def _is(v: Any, t: str) -> bool:
    if isinstance(v, bool) and t in ("integer", "number"):
        return False
    return isinstance(v, _TYPES[t])


def _errors(v: Any, s: dict, root: dict, path: str) -> list[str]:
    if "$ref" in s:  # local only: #/$defs/<name>
        s = {**root["$defs"][s["$ref"].rsplit("/", 1)[1]], **{k: x for k, x in s.items() if k != "$ref"}}
    out: list[str] = []
    t = s.get("type")
    if t is not None and not any(_is(v, x) for x in (t if isinstance(t, list) else [t])):
        return [f"{path}: {json.dumps(v, default=str)[:60]} is not of type {t}"]
    if "const" in s and v != s["const"]:
        out.append(f"{path}: must be {s['const']!r}")
    if "enum" in s and v not in s["enum"]:
        out.append(f"{path}: {v!r} is not one of {s['enum']}")
    for key in ("anyOf", "oneOf"):
        if key in s:
            ok = sum(not _errors(v, sub, root, path) for sub in s[key])
            if ok == 0 or (key == "oneOf" and ok > 1):
                out.append(f"{path}: matches {ok} of the {key} alternatives")
    if isinstance(v, dict):
        out += [f"{path}: '{k}' is a required property" for k in s.get("required", []) if k not in v]
        props, pats = s.get("properties", {}), s.get("patternProperties", {})
        for k, x in v.items():
            sub = f"{path}.{k}"
            hit = False
            if k in props:
                out += _errors(x, props[k], root, sub)
                hit = True
            for p, ps in pats.items():
                if re.search(p, str(k)):
                    out += _errors(x, ps, root, sub)
                    hit = True
            extra = s.get("additionalProperties", True)
            if not hit and extra is False:
                out.append(f"{sub}: additional property '{k}' is not allowed")
            elif not hit and isinstance(extra, dict):
                out += _errors(x, extra, root, sub)
    if isinstance(v, list):
        if len(v) < s.get("minItems", 0):
            out.append(f"{path}: should have at least {s['minItems']} items")
        if "items" in s:
            for i, x in enumerate(v):
                out += _errors(x, s["items"], root, f"{path}[{i}]")
    return out
