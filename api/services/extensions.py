"""Extension deltas of one run: where a material's plants, valuation areas and sales areas, or a
customer's company codes and sales areas, disagree on a field that should agree.

The view reads the run's extracted dataset and evaluates the module's ``extension_delta`` rules
(checks/types/extension_delta.py) on it, so every cell it marks is a row the rule itself fails.
It returns a summary per rule (field, records compared, records with a delta, extensions
flagged), the records with the most differing fields, and for one record the matrix of its
org units by field with the outlier cells and the majority value.

Texts come only from what the extraction holds: plant names (T001W.NAME1), company code names
(T001.BUTXT, also through T001K for a valuation area and TVKO for a sales organisation), the
record's description (MAKT.MAKTX, KNA1.NAME1), the field's DDIC description and the domain's
fixed-value texts. Sales organisation, channel and division texts (TVKOT, TVTWT, TSPAT) are not
extracted, so those codes stand without a name of their own.
"""
from __future__ import annotations

from typing import Optional

import pandas as pd

from checks.frames import TableFrames
from checks.runner import module_rules
from checks.types.extension_delta import BLANK, NO_MAJORITY, ExtensionDeltaCheck

MODULES: dict[str, set[str]] = {
    "material_master": {"MARC", "MBEW", "MVKE", "MAKT", "T001W", "T001K", "T001", "TVKO"},
    "sd_customer_master": {"KNB1", "KNB5", "KNVV", "KNA1", "T001", "TVKO"},
}
RECORD_TEXT = {"material_master": ("MAKT", "MATNR", "MAKTX"), "sd_customer_master": ("KNA1", "KUNNR", "NAME1")}
RECORD_CAP = 100


def delta_rules(module: str) -> list[dict]:
    return [r for r in module_rules(module)
            if r.get("check_class") == "extension_delta" and r.get("enabled", True) is not False]


def _s(v: object) -> str:
    return "" if v is None or (isinstance(v, float) and pd.isna(v)) or v is pd.NA else str(v).strip()


class _Texts:
    """Code to name lookups over the configuration tables the run extracted."""

    def __init__(self, frames: TableFrames, module: str):
        self.frames = frames
        self._maps: dict[tuple[str, str, str], dict[str, str]] = {}
        self.record = RECORD_TEXT[module]

    def lookup(self, table: str, key: str, col: str, value: str) -> Optional[str]:
        k = (table, key, col)
        if k not in self._maps:
            df = self.frames.plain(table)
            m: dict[str, str] = {}
            if df is not None and key in df.columns and col in df.columns:
                for a, b in zip(df[key].astype("string").str.strip(), df[col]):
                    if _s(a) and _s(b) and _s(a) not in m:
                        m[_s(a)] = _s(b)
            self._maps[k] = m
        return self._maps[k].get(value) or None

    def company(self, bukrs: Optional[str]) -> Optional[str]:
        return self.lookup("T001", "BUKRS", "BUTXT", bukrs) if bukrs else None

    def org_part(self, field: str, value: str) -> dict:
        """One org key with its name and where the name comes from."""
        text, source = None, None
        if field == "WERKS":
            text, source = self.lookup("T001W", "WERKS", "NAME1", value), "T001W.NAME1"
        elif field == "BUKRS":
            text, source = self.company(value), "T001.BUTXT"
        elif field == "BWKEY":
            text, source = self.lookup("T001W", "WERKS", "NAME1", value), "T001W.NAME1"
            if text is None:  # valuation at company code level: the area names its company code
                text, source = self.company(self.lookup("T001K", "BWKEY", "BUKRS", value)), "T001K.BUKRS > T001.BUTXT"
        elif field == "VKORG":
            text, source = self.company(self.lookup("TVKO", "VKORG", "BUKRS", value)), "TVKO.BUKRS > T001.BUTXT"
        return {"field": field, "value": value, "text": text, "text_source": source if text else None}

    def record_text(self, key: str) -> Optional[str]:
        t, k, c = self.record
        return self.lookup(t, k, c, key)


def _field_meta(frames: TableFrames, qualified: str) -> tuple[str, Optional[str], dict[str, str]]:
    table, _, name = qualified.partition(".")
    f = frames.dictionary.field(table, name) if frames.dictionary is not None else None
    fixed = {fv.low: fv.text for fv in (getattr(f, "fixed_values", ()) or ()) if fv.low}
    return table, (getattr(f, "description", "") or None), fixed


