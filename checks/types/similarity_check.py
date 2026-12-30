"""Near-duplicate records: names that differ only by a typo, word order or
spacing inside the same block (country + postal code for partners, material
group + type for materials). Exact duplicates are uniqueness_check's job; this
finds the ones a key comparison misses ('ACME ENGINEERING' / 'ACME ENGINERING').

Deterministic: names are compared as legal-form-free, punctuation-free keys
with sorted words, by difflib ratio >= ``threshold`` (default 0.9). Two names
with different numbers are never near-duplicates (M10X20 vs M10X25, Branch 1 vs
Branch 2), and keys shorter than 5 characters are not compared. Identical names
are left to the exact rule only when one exists (``exact_rule: true``, the ND
rules); otherwise they are reported here too. Records in a block larger than
``max_block`` are not compared, so they leave the population (never counted as
passing) and are reported as skipped.

``blocks()`` and ``near_pairs()`` are shared with the match pipeline
(workers/tasks/run_match.py), so a candidate pair there is found exactly as here.

With ``compare_to`` the check works on one record instead: ``field`` and the
``compare_to`` column of the same row should name the same thing (a job code's
title and the title of the role it is mapped to). The record fails when fewer
than ``threshold`` (default 0.5) of the shorter name's words appear in the
other name; a word matches another that equals it or starts with it ('rep' and
'representative'). It flags for a person to judge and never proposes a fix."""

from collections.abc import Hashable
from difflib import SequenceMatcher
from itertools import combinations

import pandas as pd

from checks.base import BaseCheck, Evaluation, is_blank


def _key(s: pd.Series) -> pd.Series:
    from checks.value_placement import _LEGAL_FORMS, fold
    t = fold(s).str.replace(_LEGAL_FORMS, " ", regex=True)
    return t.map(lambda v: " ".join(sorted(v.split())) if isinstance(v, str) else "")


def blocks(df: pd.DataFrame, field: str, block_by: list[str],
           max_block: int) -> tuple[list[pd.Index], list[pd.Index]]:
    """Group comparable records by ``block_by``. Returns (kept, oversized) blocks.

    A record is comparable when ``field`` and every block field are populated and its
    compact name key has at least 5 characters. Blocks larger than ``max_block`` are
    returned separately: their records are not compared, so callers report them."""
    from checks.value_placement import name_key
    populated = ~is_blank(df[field])
    for c in block_by:
        populated &= ~is_blank(df[c])
    scope = populated & (name_key(df[field]).fillna("").str.len() >= 5)
    # fillna: rows with a blank block field are already excluded via scope below, but the
    # join itself runs over the whole frame first and NA breaks the join before that mask applies.
    # Joined column-wise (str.cat), not row by row: the same "A|B" keys, as "str" like before.
    parts = [df[c].astype("string").fillna("").str.strip().str.upper() for c in block_by]
    group = ((parts[0].str.cat(parts[1:], sep="|") if len(parts) > 1 else parts[0]).astype("str")
             if block_by else pd.Series("", index=df.index))
    kept: list[pd.Index] = []
    oversized: list[pd.Index] = []
    for _, idx in group[scope].groupby(group[scope]).groups.items():
        (oversized if len(idx) > max_block else kept).append(idx)
    return kept, oversized


def near_pairs(df: pd.DataFrame, field: str, groups: list[pd.Index], threshold: float,
               exact_elsewhere: bool = False) -> list[tuple[Hashable, Hashable, float]]:
    """Index pairs inside each group whose names score >= ``threshold``.

    Names with different numbers never pair. Identical compact keys score 1.0, or are
    skipped when ``exact_elsewhere`` (an exact-duplicate rule reports them)."""
    from checks.value_placement import name_key
    # plain dicts: a Series lookup per pair costs more than the comparison itself.
    # Only rows in the groups: dicts over a whole 10M-row frame would cost GBs.
    names = df[field].loc[pd.Index([i for g in groups for i in g])]
    key_s = _key(names)
    compact = name_key(names).fillna("").to_dict()  # the exact-duplicate rule's own key
    digits = key_s.str.replace(r"[^0-9]", "", regex=True).to_dict()
    key = key_s.to_dict()
    out: list[tuple[Hashable, Hashable, float]] = []
    for idx in groups:
        for a, b in combinations(idx, 2):
            ka, kb = compact[a], compact[b]
            if digits[a] != digits[b] or (ka == kb and exact_elsewhere):
                continue  # other numbers, other things; identical names: the exact rule's
            if ka == kb:
                score = 1.0
            else:
                sm = SequenceMatcher(None, key[a], key[b])
                # cheap upper bounds first: skip the real ratio() scan when either
                # says the pair can't reach threshold
                score = (sm.ratio()
                         if sm.real_quick_ratio() >= threshold and sm.quick_ratio() >= threshold
                         else 0.0)
            if score >= threshold:
                out.append((a, b, score))
    return out


