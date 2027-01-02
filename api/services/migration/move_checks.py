"""One finding contract for the consistency checks of the SAP move slices M1-M5.

The checks run where they always ran (the canonical model's ``consistency`` hook, canonical_<model>.yaml). They come
back in two shapes: one finding per failing key ({check, level, table, key, message}: material, finance, operations)
or one result per rule ({id, table, message, checked, failed, keys, not_run?}: business partner, documents). This
module joins the registry (sap/dictionaries/migration/move_checks.yaml: severity, DAMA dimension, why it matters,
the fix, the rule authority, the source) onto both and returns one shape:

    {checks, rows_checked, pass_rate, evaluated: [{id, table, checked, failed}], errors, warnings,
     not_run: [{id, table, reason}],
     findings: [{id, table, level, message, message_id, message_vars, failed, checked, pass_rate, keys, severity,
                 dimension, why_it_matters, fix, rule_authority, source, cite, module, table_text}]}

``table_text`` is the canonical table's description (catalogue id ``table.<model>.<table>``); ``message_id`` names the message, why it matters and fix in the interface's catalogue (``check.<model>.<key>``);
``message_vars`` fills the placeholders of a message built from values (``{fields}``); ``cite`` is the source as the
registry writes it ("[MO] p.95"), ``source`` the same with the citation spelled out.

``keys`` are every failing key (never cut); ``checked`` is the pass rate's denominator: the rule's own count for the
rule-shaped slices, the rows of the canonical table the check read for the per-key ones (the registry's ``checked``
where that is not the table's rows). ``checks`` counts every (check, table) evaluated, passing ones included.
"""
from __future__ import annotations

import fnmatch
import functools
import re
from pathlib import Path
from typing import Any, Optional

import yaml

from checks.base import pass_rate_of

PATH = Path(__file__).resolve().parents[3] / "sap" / "dictionaries" / "migration" / "move_checks.yaml"
FIELDS = ("severity", "dimension", "why_it_matters", "fix", "rule_authority", "source")
SEVERITIES = ("critical", "high", "medium", "low")
DIMENSIONS = ("completeness", "validity", "consistency", "accuracy", "uniqueness", "timeliness")
AUTHORITIES = ("s4hana_migration", "sap_hard_constraint", "best_practice")


class RegistryError(KeyError):
    """A check id the registry does not describe: the check would reach the worklist without its contract."""


@functools.lru_cache(maxsize=1)
def registry() -> dict[str, Any]:
    return yaml.safe_load(PATH.read_text())


def _cite(text: str) -> str:
    cites = registry().get("citations") or {}
    # "[MO] p.95" reads "SAP, ... .pdf, p.95": a page after a citation is set off by a comma
    return re.sub(r"(\[[A-Z]+\])( p\.)?", lambda m: str(cites.get(m.group(1), m.group(1))) + (", p." if m.group(2) else ""),
                  text)


def models() -> list[str]:
    return sorted(registry()["models"])


def model(name: str) -> dict[str, Any]:
    return registry()["models"].get(name) or {}


def registry_key(name: str, check_id: str) -> str:
    """The registry's key of a check id: the id itself, or the pattern (``DOC-REF-*``) it matches."""
    checks = model(name).get("checks") or {}
    if check_id in checks:
        return check_id
    key = next((k for k in checks if "*" in k and fnmatch.fnmatchcase(check_id, k)), None)
    if key is None:
        raise RegistryError(f"{name}.{check_id} is not in {PATH.name}")
    return key


def message_id(name: str, check_id: str) -> str:
    """The stable id the interface translates a finding's message, why it matters and fix by
    (frontend/lib/v2/i18n/move, built by scripts/export_move_text.py): ``check.<model>.<registry key>``."""
    return f"check.{name}.{registry_key(name, check_id)}"


def entry(name: str, check_id: str) -> dict[str, Any]:
    """The check's resolved contract: the model's defaults, the entry, its source with citations expanded (``cite``
    keeps it as written, "[MO] p.95", for the interface to render the citation itself)."""
    m = model(name)
    out = {**(m.get("defaults") or {}), **(m.get("checks") or {})[registry_key(name, check_id)]}
    out["cite"] = str(out.get("source") or "")
    out["source"] = _cite(out["cite"])
    return out


def message(name: str, check_id: str, values: Optional[dict[str, str]] = None) -> str:
    """The registry's English message of a check with its ``{name}`` placeholders filled from ``values``: what the
    slice writes (tests/test_move_checks.py holds them equal) and what the interface's catalogue translates."""
    text = str(entry(name, check_id).get("message") or "")
    return re.sub(r"\{(\w+)\}", lambda m: str((values or {}).get(m.group(1), m.group(0))), text)


def module_of(name: str, table: str) -> str:
    m = model(name)
    return str((m.get("modules") or {}).get(table) or m["module"])


