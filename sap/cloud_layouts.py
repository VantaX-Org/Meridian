"""Load layouts SAP documents for the file- and API-loaded cloud destinations (SAP Ariba, slice P4 [R12], and SAP
Concur [R13]): target rules from a layout, Meridian's dry run of records against them, and the CSV a file import
reads. The layouts themselves, each column cited to SAP's documentation, live in sap/ariba_load.py and
sap/concur_load.py; nothing here names a column.

A layout is ``{"object", "label", "source", "columns": [column], "keys": [column name], "one_of": [([names],
citation)], "header": bool}``; a column is ``{"name", "required", "max_length", "values", "pattern", "format",
"source", "note"}`` (``required`` True; "create" with the layout's ``update_key``: required unless that column names a record to
update; or a text saying when, which makes no rule). Rules share the storage,
routes and dry run of the other destinations' target rules (table sf_target_rules, sap.sf_target_rules.dry_run) and
their check classes:

============== ==================== ====================================================================
family         check class          from the layout
============== ==================== ====================================================================
required       null_check           a column SAP marks required
max_length     regex_check          its documented maximum length
enum           domain_value_check   its documented values
format         regex_check          its documented format (a date form, a character SAP forbids)
one_of         cross_field_check    "at least one of" / "either ... or" SAP states over several columns
condition      cross_field_check    another dependency SAP states between columns (``conditions``: name,
                                    ``fail_when`` over backticked column names, message, source)
key_unique     uniqueness_check     one row per the layout's key
============== ==================== ====================================================================

Generated rules are stored per system and never written to YAML, so no claim count changes."""
from __future__ import annotations

import csv
import hashlib
import io
import json
from typing import Any, Optional

from sap.rule_text import keyed, msg

FAMILIES = {"required": ("REQ", "high", "completeness"), "max_length": ("LEN", "high", "validity"),
            "enum": ("ENUM", "high", "validity"), "format": ("FMT", "high", "validity"),
            "one_of": ("ONE", "high", "completeness"), "condition": ("COND", "high", "consistency"), "key_unique": ("UNIQ", "high", "uniqueness")}


def _blank(v: Any) -> bool:
    return v is None or (isinstance(v, float) and v != v) or str(v).strip() == ""


def generate(layouts: dict[str, dict], prefix: str, authority: str) -> dict:
    """{"rules": [...], "gaps": []} of every layout, in a stable order. A rule's module and set are the layout's
    object; its source is the layout's citation."""
    rules: list[dict] = []
    for obj in sorted(layouts):
        lay = layouts[obj]

        def add(fam: str, col: str, cls: str, msg: str, src: str, **body: Any) -> None:
            part, severity, dimension = FAMILIES[fam]
            rules.append({"id": f"{prefix}-{part}-{obj}-{col}", "module": obj, "set": obj, "field": f"{obj}.{col}",
                          "check_class": cls, "severity": severity, "dimension": dimension, "message": msg,
                          "source": src, "rule_authority": authority, "generated": True, "family": fam, **keyed(msg),
                          **body})
        for c in lay["columns"]:
            n, src = c["name"], c.get("source") or lay["source"]
            if c.get("required") is True:
                add("required", n, "null_check", msg("{object}: {field} is required and blank", object=lay["label"], field=n), src)
            elif c.get("required") == "create" and lay.get("update_key"):  # an update may leave it out
                add("required", n, "cross_field_check", msg("{object}: {field} is required on create and blank", object=lay["label"], field=n),
                    src, fail_when=f"`{obj}.{lay['update_key']}`.isna() & `{obj}.{n}`.isna()")
            if c.get("max_length"):
                add("max_length", n, "regex_check", msg("{object}: {field} is longer than {n} characters", object=lay["label"], field=n,
                        n=c["max_length"]),
                    src, pattern=rf"^[\s\S]{{0,{c['max_length']}}}\Z")
            if c.get("values"):
                add("enum", n, "domain_value_check", msg("{object}: {field} is not one of {values}", object=lay["label"], field=n,
                        values=", ".join(c["values"])),
                    src, allowed_values=list(c["values"]))
            if c.get("pattern"):
                add("format", n, "regex_check", msg("{object}: {field} is not {format}", object=lay["label"], field=n, format=c["format"],
                        texts=("format",)), src,
                    pattern=c["pattern"])
        for names, src in lay.get("one_of") or []:
            expr = " & ".join(f"`{obj}.{n}`.isna()" for n in names)
            add("one_of", names[0], "cross_field_check", msg("{object}: give at least one of {fields}", object=lay["label"], fields=", ".join(names)),
                src, fail_when=expr)
        for cond in lay.get("conditions") or []:
            expr = cond["fail_when"]
            for c in lay["columns"]:
                expr = expr.replace(f"`{c['name']}`", f"`{obj}.{c['name']}`")
            add("condition", cond["name"], "cross_field_check", msg("{object}: {condition}", object=lay["label"], condition=cond["message"], texts=("condition",)), cond["source"],
                fail_when=expr)
        if lay.get("keys"):
            add("key_unique", lay["keys"][0], "uniqueness_check",
                msg("Two {object} rows share {keys}", object=lay["label"], keys=", ".join(lay["keys"])), lay["source"],
                fields=[f"{obj}.{k}" for k in lay["keys"]])
    return {"rules": rules, "gaps": []}