class SimilarityCheck(BaseCheck):
    check_class = "similarity_check"
    default_dimension = "uniqueness"

    def columns(self) -> list[str]:
        ev, other = self.rule.get("evidence_key"), self.rule.get("compare_to")
        return ([self.rule["field"]] + list(self.rule.get("block_by") or []) + ([ev] if ev else [])
                + ([other] if other else []))

    def evaluate(self, df: pd.DataFrame) -> Evaluation:
        r = self.rule
        if r.get("compare_to"):
            return self._compare(df)
        threshold, max_block = float(r.get("threshold", 0.9)), int(r.get("max_block", 300))
        kept, oversized = blocks(df, r["field"], list(r.get("block_by") or []), max_block)
        # Records in an oversized block are not compared: unknown, not clean, so out of scope.
        scope = pd.Series(df.index.isin([i for g in kept for i in g]), index=df.index)
        failing = pd.Series(False, index=df.index)
        ev_col = r.get("evidence_key") or r["field"]  # evidence_key: show this column's values, not the compared (personal) field
        pairs: list[list[str]] = []
        hit: set[Hashable] = set()
        for a, b, _ in near_pairs(df, r["field"], kept, threshold, bool(r.get("exact_rule"))):
            hit.update((a, b))
            if len(pairs) < 20:
                pairs.append([str(df.at[a, ev_col]), str(df.at[b, ev_col])])
        failing |= df.index.isin(list(hit))
        # Populated names whose key is under 5 characters (often 2-4 character CJK names) are not compared:
        # counted, so they are never silently missing.
        from checks.value_placement import name_key
        filled = ~is_blank(df[r["field"]])
        for c in r.get("block_by") or []:
            filled &= ~is_blank(df[c])
        too_short = int((filled & (name_key(df[r["field"]]).fillna("").str.len() < 5)).sum())
        return Evaluation(scope, failing, {"near_duplicate_pairs": pairs,
                                           "records_too_short_to_compare": too_short,
                                           "blocks_skipped_too_large": len(oversized),
                                           "records_not_compared": sum(len(g) for g in oversized),
                                           "threshold": threshold})

    def _compare(self, df: pd.DataFrame) -> Evaluation:
        """Each record's ``field`` against its own ``compare_to``: too few shared words fails."""
        from checks.value_placement import fold
        a, b, threshold = self.rule["field"], self.rule["compare_to"], float(self.rule.get("threshold", 0.5))
        scope = ~is_blank(df[a]) & ~is_blank(df[b])
        words = [fold(df[c]).fillna("").map(lambda v: {w for w in v.split() if len(w) > 1}) for c in (a, b)]
        score = pd.Series([_shared(x, y) for x, y in zip(*words)], index=df.index)
        failing = scope & (score < threshold)
        pairs = [[str(df.at[i, a]), str(df.at[i, b])] for i in df.index[failing][:20]]
        return Evaluation(scope, failing, {"differing_names": pairs, "threshold": threshold})


def _shared(x: set[str], y: set[str]) -> float:
    """Share of the shorter word set found in the other, a word matching one it equals or prefixes."""
    small, big = sorted((x, y), key=len)
    if not small:
        return 1.0
    hit = sum(any(w == v or (min(len(w), len(v)) >= 3 and (w.startswith(v) or v.startswith(w))) for v in big)
              for w in small)
    return hit / len(small)