def table_text(name: str, table: str) -> str:
    """The canonical table's name in words: the lead phrase of its description (canonical_<model>.yaml), short asides
    left out, before any other parenthesis, colon, sentence or clause break; the catalogue id is ``table.<model>.<table>``."""
    from api.services.migration import mapping_packs as mp

    text = str(((mp.canonical(name).get("tables") or {}).get(table) or {}).get("description") or "")
    text = re.sub(r" \(([^()\[]{1,20})\)", "", text)  # a short aside, "Basic (client-level) data", reads without it
    lead = re.split(r" \(|: |\. |; ", text, maxsplit=1)[0].rstrip(".")
    return lead.split(", ", 1)[0] if len(lead) > 90 else lead


def _meta(name: str, check_id: str, table: str) -> dict[str, Any]:
    e = entry(name, check_id)
    return {**{f: e.get(f) for f in FIELDS}, "cite": e["cite"], "module": module_of(name, table),
            "message_id": message_id(name, check_id), "table_text": table_text(name, table)}


def _rows(c: Any, table: str) -> int:
    df = c.data.get(table)
    return 0 if df is None else len(df)


def _checked(c: Any, e: dict, table: str) -> int:
    spec = e.get("checked")
    if spec:
        vals: set = set()
        for t in spec["over"]:
            df = c.data.get(t)
            if df is not None and len(df):
                vals |= set(map(tuple, df[spec["distinct"]].astype(str).values.tolist()))
        return len(vals)
    return _rows(c, (e.get("checked_from") or {}).get(table, table))


def _skipped(e: dict, params: dict, config: dict) -> Optional[str]:
    """Why a per-key check did not run, from its ``needs``; None when it ran."""
    need = e.get("needs")
    if not need:
        return None
    if "param" in need:
        if str(params.get(need["param"], "")) != str(need["equals"]):
            return f"runs only with the pack parameter {need['param']} = {need['equals']}"
        return None
    anyof = need["any"]
    if any(params.get(p) for p in anyof.get("params", [])) or any(config.get(t) for t in anyof.get("config", [])):
        return None
    names = [f"the pack parameter {p}" for p in anyof.get("params", [])] + \
        [f"the destination's {t} rows" for t in anyof.get("config", [])]
    return "needs " + " or ".join(names)


def shape(name: str, c: Any, got: list[dict], params: Optional[dict] = None,
          config: Optional[dict] = None) -> dict[str, Any]:
    """The consistency results ``got`` of model ``name`` on canonical model ``c`` in the one finding contract."""
    params, config = params or {}, config or {}
    rows: dict[tuple, dict] = {}
    not_run: list[dict] = []
    evaluated: list[dict] = []  # {id, table, checked, failed} per (check, table) that ran
    for f in got:
        if "check" in f:  # one finding per key
            k = (f["check"], f["table"], f["level"])
            r = rows.get(k)
            if r is None:
                r = rows[k] = {"id": f["check"], "table": f["table"], "level": f["level"], "message": f["message"],
                               "message_vars": dict(f.get("vars") or {}), "failed": 0, "keys": [],
                               **_meta(name, f["check"], f["table"])}
            r["failed"] += 1
            r["keys"].append("|".join(map(str, f["key"])))
            continue
        if f.get("not_run"):
            not_run.append({"id": f["id"], "table": f["table"], "reason": f["not_run"]})
            continue
        evaluated.append({"id": f["id"], "table": f["table"], "checked": int(f["checked"]), "failed": int(f["failed"])})
        if f["failed"]:
            rows[(f["id"], f["table"], "error")] = {
                "id": f["id"], "table": f["table"], "level": "error", "message": f["message"],
                "message_vars": dict(f.get("vars") or {}), "failed": f["failed"], "keys": list(f["keys"]), "checked": int(f["checked"]), **_meta(name, f["id"], f["table"])}
    if any("tables" in v for v in (model(name).get("checks") or {}).values()):  # the per-key slices
        failed_at: dict[tuple, int] = {}
        for r in rows.values():
            failed_at[(r["id"], r["table"])] = failed_at.get((r["id"], r["table"]), 0) + r["failed"]
        for cid, raw in (model(name).get("checks") or {}).items():
            e = entry(name, cid)
            why = _skipped(e, params, config)
            for t in raw.get("tables") or []:
                if why:
                    not_run.append({"id": cid, "table": t, "reason": why})
                    continue
                n, bad = _checked(c, e, t), failed_at.get((cid, t), 0)
                # ponytail: a key found outside the counted rows counts as a row checked
                evaluated.append({"id": cid, "table": t, "checked": max(n, bad), "failed": bad})
                for r in rows.values():
                    if (r["id"], r["table"]) == (cid, t):
                        r["checked"] = max(n, bad)
    for r in rows.values():
        r.setdefault("checked", r["failed"])  # a table the registry does not list (tests/test_move_checks.py fails on it)
        r["pass_rate"] = pass_rate_of(r["checked"], r["failed"])
    out = list(rows.values())
    total, bad = sum(e["checked"] for e in evaluated), sum(e["failed"] for e in evaluated)
    return {"checks": len(evaluated) or None, "rows_checked": total, "pass_rate": pass_rate_of(total, bad),
            "evaluated": evaluated,
            "errors": sum(r["failed"] for r in out if r["level"] == "error"),
            "warnings": sum(r["failed"] for r in out if r["level"] != "error"), "not_run": not_run,
            "findings": sorted(out, key=lambda r: (r["level"] != "error", r["table"], r["id"]))}
