"""Every message key a target-rule generator writes (sap/rule_text.msg) is in the interface's catalogues, English,
German and Japanese, so a German or Japanese reader never gets the server's English (frontend/lib/v2/rule-text.ts).

The keys are read from the code (every ``msg("...")`` / ``_msg("...")`` call with a literal key), the DDIC type
texts joined onto "{field} is not ", and the English texts a layout passes as a translated value (formats and
conditions of the Ariba and Concur layouts)."""
from __future__ import annotations

import ast
import functools
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CAT = ROOT / "frontend" / "lib" / "v2" / "i18n"


@functools.lru_cache(maxsize=3)
def _catalogue(lang: str) -> dict[str, str]:
    src = (CAT / f"{lang}.ts").read_text(encoding="utf-8")
    return {json.loads(k): json.loads(v) for k, v in re.findall(r'^  ("(?:[^"\\]|\\.)*"): ("(?:[^"\\]|\\.)*"),$', src, re.M)}


def _literal_keys() -> set[str]:
    keys: set[str] = set()
    for path in (ROOT / "sap").glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("msg", "_msg")
                    and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
                keys.add(node.args[0].value)
    return keys


@functools.lru_cache(maxsize=1)
def server_keys() -> frozenset[str]:
    from sap import ariba_load, concur_load
    from sap.ddic import Field
    from sap.ddic_target_rules import _cat_pattern
    from sap.sf_target_rules import FORMATS

    keys = _literal_keys()
    for t in ("NUMC", "DATS", "TIMS", "DEC", "CURR", "QUAN", "INT1", "INT2", "INT4", "INT8", "FLTP"):
        got = _cat_pattern(Field(name="X", table="T", key=False, type=t, length=5, decimals=2))
        if got:
            keys.add("{field} is not " + got[1].key)
    for layouts in (ariba_load.LAYOUTS, concur_load.LAYOUTS):
        for lay in layouts.values():
            keys |= {c["format"] for c in lay["columns"] if c.get("format")}
            keys |= {c["message"] for c in lay.get("conditions") or []}
    keys |= {f["std"] for f in FORMATS.values()}
    fieldglass_suffix = " (the record is an add if its code is new)"
    keys |= {k + fieldglass_suffix for k in keys if k.startswith("{object}: {field} is required")}
    return frozenset(keys)


def test_keys_found() -> None:
    keys = server_keys()
    assert "{field} is required by the destination and blank" in keys
    assert "{field} is not NUMC {n}: digits only" in keys
    assert len(keys) > 40


@pytest.mark.parametrize("lang", ["en", "de", "ja"])
def test_every_server_key_is_translated(lang: str) -> None:
    cat = _catalogue(lang)
    missing = sorted(k for k in server_keys() if not cat.get(k))
    assert missing == [], f"add these to frontend/lib/v2/i18n/{lang}.ts"


def test_placeholders_survive_translation() -> None:
    en, de, ja = _catalogue("en"), _catalogue("de"), _catalogue("ja")
    for k in server_keys():
        want = set(re.findall(r"\{(\w+)\}", k))
        for lang, cat in (("de", de), ("ja", ja)):
            assert set(re.findall(r"\{(\w+)\}", cat.get(k, k))) == want, (lang, k)
        assert en.get(k) == k


def test_generated_rules_carry_their_key() -> None:
    from sap import ariba_load, concur_load

    for rules in (ariba_load.generate()["rules"], concur_load.generate()["rules"]):
        for r in rules:
            assert r["message_key"] in server_keys()
            assert r["message_key"].format(**r["message_params"]) == r["message"]
