"""Customer households and account hierarchies (pure functions over frames, no I/O).

- ``households``       customers sharing one normalised address AND one surname (KNA1.NAME1/STRAS/PSTLZ/LAND1).
                       Not duplicates: different people at one address. Equal full names are left to match.
- ``hierarchy_groups`` connected accounts from KNVH (KUNNR under HKUNNR) and KNVP partner functions
                       (payer RG, bill-to RE, sold-to AG pointing at another KUNN2). Each group reports its
                       root, depth and cycles. Only fields in sap/dictionaries are read.
"""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Optional

import pandas as pd

from api.services.merge_explain import fold, norm_person
from sap.deterministic.intl import postcode

MAX_HOUSEHOLD = 12  # more people than this at one address is a building or a depot, not a household
_PARENT_FUNCTIONS = frozenset({"RG", "RE", "AG"})  # payer, bill-to, sold-to: the account that carries the others
_NOT_SURNAME = re.compile(r"^(?:[a-z]|mr|mrs|ms|dr|prof|jr|sr)$")
_PO_BOX = re.compile(r"\b(?:p\s?o\s?box|postnet|private bag|pbag|locked bag)\b")


def surname(name: object) -> str:
    """Last name token: "Smith, John" and "J. Smith" both give "smith"; initials and titles never count."""
    raw = fold(name)
    if "," in raw:
        raw = raw.split(",")[0]
        toks = [t for t in re.findall(r"[a-z0-9]+", raw) if not _NOT_SURNAME.match(t)]
        return toks[-1] if toks else ""
    all_toks = re.findall(r"[a-z0-9]+", raw)
    toks = [t for t in all_toks if not _NOT_SURNAME.match(t)]
    return toks[-1] if toks and len(all_toks) >= 2 else ""  # a single token is a trading name, not "first last"


_STREET = {"st": "street", "str": "street", "rd": "road", "ave": "avenue", "av": "avenue", "dr": "drive",
           "ln": "lane", "ct": "court", "cres": "crescent", "blvd": "boulevard"}  # ponytail: English only; add per country


def _address_key(street: object, post: object, country: object) -> str:
    st = fold(street)
    if not st or _PO_BOX.search(st):
        return ""
    pc = postcode(post, country)
    return "" if not pc else f"{' '.join(sorted({_STREET.get(t, t) for t in re.findall(r'[a-z0-9]+', st)}))}|{pc}|{str(country or '').upper()}"


def households(df: pd.DataFrame, id_col: str = "KNA1.KUNNR", name_col: str = "KNA1.NAME1",
               street_col: str = "KNA1.STRAS", post_col: str = "KNA1.PSTLZ",
               country_col: str = "KNA1.LAND1") -> dict:
    """{"households": [{key, surname, members}], "oversized": n, "not_grouped": records without a usable address/surname}"""
    missing = [c for c in (id_col, name_col, street_col, post_col) if c not in df.columns]
    if missing:
        return {"status": "skipped", "reason": f"missing columns: {', '.join(missing)}"}
    country = df[country_col] if country_col in df.columns else pd.Series("", index=df.index)
    groups: dict[tuple[str, str], list[int]] = defaultdict(list)
    for i, (n, st, pc, c) in enumerate(zip(df[name_col], df[street_col], df[post_col], country)):
        a, sn = _address_key(st, pc, c), surname(n)
        if a and sn:
            groups[(a, sn)].append(i)
    out, oversized = [], 0
    for (a, sn), idx in groups.items():
        if len(idx) < 2:
            continue
        if len(idx) > MAX_HOUSEHOLD:
            oversized += 1
            continue
        names = {norm_person(str(df[name_col].iloc[i])) for i in idx}
        if len(names) == 1:
            continue  # the same person twice is a duplicate for run_match, not a household
        out.append({"key": a, "surname": sn, "members": [str(df[id_col].iloc[i]) for i in idx]})
    in_groups = sum(len(h["members"]) for h in out)
    return {"status": "complete", "households": out, "households_oversized_skipped": oversized,
            "members": in_groups}


def hierarchy_groups(knvh: Optional[pd.DataFrame] = None, knvp: Optional[pd.DataFrame] = None) -> dict:
    """Connected customer accounts. ``knvh`` has KUNNR, HKUNNR; ``knvp`` has KUNNR, PARVW, KUNN2 (column names
    bare or prefixed with the table). Each group: root (an account no one carries), members, depth, cycle flag."""
    def col(df: pd.DataFrame, name: str, table: str) -> pd.Series:
        return df[name] if name in df.columns else df[f"{table}.{name}"]

    parent: dict[str, set[str]] = defaultdict(set)  # child -> accounts that carry it
    kinds: dict[tuple[str, str], str] = {}
    if knvh is not None and len(knvh):
        for k, h in zip(col(knvh, "KUNNR", "KNVH").astype(str), col(knvh, "HKUNNR", "KNVH").astype(str)):
            if h.strip("0 ") and k != h:
                parent[k].add(h)
                kinds[(k, h)] = "hierarchy"
    if knvp is not None and len(knvp):
        for k, pf, o in zip(col(knvp, "KUNNR", "KNVP").astype(str), col(knvp, "PARVW", "KNVP").astype(str),
                            col(knvp, "KUNN2", "KNVP").astype(str)):
            if pf in _PARENT_FUNCTIONS and o.strip("0 ") and k != o:
                parent[k].add(o)
                kinds.setdefault((k, o), f"partner:{pf}")
    uf: dict[str, str] = {}

    def find(x: str) -> str:
        uf.setdefault(x, x)
        while uf[x] != x:
            uf[x] = uf[uf[x]]
            x = uf[x]
        return x

    for c, ps in parent.items():
        for p in ps:
            uf[find(c)] = find(p)
    comps: dict[str, set[str]] = defaultdict(set)
    for x in list(uf):
        comps[find(x)].add(x)

    def depth(n: str, seen: tuple[str, ...] = ()) -> int:
        ps = [p for p in parent.get(n, ()) if p not in seen]
        return 0 if not ps else 1 + max(depth(p, (*seen, n)) for p in ps)

    groups = []
    for members in comps.values():
        roots = sorted(m for m in members if not parent.get(m))
        groups.append({"root": roots[0] if roots else sorted(members)[0], "members": sorted(members),
                       "depth": max(depth(m) for m in members), "cycle": not roots,
                       "edges": sorted({f"{c}>{p}:{kinds[(c, p)]}" for c in members for p in parent.get(c, ())})})
    groups.sort(key=lambda g: (-len(g["members"]), g["root"]))
    return {"groups": groups, "accounts": len(uf), "cycles": sum(g["cycle"] for g in groups)}
