"""Slice L4: source history to the destination's effective-dated rows. Driven by the pack's ``history`` block.

    history:
      mode: intervals | rows | effective_dated
      slice_on: [PA0000, PA0001, PA0007, PA0008]   # source tables whose change dates open a new row
      split: {job: person_id, compensation: person_id}   # canonical table: the field that names the person
      change_reason: {}                             # {canonical table: event reason} for a row only that table opens

- **intervals** (an SAP HCM source): every table in ``split`` gets one row per date on which any ``slice_on``
  source starts a record for that person (found by the provenance of ``valid_from``), carrying the split table's
  own values forward. The first row is the person's first record of the split table; the last stays open.
- **rows** (a file with one row per change): the same, with no other source to slice on: each row is closed at
  the next one.
- **effective_dated** (an SF source): the rows already are the destination's; nothing is split.

Several rows on one day (two records of a split table, or two records of a ``slice_on`` table) become that many
rows with ``seq`` 1, 2, ...; a ``same_day`` lookup in the pack's derive gives row n the n-th record of that day
(the event and its reason), so a row that no action opens carries no event (``change_reason`` may name one).

Org objects (``merge`` maps of relations, intervals mode) are cut at each relation's start and end, so every
piece takes the relation in force (mapping_packs._merge_map).

After derive (``finish``): an employment keeps a derived termination only when the person's last action is a
withdrawal; an earlier leave followed by a rehire stays in the job history as its own rows.
"""
from __future__ import annotations

from collections import Counter
from typing import Any, Optional

import pandas as pd

OPEN_END = "9999-12-31"
TAG = "derived:history"
_PERSON_KEYS = {"person_id", "user_id", "seq"}
WITHDRAWN = "withdrawn"  # the canonical employment_status of a leaver (canonical_hr.yaml)


def _day(d: str, n: int) -> str:
    return (pd.Timestamp(d) + pd.Timedelta(days=n)).strftime("%Y-%m-%d")


def _after(to: str) -> Optional[str]:
    """The day after an interval's end; None for an open end."""
    return None if not to or to >= OPEN_END else _day(to, 1)


def slices(spans: list[tuple[Any, str, str]], marks: Optional[dict[str, int]] = None) -> list[tuple[Any, str, int]]:
    """(row id, start, seq) of the effective-dated rows one key's intervals give.

    ``spans``: (row id, valid_from, valid_to) in source order (valid_to blank = open); ``marks``: {date: records
    starting that day} of the other sources to slice on. A date gets as many rows as records start that day in
    either; a row that no record of its own starts is the one in force (the latest start), or across a gap the
    one before. Dates before the first span are not rows; an end followed by the same values is not a row."""
    if not spans:
        return []
    marks = marks or {}
    first = min(f for _, f, _ in spans)
    dates = sorted({f for _, f, _ in spans} | {d for d in marks if d > first}
                   | {a for _, _, t in spans if (a := _after(t))})
    out: list[tuple[Any, str, int]] = []
    prev: Any = None
    for d in dates:
        starting = [i for i, f, _ in spans if f == d]
        live = [(f, n) for n, (i, f, t) in enumerate(spans) if f <= d <= (t or OPEN_END)]
        top = spans[max(live)[1]][0] if live else prev
        if not starting and d not in marks and top == prev:
            continue
        for k in range(max(len(starting), marks.get(d, 0), 1)):
            out.append((starting[min(k, len(starting) - 1)] if starting else top, d, k + 1))
        prev = starting[-1] if starting else top
    return out


def close(starts: list[str]) -> list[str]:
    """valid_to for sorted starts of one key: the day before the next different start; the last is open."""
    distinct = sorted(set(starts))
    nxt = {d: (_day(distinct[n + 1], -1) if n + 1 < len(distinct) else OPEN_END) for n, d in enumerate(distinct)}
    return [nxt[d] for d in starts]


def _starts(c, pack: dict) -> dict[str, pd.DataFrame]:
    """{canonical table: its rows (person, valid_from)} whose valid_from came from a ``slice_on`` source."""
    srcs = tuple(f"source:{t}." for t in (pack.get("history") or {}).get("slice_on") or [])
    out = {}
    for t, df in c.data.items():
        if not srcs or not c.model[t].get("interval") or "person_id" not in df.columns or not len(df):
            continue
        keep = c.prov[t]["valid_from"].astype(str).str.startswith(srcs) & (df["valid_from"] != "")
        if keep.any():
            out[t] = df.loc[keep, ["person_id", "valid_from"]]
    return out


