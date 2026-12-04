"""Active population: SAP-standard flags that take a record out of a rule's
judgement (deleted, one-time account, retired, rejected) — see
sap/dictionaries/populations.yaml. Every exclusion is counted, never silent."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import pandas as pd
import yaml

_PATH = Path(__file__).resolve().parent.parent / "sap" / "dictionaries" / "populations.yaml"


@lru_cache(maxsize=1)
def policy() -> dict[str, list[dict]]:
    return yaml.safe_load(_PATH.read_text())["tables"]


def fields_for(table: str) -> set[str]:
    """Flag fields on ``table`` itself that the extraction must read."""
    return {f.split(".", 1)[1] for xs in policy().values() for x in xs for f in (x.get("fields") or [x["field"]])
            if f.split(".", 1)[0] == table}


def exclusions(rule: dict, tables: list[str], columns: list[str]) -> list[dict]:
    """The exclusions that apply to a rule evaluated at ``tables`` (its grain)."""
    if rule.get("population") == "all":
        return []
    own = set(columns)
    tt = rule.get("target_table")
    # a target_when that looks for the flag set (SDCM246: LOEVM X) judges it; one that wants it blank (SDCM818:
    # an active payer) only filters valid targets, so the record's own deletion flag still takes it out
    own |= {f"{tt}.{f}" if tt and "." not in f else f for f, v in (rule.get("target_when") or {}).items()
            if not (isinstance(v, dict) and v.get("blank"))}
    # never filter a rule by the flag it validates, nor by the same flag cascading from another level (SDCM246
    # judges the customer's deletion flag, so a sales area deleted with it must not hide its records either)
    judged = {x["id"] for t in tables for x in policy().get(t, [])
              if any(f in own for f in (x.get("fields") or [x["field"]]))}
    out = []
    for t in tables:
        for x in policy().get(t, []):
            if x["id"] in judged:
                continue
            if x.get("only_rules") and rule.get("id") not in x["only_rules"]:
                continue  # an exclusion scoped to named rules (COMP251 skips global assignees)
            only = x.get("only_fields")
            if only and not any(c in only or (c.split(".", 1)[0] == t and c.split(".", 1)[1] in only) for c in own):
                continue  # names are fields of this table; TABLE.FIELD entries reach attribute tables (ADR6)
            keep = x.get("except_fields")
            if keep and any(c in keep or c.split(".", 1)[-1] in keep for c in own):
                continue  # the rule judges how the record was closed, so the closed record stays in
            out.append(x)
    return out


def _lookup(table: str, frames) -> pd.DataFrame | None:
    """An extracted table, else the live configuration table read with it (T370T)."""
    if frames is None:
        return None
    t = getattr(frames, "frames", {}).get(table)
    return t if t is not None else (getattr(frames, "config", None) or {}).get(table)


def lookup_tables() -> set[str]:
    """Tables the ``in_table`` exclusions look values up in."""
    return {x["in_table"]["table"] for xs in policy().values() for x in xs if x.get("in_table")}


def _status_values(x: dict, frames) -> set[str]:
    """Objects carrying a status in a status table (JEST: OBJNR with STAT I0076, INACT blank)."""
    spec = x["in_table"]
    memo = getattr(frames, "_lookups", None)  # one decode per spec per run, not per rule
    key = repr(spec)
    if memo is not None and key in memo:
        return memo[key]
    out = _status_values_uncached(spec, frames)
    if memo is not None:
        memo[key] = out
    return out


def warm_lookups(frames) -> None:
    """Decode every in_table lookup once (frames.prefetch calls it) so rules read none."""
    for xs in policy().values():
        for x in xs:
            if x.get("in_table"):
                _status_values(x, frames)


def _status_values_uncached(spec: dict, frames) -> set[str]:
    t = _lookup(spec["table"], frames)
    if t is None:
        return set()
    t = t[[c for c in (f"{spec['table']}.{f}" for f in [spec["column"], *spec.get("where", {})]) if c in t.columns]]
    mask = pd.Series(True, index=t.index)
    for f, allowed in spec.get("where", {}).items():
        col = f"{spec['table']}.{f}"
        if col not in t.columns:
            return set()
        mask &= t[col].astype("string").str.strip().fillna("").isin([str(a) for a in allowed])
    return set(t.loc[mask, f"{spec['table']}.{spec['column']}"].astype("string").str.strip())


def _stripped(frame: pd.DataFrame, col: str, norm: dict[str, pd.Series] | None) -> pd.Series:
    if norm is None:
        return frame[col].astype("string").str.strip().fillna("")
    if col not in norm:
        norm[col] = frame[col].astype("string").str.strip().fillna("")
    return norm[col]


def _run_date(frames) -> pd.Timestamp:
    """The run's snapshot date (TableFrames.as_of, set by the worker), else today."""
    from checks.base import as_of_time

    return as_of_time(getattr(frames, "as_of", None)).normalize()


