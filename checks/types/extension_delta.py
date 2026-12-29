"""A field that should agree across a record's org-level extensions, and does not.

A material is extended to plants (MARC), valuation areas (MBEW) and sales areas (MVKE); a
customer to company codes (KNB1, KNB5) and sales areas (KNVV). This check groups the rows
of one such table by the record key and compares ``field`` across the record's extensions:

* ``record_key``  columns identifying the record (MARC.MATNR; KNB1.KUNNR)
* ``org_keys``    columns naming the extension (MARC.WERKS; KNVV.VKORG, VTWEG, SPART)
* ``mode``        ``must_match``: every extension carries the same value; the extensions
                  off the most common value fail, and on a tie every extension fails
                  (nothing says which side is right). ``majority``: only a clear outlier
                  fails, i.e. when one value holds more than half of the extensions; a tie
                  or a spread without a majority is left alone
* ``allowed_by``  optional columns a legitimate difference follows (T001W.LAND1 for a
                  commodity code, MBEW.BWTAR for split valuation): extensions are compared
                  only within the same values of these columns
* ``deleted_field`` optional deletion flag (MARC.LVORM): a flagged extension is neither
                  compared nor blamed
* ``blank_is_value`` optional, for indicator fields (MARC.XCHPF): blank is a setting of its
                  own ("not batch managed"), compared as the value ``(blank)``

In scope: a live extension with a non-blank value (any value under ``blank_is_value``) whose record has at least one other live
extension with a value in the same ``allowed_by`` group. A record extended once is never in
scope. Each failing row is one extension, flagged once per rule. Samples carry
``majority_value``, ``majority_org_units`` and ``value_spread`` for the fix text.
Whole-group check: needs a complete extract."""

import pandas as pd

from checks.base import BaseCheck, Evaluation, is_blank
from checks.types.exists_check import key_of

EVIDENCE = ["majority_value", "majority_org_units", "value_spread"]
NO_MAJORITY = "no majority"
BLANK = "(blank)"
MAX_UNITS = 6  # org units listed per value before "+N more"


def _units(labels: list[str]) -> str:
    shown = ", ".join(labels[:MAX_UNITS])
    return shown + (f" +{len(labels) - MAX_UNITS} more" if len(labels) > MAX_UNITS else "")


class ExtensionDeltaCheck(BaseCheck):
    check_class = "extension_delta"
    default_dimension = "consistency"

    def __init__(self, rule: dict):
        super().__init__(rule)
        self._evidence: dict[str, pd.Series] = {}

    def columns(self) -> list[str]:
        r = self.rule
        cols = [r["field"], *r["record_key"], *r["org_keys"], *(r.get("allowed_by") or [])]
        if self._evidence:  # after evaluate: the evidence joins the samples
            cols += EVIDENCE
        return list(dict.fromkeys(cols))

    def optional_columns(self) -> list[str]:
        d = self.rule.get("deleted_field")
        return super().optional_columns() + ([d] if d else [])

    def evaluate(self, df: pd.DataFrame) -> Evaluation:
        r = self.rule
        mode = r.get("mode", "must_match")
        if mode not in ("must_match", "majority"):
            raise ValueError(f"extension_delta mode must be must_match or majority, not {mode!r}")
        self._evidence = {}
        value = df[r["field"]].astype("string").str.strip()
        if r.get("blank_is_value"):
            value = value.where(~is_blank(df[r["field"]]), BLANK)
            live = pd.Series(True, index=df.index)
        else:
            live = ~is_blank(df[r["field"]])
        for k in r["record_key"]:
            live &= ~is_blank(df[k])
        d = r.get("deleted_field")
        if d and d in df.columns:
            live &= is_blank(df[d])
        group = key_of(df, list(r["record_key"]) + list(r.get("allowed_by") or []))
        org = pd.Series([""] * len(df), index=df.index, dtype="string")
        for i, k in enumerate(r["org_keys"]):
            org = org + ("/" if i else "") + df[k].astype("string").str.strip().fillna("")

        lv = pd.DataFrame({"g": group[live], "v": value[live]})
        counts = lv.groupby(["g", "v"], sort=False).size().rename("n").reset_index()
        n_group = counts.groupby("g")["n"].sum()
        counts = counts.sort_values(["g", "n", "v"], ascending=[True, False, True])
        top = counts.groupby("g").head(2)
        first = top.groupby("g").nth(0).set_index("g")
        second_n = top.groupby("g")["n"].apply(lambda s: s.iloc[1] if len(s) > 1 else 0)
        tie = first["n"] == second_n.reindex(first.index).fillna(0)
        multi = n_group[n_group >= 2].index

        g_live = group.where(live)
        in_scope = live & g_live.isin(multi).fillna(False).astype(bool)
        modal = g_live.map(first["v"])
        tied = g_live.map(tie).fillna(False).astype(bool)
        off_mode = in_scope & (value != modal).fillna(False).astype(bool)
        if mode == "must_match":
            failing = off_mode | (in_scope & tied)
        else:  # a clear majority only: more than half the extensions agree
            clear = g_live.map(first["n"] * 2 > n_group.reindex(first.index)).fillna(False).astype(bool)
            failing = off_mode & clear

        # evidence for the failing records' groups only
        bad_groups = set(group[failing].unique())
        maj, maj_units, spread = {}, {}, {}
        if bad_groups:
            sub = pd.DataFrame({"g": group, "v": value, "o": org})[in_scope & group.isin(bad_groups)]
            for g, part in sub.groupby("g", sort=False):
                by_v = part.groupby("v", sort=False)["o"].apply(list)
                by_v = by_v.loc[sorted(by_v.index, key=lambda v: (-len(by_v[v]), v))]
                spread[g] = "; ".join(f"{v} at {_units(o)}" for v, o in by_v.items())
                if bool(tie.get(g, False)):
                    maj[g], maj_units[g] = NO_MAJORITY, ""
                else:
                    maj[g], maj_units[g] = by_v.index[0], _units(by_v.iloc[0])
        self._evidence = {"majority_value": group.map(maj), "majority_org_units": group.map(maj_units),
                          "value_spread": group.map(spread)}
        return Evaluation(in_scope, failing, {
            "records_compared": int(group[in_scope].nunique()),
            "records_with_delta": int(len(bad_groups)),
            "extensions_flagged": int(failing.sum()),
            "mode": mode,
        }, invalid_values_field=r["field"])

    def _result(self, df: pd.DataFrame, ev: Evaluation, key_cols, grain):
        if self._evidence:
            # object dtype first: an all-null numeric column (no group differs) cannot take "" under newer pandas
            df = df.assign(**{k: s.astype(object).where(s.notna(), "") for k, s in self._evidence.items()})
        return super()._result(df, ev, key_cols, grain)