def _evaluate(rule: dict, frames: TableFrames) -> Optional[pd.DataFrame]:
    """The rule's in-scope extensions: record, org parts, value, failing flag, majority."""
    check = ExtensionDeltaCheck(rule)
    built = frames.frame_for(check.columns(), grain=rule.get("grain"), optional=check.optional_columns())
    if built is None:
        return None
    df = built[0]
    if any(c not in df.columns for c in check.columns()):
        return None
    ev = check.evaluate(df)
    rows = df[ev.population]
    out = pd.DataFrame({
        "record": rows[rule["record_key"][0]].astype("string").str.strip(),
        "value": rows[rule["field"]].astype("string").str.strip().fillna(""),
        "failing": ev.failing[ev.population].astype(bool),
        "majority": check._evidence["majority_value"][ev.population].fillna("").astype("string"),
    }, index=rows.index)
    for k in rule["org_keys"]:
        out[k] = rows[k].astype("string").str.strip().fillna("")
    return out


def build(frames: TableFrames, module: str, record: Optional[str] = None) -> dict:
    texts = _Texts(frames, module)
    summary: list[dict] = []
    per_record: dict[str, dict] = {}
    matrices: dict[str, dict] = {}
    for rule in delta_rules(module):
        res = _evaluate(rule, frames)
        if res is None:
            summary.append({"check_id": rule["id"], "field": rule["field"], "evaluated": False})
            continue
        table, desc, fixed = _field_meta(frames, rule["field"])
        bad = res[res["failing"]]
        summary.append({
            "check_id": rule["id"], "field": rule["field"], "field_text": desc, "table": table,
            "mode": rule.get("mode", "must_match"), "severity": rule.get("severity"), "evaluated": True,
            "records_compared": int(res["record"].nunique()), "records_with_delta": int(bad["record"].nunique()),
            "extensions_flagged": int(len(bad)),
        })
        for rec, part in bad.groupby("record", sort=False):
            entry = per_record.setdefault(rec, {"record": rec, "fields": set(), "extensions_flagged": 0})
            entry["fields"].add(rule["field"])
            entry["extensions_flagged"] += len(part)
        if record is None:
            continue
        mine = res[res["record"] == record]
        if not len(mine) or not mine["failing"].any():
            continue
        org_keys = [k.partition(".")[2] for k in rule["org_keys"]]
        m = matrices.setdefault(table, {"table": table, "org_keys": org_keys, "org_units": {}, "fields": []})
        cells: dict[str, dict] = {}
        for _, row in mine.iterrows():
            uid = "/".join(row[k] for k in rule["org_keys"])
            m["org_units"].setdefault(uid, [texts.org_part(f, row[k]) for f, k in zip(org_keys, rule["org_keys"])])
            maj = _s(row["majority"])
            # no majority (a tie) is None; a blank majority under blank_is_value is ""
            maj = None if maj in ("", NO_MAJORITY) else ("" if maj == BLANK else maj)
            cells[uid] = {"value": row["value"], "value_text": fixed.get(row["value"]),
                          "outlier": bool(row["failing"]), "majority": maj}
        majorities = {c["majority"] for c in cells.values() if c["majority"] is not None}
        one = next(iter(majorities)) if len(majorities) == 1 else None
        m["fields"].append({"check_id": rule["id"], "field": rule["field"], "field_text": desc,
                            "majority": one, "majority_text": fixed.get(one) if one is not None else None,
                            "cells": cells})
    summary.sort(key=lambda s: (-s.get("extensions_flagged", -1), s["check_id"]))
    records = sorted(per_record.values(), key=lambda e: (-len(e["fields"]), -e["extensions_flagged"], e["record"]))
    out = {
        "module": module,
        "summary": summary,
        "records_with_delta": len(records),
        "records": [{"record": e["record"], "record_text": texts.record_text(e["record"]),
                     "fields_with_delta": len(e["fields"]), "fields": sorted(e["fields"]),
                     "extensions_flagged": e["extensions_flagged"]} for e in records[:RECORD_CAP]],
        "record": None,
    }
    if record is not None:
        out["record"] = {
            "record": record, "record_text": texts.record_text(record),
            "matrices": [{"table": m["table"], "org_keys": m["org_keys"],
                          "org_units": [{"id": uid, "parts": parts} for uid, parts in sorted(m["org_units"].items())],
                          "fields": m["fields"]} for m in matrices.values()],
        }
    return out