def split(c, pack: dict) -> dict:
    """Split every ``history.split`` table of ``c`` in place (before derive); the counts per table."""
    h = pack.get("history") or {}
    if h.get("mode") not in ("intervals", "rows"):
        return {}
    starts = _starts(c, pack)
    report = {}
    for table, by in (h.get("split") or {}).items():
        df, pv = c.data.get(table), c.prov.get(table)
        if df is None or pv is None or not len(df):
            continue
        marks: dict[str, Counter] = {}
        for t, s in starts.items():
            if t == table:
                continue
            # a table keyed by the person alone holds one record per change: two on a day are two changes; a
            # table keyed finer (pay components, lines) holds several records per change, one date
            per_change = set(c.model[t]["keys"]) <= _PERSON_KEYS
            for person, dates in s.groupby("person_id")["valid_from"]:
                m = marks.setdefault(str(person), Counter())
                for d, n in Counter(dates).items():
                    m[d] = max(m[d], n if per_change else 1)
        rows, provs = [], []
        for person, g in df[df["valid_from"] != ""].groupby(by, sort=False):
            spans = [(i, r["valid_from"], r["valid_to"]) for i, r in g.iterrows()]
            got = slices(spans, marks.get(str(person)))
            ends = close([d for _, d, _ in got])
            for (i, d, seq), to in zip(got, ends):
                r, p = df.loc[i].copy(), pv.loc[i].copy()
                if d != r["valid_from"]:
                    r["valid_from"], p["valid_from"] = d, TAG
                if to != r["valid_to"]:
                    r["valid_to"], p["valid_to"] = to, TAG
                r["seq"], p["seq"] = str(seq), TAG
                rows.append(r)
                provs.append(p)
        for i in df.index[df["valid_from"] == ""]:  # no date to split on: kept as it is
            rows.append(df.loc[i])
            provs.append(pv.loc[i])
        c.data[table] = pd.DataFrame(rows, columns=df.columns).reset_index(drop=True)
        c.prov[table] = pd.DataFrame(provs, columns=pv.columns).reset_index(drop=True)
        report[table] = {"rows_in": len(df), "rows_out": len(rows),
                         "same_day": int(sum(1 for r in rows if r["seq"] != "1"))}
    return report


