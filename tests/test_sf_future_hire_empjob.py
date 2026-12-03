"""EMPEMPLOYMENT joins EmpJob in force today; a future hire, with no EmpJob in force yet, takes its
earliest future record (the pending hire assignment) instead of blank org fields."""
from datetime import date, timedelta

import pandas as pd

from sap.ddic import dictionary_for_system


class _Fake:
    """SF semantics: without fromDate an effective-dated set returns only the record in force today."""

    def __init__(self, data):
        self.data = data

    def read_entity_set(self, entity, select=None, from_date=None, **kw):
        today = date.today().isoformat()
        rows = [r for r in self.data.get(entity, []) if from_date or "endDate" not in r
                or r["startDate"] <= today <= r["endDate"]]
        return pd.DataFrame([{k: v for k, v in r.items() if select is None or k in select} for r in rows])


def test_future_hire_takes_its_pending_empjob_and_current_keys_are_unchanged(monkeypatch):
    import api.services.source_design as sd
    from api.services.connectivity_manager import ConnectivityManager
    day = lambda n: (date.today() + timedelta(days=n)).isoformat()
    job = dict(endDate="9999-12-31", department="D1", location="L1", jobCode="J1", seqNumber=1)
    data = {
        "EmpEmployment": [{"userId": "CUR", "personIdExternal": "P1", "startDate": "2020-01-01"},
                          {"userId": "NEW", "personIdExternal": "P2", "startDate": day(12)}],
        "EmpJob": [
            {**job, "userId": "CUR", "startDate": "2020-01-01", "endDate": day(-31), "company": "OLD"},
            {**job, "userId": "CUR", "startDate": day(-30), "company": "KZA"},
            {**job, "userId": "CUR", "startDate": day(30), "company": "LATER"},  # future change: not today's
            {**job, "userId": "NEW", "startDate": day(12), "company": "KBW"},
            {**job, "userId": "NEW", "startDate": day(40), "company": "KNA"},
        ],
    }
    monkeypatch.setattr(sd, "latest_snapshot_id", lambda *_: None)
    monkeypatch.setattr(ConnectivityManager, "_sf_entity_model", staticmethod(
        lambda _c, ent: ({k for r in data.get(ent, []) for k in r}, {}) if ent in data else f"{ent} absent"))
    cm = object.__new__(ConnectivityManager)
    cm.session = None
    frames, _ = ConnectivityManager._extract_successfactors(
        cm, _Fake(data), ["employee_central"], dictionary_for_system("successfactors"), None)
    emp = frames["EMPEMPLOYMENT"].set_index("EMPEMPLOYMENT.USERID")
    assert len(emp) == 2  # one row per employment, never one per job record
    assert emp.loc["CUR", "EMPEMPLOYMENT.COMPANY"] == "KZA"
    assert emp.loc["NEW", "EMPEMPLOYMENT.COMPANY"] == "KBW"
    assert emp.loc["NEW", "EMPEMPLOYMENT.DEPARTMENT"] == "D1"
    assert emp.loc["NEW", "EMPEMPLOYMENT.JOB_START_DATE"] == day(12)
