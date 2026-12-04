"""A field the data shows to be decided by another one must follow it: a
steward accepted a mined dependency (field_dependencies, profile page) such as
"MARC.DISPO determines MARC.EKGRP" as a check.

The expected value of ``field`` is the most common one among the records
sharing the same ``determinant`` value; a record holding another value fails.
Blank determinants are out of scope.

A learned rule (``LR-``) carries ``allowed``: the mapping frozen when a person
approved it. Only its determinant values are in scope.

``determinant`` may be a list of columns (a learned two-column rule, A and B
decide C): its value is the stripped values joined with "|", and a record is
in scope only when every determinant column is filled."""

import pandas as pd

from checks.base import BaseCheck, Evaluation, is_blank


class DependencyCheck(BaseCheck):
    check_class = "dependency_check"
    default_dimension = "consistency"

    def _dets(self) -> list[str]:
        d = self.rule["determinant"]
        return list(d) if isinstance(d, list) else [d]

    def columns(self) -> list[str]:
        return [*self._dets(), self.rule["field"]]

    def evaluate(self, df: pd.DataFrame) -> Evaluation:
        dets = self._dets()
        a = df[dets[0]].astype("string").str.strip()
        for d in dets[1:]:
            a = a + "|" + df[d].astype("string").str.strip()
        b = df[self.rule["field"]].astype("string").str.strip().fillna("")
        populated = pd.concat([~is_blank(df[d]) for d in dets], axis=1).all(axis=1)
        allowed: dict[str, list[str]] | None = self.rule.get("allowed")
        if allowed:
            pairs = {f"{k}\x1f{v}" for k, vs in allowed.items() for v in vs}
            scope = populated & a.isin(list(allowed))
            failing = scope & ~(a.fillna("") + "\x1f" + b).isin(pairs)
            return Evaluation(scope, failing, {"determinant": self.rule["determinant"], "groups": len(allowed),
                                               "frozen": True})
        # ponytail: expected mapping follows the data's majority each run; learned rules freeze it in ``allowed``
        expected = b[populated].groupby(a[populated]).agg(lambda s: s.value_counts().index[0])
        failing = populated & b.ne(a.map(expected).astype("string").fillna(""))
        return Evaluation(populated, failing, {"determinant": self.rule["determinant"],
                                               "groups": int(expected.size)})
