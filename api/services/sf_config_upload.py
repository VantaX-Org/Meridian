"""SuccessFactors configuration that no OData set serves, taken as uploaded files.

The Recruit-to-Hire mapping, business rules, their Business Configuration triggers and the Position to Requisition
mapping live only in admin screens. Each kind is one canonical table of the SF dictionary; a file of that kind must
carry exactly the table's columns (Meridian's own names, case and spacing ignored). The rows become ``TABLE.FIELD``
columns, so the rules on those tables run on the upload like on any extraction.
"""
import pandas as pd

from sap.ddic import get_dictionary

# kind: (table, module whose rules read it, label). ``EXPECTED`` rows are added blank when a file leaves them out:
# the admin tool lists every target field, so a row that is not there is a field that is not mapped.
KINDS: dict[str, tuple[str, str, str]] = {
    "r2h_mapping": ("R2H_MAPPING", "recruiting_onboarding", "Recruit-to-Hire or Onboarding data mapping"),
    "rules": ("SF_RULE", "employee_central", "Business rules"),
    "rule_conditions": ("SF_RULE_CONDITION", "employee_central", "Business rule If lines"),
    "event_triggers": ("SF_EVENT_TRIGGER", "employee_central", "Business Configuration rule triggers"),
    "position_requisition_mapping": ("POS_REQ_MAPPING", "recruiting_onboarding", "Position to Requisition mapping"),
}
EXPECTED: dict[str, list[dict[str, str]]] = {
    "R2H_MAPPING": [{"TARGET_ELEMENT": "jobInfo", "TARGET_FIELD": f} for f in ("department", "division", "job-title")],
    "POS_REQ_MAPPING": [{"POSITION_FIELD": "employeeClass"}],
}


def _norm(v: object) -> str:
    """'Target field', 'target_field' and 'TARGET-FIELD' read alike; so do jobTitle and job-title as values."""
    return "".join(ch for ch in str(v).lower() if ch.isalnum())


def layout(kind: str) -> list[str]:
    table = KINDS[kind][0]
    t = get_dictionary("s4hana").table(table)
    if t is None:
        raise LookupError(f"{table} (upload kind {kind}) is not in the s4hana dictionary")
    return list(t.fields)


def kinds() -> list[dict]:
    """Every kind with its columns, for the upload screen and the column template."""
    return [{"kind": k, "table": t, "module": m, "label": label, "columns": layout(k)}
            for k, (t, m, label) in KINDS.items()]


def check(kind: str, df: pd.DataFrame) -> tuple[pd.DataFrame | None, dict]:
    """The file as ``TABLE.FIELD`` columns, or None with what is wrong with its columns."""
    table = KINDS[kind][0]
    cols = layout(kind)
    by_norm = {_norm(c): c for c in cols}
    rename = {c: by_norm[_norm(c)] for c in df.columns if _norm(c) in by_norm}
    missing = [c for c in cols if c not in rename.values()]
    unknown = [str(c) for c in df.columns if c not in rename]
    problems = {k: v for k, v in (("missing", missing), ("unknown", unknown)) if v}
    if problems:
        return None, problems
    df = df.rename(columns=rename)[cols]
    # one space for every run of tabs, line breaks and spaces: a rule body copied from the editor reads as one line
    df = df.map(lambda v: " ".join(v.split()) if isinstance(v, str) else v)
    df = df[df.fillna("").astype(str).apply(lambda s: s.str.strip()).ne("").any(axis=1)]  # blank lines of an export
    if df.empty:
        return None, {"empty": True}
    have = df.fillna("").astype(str).map(_norm)
    extra = [row for row in EXPECTED.get(table, [])
             if not (have[list(row)] == pd.Series({k: _norm(v) for k, v in row.items()})).all(axis=1).any()]
    df = pd.concat([df, pd.DataFrame(extra, columns=cols)], ignore_index=True)
    return df.rename(columns={c: f"{table}.{c}" for c in cols}), {"rows": len(df), "added": len(extra)}


if __name__ == "__main__":
    out, info = check("r2h_mapping", pd.DataFrame({"target element": ["jobInfo"], "Target_Field": ["position"],
                                                   "SOURCE_OBJECT": ["jobrequisition"], "source field": ["jobRole"]}))
    assert out is not None and info == {"rows": 4, "added": 3}, info
    assert set(out["R2H_MAPPING.TARGET_FIELD"]) == {"position", "department", "division", "job-title"}
    assert check("rules", pd.DataFrame({"RULE_ID": ["R"], "X": ["y"]}))[1] == {
        "missing": ["BASE_OBJECT", "SCENARIO", "BODY"], "unknown": ["X"]}
