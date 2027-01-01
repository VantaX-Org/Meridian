"""A code a record names must be in force in the destination on the record's own date (slice L2, target rules
generated from a SuccessFactors destination, sap/sf_target_rules.py). The code list is the destination's own, read
live (sap/sf_target.target_values): each code's effective-dated rows with their status.

The rows reach the check in the rule as ``_codes``: [{code, start, end, status, attrs}], ISO dates. A code is in
force on a date when one of its rows starts on or before it, ends on or after it (or is open) and is active (status
A, or no status). A record with a blank date is judged against every active row.

Modes (``mode``):

- ``reference`` (default): ``field`` names a code in force on ``as_of_field``.
- ``pair``: ``pair_field``, when filled, holds what the code's row in force holds in ``attribute``
  (EmpJob.emplStatus against FOEventReason.emplStatus of the record's eventReason). A code not in force, or a row
  without the attribute, is out of scope: ``reference`` owns the first, the read the second.
- ``first``: per ``group_by``, the record with the earliest ``as_of_field``; its ``pair_field`` (else the attribute of
  its code's row in force) must be one of ``allowed_values`` (the first EmpJob record is a hire).

Blank codes are out of scope (null_check owns required fields). With no ``_codes`` the rule is not evaluated."""

import pandas as pd

from checks.base import BaseCheck, Evaluation, is_blank

ACTIVE = "A"


def iso_day(s: pd.Series) -> pd.Series:
    """The ISO day (YYYY-MM-DD) of ISO text or an OData V2 ``/Date(ms)/`` value; blank otherwise."""
    t = s.astype("string").str.strip().fillna("")
    ms = pd.to_numeric(t.str.extract(r"^/Date\((-?\d+)", expand=False), errors="coerce")
    odata = pd.to_datetime(ms, unit="ms", errors="coerce").dt.strftime("%Y-%m-%d")
    return odata.fillna(t.where(t.str.match(r"^\d{4}-\d{2}-\d{2}"), "").str[:10]).fillna("")


class InForceCheck(BaseCheck):
    check_class = "in_force_check"
    default_dimension = "consistency"

    def columns(self) -> list[str]:
        r = self.rule
        return list(dict.fromkeys([r["field"], *([r["pair_field"]] if r.get("mode") == "pair" else []),
                                   *(r.get("group_by") or []), *([r["as_of_field"]] if r.get("mode") == "first" else [])]))

    def optional_columns(self) -> list[str]:
        r = self.rule
        return super().optional_columns() + [c for c in (r.get("as_of_field"), r.get("pair_field")) if c]

    def _row_in_force(self, df: pd.DataFrame) -> pd.DataFrame:
        """Per record (by position ``i``), the attrs of its code's first active row in force on its date: columns
        i, found (bool) and attr (text or None)."""
        r = self.rule
        rows = pd.DataFrame(r["_codes"], columns=["code", "start", "end", "status", "attrs"])
        rows = rows[rows["status"].fillna(ACTIVE) == ACTIVE]
        as_of = r.get("as_of_field")
        day = iso_day(df[as_of]) if as_of and as_of in df.columns else pd.Series("", index=df.index)
        rec = pd.DataFrame({"i": range(len(df)), "code": df[r["field"]].astype("string").str.strip().fillna("").values,
                            "d": day.values})
        m = rec.merge(rows, on="code", how="inner")
        start, end = m["start"].fillna("").astype(str).str[:10], m["end"].fillna("").astype(str).str[:10]
        m = m[(m["d"] == "") | ((start <= m["d"]) & ((end == "") | (end >= m["d"])))]
        attr = r.get("attribute")
        m = m.assign(attr=m["attrs"].map(lambda a: (a or {}).get(attr) if attr else None)).drop_duplicates("i")
        out = rec[["i"]].merge(m[["i", "attr"]], on="i", how="left", indicator=True)
        return out.assign(found=out["_merge"] == "both").drop(columns="_merge")

    def evaluate(self, df: pd.DataFrame) -> Evaluation | None:
        r = self.rule
        if r.get("_codes") is None:
            return None
        field, mode = r["field"], r.get("mode", "reference")
        populated = ~is_blank(df[field])
        hit = self._row_in_force(df).set_index("i").reindex(range(len(df)))
        found = pd.Series(hit["found"].fillna(False).astype(bool).values, index=df.index)
        attr = pd.Series(hit["attr"].values, index=df.index).astype("string").str.strip()
        if mode == "reference":
            return Evaluation(populated, ~found, {"code_rows": len(r["_codes"])}, invalid_values_field=field)
        own = df[r["pair_field"]].astype("string").str.strip() if r.get("pair_field") in df.columns \
            else pd.Series(pd.NA, index=df.index, dtype="string")
        if r.get("_aliases"):  # {optionId: code}: a legacy picklist value sent as its option id
            own = own.replace(r["_aliases"])
        if mode == "pair":
            scope = populated & found & ~is_blank(own) & attr.notna() & (attr != "")
            return Evaluation(scope, (own != attr).fillna(False), {"attribute": r.get("attribute")}, invalid_values_field=r["pair_field"])
        # first: the earliest record per group
        groups = df[r["group_by"]].astype("string").apply(lambda s: s.str.strip()).fillna("").agg("|".join, axis=1)
        when = iso_day(df[r["as_of_field"]])
        order = pd.DataFrame({"g": groups, "d": when.where(when != "", "9999-99-99")}).sort_values(["g", "d"], kind="stable")
        first = pd.Series(False, index=df.index)
        first[order.index[~order["g"].duplicated()]] = True
        value = own.where(~is_blank(own), attr)
        scope = first & (groups != "") & value.notna() & (value != "")
        allowed = {str(v) for v in r.get("allowed_values") or []}
        return Evaluation(scope, ~value.isin(allowed).fillna(False), {"allowed_values": sorted(allowed)})
