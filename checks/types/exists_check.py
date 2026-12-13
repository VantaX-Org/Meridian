"""A reference to another master record must point at one that exists — and,
with ``target_when``, is still active: a vendor's head office (LFB1.LNRZE →
LFA1.LIFNR, not flagged for deletion), a BOM component (STPO.IDNRK → MARA),
a fixed bin (MLGT → LAGP on warehouse, storage type and bin).

The runner resolves the target set from the extracted target table (read in
full; a partial read is never judged) and passes it as ``_target_values``.
Blank references are out of scope — null_check owns required fields.

With ``negate: true`` the check is inverted: the key must *not* exist in the
target (a secondary cost element whose number is already a G/L account).

With ``target_since`` (a date field of the target) and ``as_of_field`` (the
record's own date), a history record dated before the start of the target's
current record is out of scope: the target was read as it stands today, so its
state on that earlier date is unknown (EmpJob history against Foundation
Objects read current only)."""

import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc

from checks.base import BaseCheck, Evaluation, is_blank


def key_of(df: pd.DataFrame, cols: list[str]) -> pd.Series:
    parts = [df[c].astype("string").str.strip().fillna("") for c in cols]
    out = parts[0]
    for p in parts[1:]:
        out = out + "|" + p
    return out


def _arrow_keys(df: pd.DataFrame, cols: list[str]) -> pa.Array | pa.ChunkedArray:
    return pa.array(key_of(df, cols)).cast(pa.large_string())


def target_keys(df: pd.DataFrame, cols: list[str]) -> pa.Array | pa.ChunkedArray:
    """The distinct keys of a target table as one Arrow array. A Python set (or
    ``Series.isin`` over one) costs a Python object per key: gigabytes on a
    multi-million-row target, where the Arrow hash lookup stays in native buffers."""
    return pc.unique(_arrow_keys(df, cols))


class ExistsCheck(BaseCheck):
    check_class = "exists_check"
    default_dimension = "consistency"

    def columns(self) -> list[str]:
        return list(self.rule.get("fields") or [self.rule["field"]])

    def optional_columns(self) -> list[str]:
        return super().optional_columns() + ([self.rule["as_of_field"]] if self.rule.get("as_of_field") else [])

    def evaluate(self, df: pd.DataFrame) -> Evaluation:
        cols = self.columns()
        populated = pd.Series(True, index=df.index)
        for c in cols:
            # an all-zero string is the NUMC initial value (KNVP.PARNR 0000000000): no reference
            populated &= ~is_blank(df[c]) & ~df[c].astype("string").str.strip().str.fullmatch(r"0+").fillna(False)
        target = self.rule.get("_target_values")
        if target is None:
            target = pa.array([], pa.large_string())
        since, as_of = self.rule.get("_target_since"), self.rule.get("as_of_field")
        if since is not None and len(since) and as_of in df.columns:
            populated &= ~(pd.to_datetime(df[as_of], errors="coerce", utc=True) < key_of(df, cols).map(since))
        found = pc.is_in(_arrow_keys(df, cols), value_set=target).to_numpy(zero_copy_only=False)
        missing = pd.Series(~found, index=df.index)
        if self.rule.get("require_key_overlap") and len(target) and not (populated & ~missing).any():
            # no source key matches any target key at all: the keys mean different things in
            # this system (MBEW.BWKEY is the company code under company-code valuation, not the
            # plant), so the rule does not apply instead of failing every record
            populated = pd.Series(False, index=df.index)
        if self.rule.get("negate"):
            missing = ~missing
        return Evaluation(populated, populated & missing,
                          {"target": f"{self.rule['target_table']}.{'+'.join(self.rule['target_fields'])}",
                           "target_records": len(target)})