def record_key(lay: dict, row: dict, i: int) -> str:
    keys = lay.get("keys") or []
    if keys and not _blank(row.get(keys[0])):
        return "|".join(f"{k}={'' if _blank(row.get(k)) else row[k]}" for k in keys)
    return f"row:{i + 1}"


def dry_run(layouts: dict[str, dict], rules: list[dict], records: dict[str, list[dict]]) -> dict:
    """Meridian's dry run of ``records`` ({object: [row]}): the layout rules on every row, a column the layout does
    not have, an object no layout has. Nothing is sent. ``ok`` is False on any of those or a high finding."""
    from sap.sf_target_rules import dry_run as rules_run
    out: dict = {"sets": {}, "records": {}, "not_run": {}, "ok": True}
    keyed: dict[str, list[tuple[str, dict]]] = {}
    for obj, rows in records.items():
        lay = layouts.get(obj)
        if lay is None:
            out["sets"][obj] = {"records": len(rows), "error": f"{obj} is no documented layout of this destination"}
            out["ok"] = False
            continue
        cols = [c["name"] for c in lay["columns"]]
        unknown = sorted({k for r in rows for k in r} - set(cols))
        keyed[obj] = [(record_key(lay, r, i), {c: (None if _blank(r.get(c)) else r.get(c)) for c in cols})
                      for i, r in enumerate(rows)]
        out["sets"][obj] = {"records": len(rows), "label": lay["label"], "unknown_columns": unknown}
    got = rules_run(None, rules, keyed, None)
    out["not_run"] = got["not_run"]
    out["records"] = got["records"]
    for obj, recs in keyed.items():
        found = got["records"].get(obj, {})
        errors = sum(1 for k in {k for k, _ in recs} if any(f["severity"] == "high" for f in found.get(k, [])))
        out["sets"][obj].update(errors=errors, warnings=len([k for k in found if k]) - errors)
        out["ok"] = out["ok"] and not errors and not out["sets"][obj]["unknown_columns"]
    return out


def records_hash(records: dict[str, Any]) -> str:
    """What a four-eyes approval names: the records, canonical JSON (the S/4 loader's form)."""
    return hashlib.sha256(json.dumps(records, sort_keys=True, default=str).encode()).hexdigest()


def csv_text(lay: dict, rows: list[dict], header: Optional[bool] = None, line: str = "\n") -> str:
    """The rows as the import reads them: every column of the layout in its documented order, blank when absent;
    the header line when the layout has one."""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator=line)
    cols = [c["name"] for c in lay["columns"]]
    if lay.get("header", True) if header is None else header:
        w.writerow(cols)
    for r in rows:
        w.writerow(["" if _blank(r.get(c)) else str(r.get(c)) for c in cols])
    return buf.getvalue()