def cut(cur: pd.DataFrame, prov: pd.DataFrame, keys: list[str], other: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """``cur``'s intervals cut at every start and day-after-end of ``other``'s intervals of the same key (an org
    object at its relations' changes); each piece keeps its row's values. Rows without a valid_from stay."""
    if not len(cur) or not len(other) or "valid_from" not in other.columns:
        return cur, prov
    at: dict[tuple, set[str]] = {}
    for _, r in other.iterrows():
        s = at.setdefault(tuple(r[k] for k in keys), set())
        s.add(r["valid_from"])
        if a := _after(r.get("valid_to", "")):
            s.add(a)
    rows, provs = [], []
    for i, r in cur.iterrows():
        f, t = r["valid_from"], r["valid_to"] or OPEN_END
        inner = sorted(d for d in at.get(tuple(r[k] for k in keys), ()) if f and f < d <= t)
        bounds = [f, *inner]
        for n, d in enumerate(bounds):
            piece, p = r.copy(), prov.loc[i].copy()
            if d != f:
                piece["valid_from"], p["valid_from"] = d, TAG
            if n + 1 < len(bounds):
                piece["valid_to"], p["valid_to"] = _day(bounds[n + 1], -1), TAG
            rows.append(piece)
            provs.append(p)
    return (pd.DataFrame(rows, columns=cur.columns).reset_index(drop=True),
            pd.DataFrame(provs, columns=prov.columns).reset_index(drop=True))


def finish(c, pack: dict) -> dict:
    """After the last derive: rows no action opens take ``change_reason``; a derived termination stays only when
    the person's last action is a withdrawal. Counts."""
    h = pack.get("history") or {}
    if h.get("mode") not in ("intervals", "rows"):
        return {}
    out = {"change_reason": 0, "rehires": 0, "without_event_reason": 0}
    starts = _starts(c, pack)
    for table in h.get("split") or {}:
        df = c.data.get(table)
        if df is None or "event_reason" not in df.columns:
            continue
        for src, reason in (h.get("change_reason") or {}).items():
            if src in starts and reason:
                opened = set(map(tuple, starts[src][["person_id", "valid_from"]].values.tolist()))
                hit = pd.Series([(p, d) in opened for p, d in zip(df["person_id"], df["valid_from"])], index=df.index)
                out["change_reason"] += c.fill(table, "event_reason", pd.Series(str(reason), index=df.index)
                                               .where(hit, ""), TAG)
        out["without_event_reason"] += int((c.data[table]["event_reason"] == "").sum())
    ev, emp = c.data.get("employment_event"), c.data.get("employment")
    if ev is not None and emp is not None and len(ev) and len(emp):
        last = ev[ev["valid_from"] != ""].sort_values("valid_from", kind="stable").groupby("person_id").last()
        status = last["employment_status"].to_dict()
        left = {p for p, g in ev.sort_values("valid_from", kind="stable").groupby("person_id")
                if (g["employment_status"] == WITHDRAWN).any()}
        out["rehires"] = sum(1 for p in left if status.get(p) != WITHDRAWN)
        pv = c.prov["employment"]
        for f in ("termination_date", "termination_reason"):
            drop = (emp["person_id"].map(lambda p: status.get(p) != WITHDRAWN)
                    & pv[f].astype(str).str.startswith("derived:"))
            emp.loc[drop, f] = ""
            pv.loc[drop, f] = ""
    return out


def collapse(df: pd.DataFrame, by: str, start: str, seq: str) -> pd.DataFrame:
    """Effective-dated rows (an SF EmpJob history) back to intervals: sorted by key, start and seq, each closed
    the day before the key's next start (the inverse of ``slices``; used to prove the round trip)."""
    df = df.assign(__s__=pd.to_numeric(df[seq], errors="coerce")).sort_values([by, start, "__s__"], kind="stable")
    ends = df.groupby(by, sort=False)[start].transform(lambda s: pd.Series(close(s.tolist()), index=s.index))
    return df.drop(columns="__s__").assign(valid_from=df[start], valid_to=ends)


def sap_intervals(recs: list[tuple[str, dict, dict]], key: list[str], constraint: int, begin: str = "BEGDA",
                  end: str = "ENDDA") -> tuple[list[tuple[str, dict, dict]], dict]:
    """Effective-dated rows (ISO dates) as SAP infotype records, the other way from ``slices`` (slice P1.4): per
    ``key``, one record a day (the day's last: SAP keeps one record of a time-constraint 1 or 2 infotype a day),
    ENDDA the record's own end clipped to the day before the next BEGDA (no overlap), an open end 9999-12-31, and a
    record equal to the one before it and adjacent joined to it. ``recs``: (key, record, provenance) in order, the
    same-day ones in seq order. Constraint 1 counts the gaps (SAP wants none; filling one would invent a record)."""
    out: list[tuple[str, dict, dict]] = []
    n = {"rows_in": len(recs), "same_day": 0, "clipped": 0, "joined": 0, "gaps": 0}
    groups: dict[tuple, list[tuple[str, dict, dict]]] = {}
    for item in recs:
        groups.setdefault(tuple(item[1].get(k, "") for k in key), []).append(item)
    for items in groups.values():
        dated = sorted((x for x in items if x[1].get(begin)), key=lambda x: x[1][begin])
        out.extend(x for x in items if not x[1].get(begin))  # nothing to date it by: kept as it is
        days: dict[str, tuple[str, dict, dict]] = {}
        for x in dated:
            n["same_day"] += x[1][begin] in days
            days[x[1][begin]] = x
        kept = [(k, dict(r), dict(p)) for k, r, p in days.values()]
        for i, (_, r, p) in enumerate(kept):
            own = r.get(end) or OPEN_END
            nxt = _day(kept[i + 1][1][begin], -1) if i + 1 < len(kept) else OPEN_END
            if r.get(end) and nxt < own:  # an explicit end past the next start: an overlap
                n["clipped"] += 1
            if min(own, nxt) != r.get(end):
                r[end], p[end] = min(own, nxt), TAG
        prev: Optional[tuple[str, dict, dict]] = None
        for x in kept:
            r = x[1]
            if prev is not None:
                same = {k: v for k, v in prev[1].items() if k not in (begin, end)} == \
                       {k: v for k, v in r.items() if k not in (begin, end)}
                after = _after(prev[1][end])
                if same and after == r[begin]:
                    prev[1][end], prev[2][end] = r[end], TAG
                    n["joined"] += 1
                    continue
                if constraint == 1 and after is not None and after < r[begin]:
                    n["gaps"] += 1
            out.append(x)
            prev = x
    n["rows_out"] = len(out)
    return out, n