def exclude(frame: pd.DataFrame, rules: list[dict], frames=None, norm: dict[str, pd.Series] | None = None
            ) -> tuple[pd.DataFrame, dict[str, int]]:
    """Drop excluded records; count each once, under its first reason. ``norm`` memoizes the
    stripped string form of a column across rules (valid while ``frame`` keeps the same rows), and the
    mask and counts of a set of exclusions, served again only to a frame with the same rows."""
    if not rules:
        return frame, {}
    key = None
    if norm is not None:
        # the result depends on the exclusions, which of them have their columns here, those
        # columns' values (one set per grain, as for ``_stripped``) and the rows
        present = [all(c in frame.columns for c in (x.get("fields") or [x["field"]])) for x in rules]
        key = f"excl|{rules!r}|{present!r}"
        # norm[key] (not .get) so a hit refreshes the entries' LRU recency
        mask = norm[key] if key in norm else None
        n = norm[key + "|n"] if key + "|n" in norm else None
        if mask is not None and n is not None and mask.index.equals(frame.index):
            return frame[~mask], {str(k): int(v) for k, v in n.items()}
    out = pd.Series(False, index=frame.index)
    counts: dict[str, int] = {}
    for x in rules:
        cols = x.get("fields") or [x["field"]]
        if any(c not in frame.columns for c in cols):
            continue
        parts = [_stripped(frame, c, norm) for c in cols]
        v = parts[0]
        for p in parts[1:]:  # composite key, e.g. material type | industry sector
            v = v + "|" + p
        if x.get("in_table"):
            spec = x["in_table"]
            t = _lookup(spec["table"], frames)
            if t is None or any(f"{spec['table']}.{f}" not in t.columns for f in [spec["column"], *spec.get("where", {})]):
                counts[f"unverified_{x['id']}"] = int((~out).sum())  # status not extracted: cannot tell, say so
                continue
            hit = v.isin(_status_values(x, frames))
        elif x.get("after_run_date"):
            # a record that only takes effect after the run date (a planned pay change, a future
            # price) is not judged yet; it is judged on the run after it becomes current
            d = pd.to_datetime(v.str.replace("-", "", regex=False).str[:8], format="%Y%m%d", errors="coerce")
            hit = (d > _run_date(frames)).fillna(False).astype(bool)
        elif x.get("values"):
            hit = v.isin([str(a) for a in x["values"]])
        else:
            # every flag set: a composite entry (vendor blocked for posting AND purchasing) only
            # excludes the record when all of its flags are set, never when one of them is
            hit = pd.Series(True, index=frame.index)
            for p in parts:
                hit &= p.ne("") & p.ne("00000000")
        hit &= ~out
        if hit.any():
            counts[x["id"]] = counts.get(x["id"], 0) + int(hit.sum())
            out |= hit
    if key is not None:
        norm[key] = out
        norm[key + "|n"] = pd.Series(counts, dtype="int64")
    return frame[~out], counts
