"""An SF org code is extracted with its FO object (name, description, country), like SAP's ORG_CONTEXT."""
from sap.ddic import dictionary_for_system
from sap.successfactors import org_context_tables


def test_employment_org_codes_bring_their_fo_objects():
    d = dictionary_for_system("successfactors")
    got = org_context_tables(d, {"EMPEMPLOYMENT"})
    assert {"FOCOMPANY", "FOBUSINESSUNIT", "FODIVISION", "FODEPARTMENT", "FOLOCATION",
            "FOCOSTCENTER", "FOPAYGROUP", "FOJOBCODE"} <= got
    assert d.table("FOCOMPANY").fields.get("NAME") is not None


def test_unknown_table_is_ignored():
    assert org_context_tables(dictionary_for_system("successfactors"), {"NOPE"}) == {"NOPE"}


class _Fake:
    def __init__(self, data):
        self.data = data

    def read_entity_set(self, entity, select=None, **kw):
        import pandas as pd
        rows = self.data.get(entity, [])
        return pd.DataFrame([{k: v for k, v in r.items() if select is None or k in select} for r in rows])


def test_extract_brings_fo_names_and_every_entity_property(monkeypatch):
    """A run whose rules never name FOCompany still reads it for EmpJob.company, and properties no dictionary maps come along."""
    import api.services.source_design as sd
    from api.services.connectivity_manager import ConnectivityManager
    data = {
        "EmpJob": [{"userId": "U1", "startDate": "2024-01-01", "seqNumber": 1, "company": "KZA",
                    "customString7": "Z1"}],
        "EmpEmployment": [{"userId": "U1", "personIdExternal": "P1"}],
        "FOCompany": [{"externalCode": "KZA", "name": "Komatsu South Africa", "country": "ZAF",
                       "startDate": "1900-01-01", "cust_region": "SADC"}],
    }
    monkeypatch.setattr(sd, "latest_snapshot_id", lambda *_: None)
    monkeypatch.setattr(ConnectivityManager, "_sf_entity_model", staticmethod(
        lambda _c, ent: ({k for r in data.get(ent, []) for k in r}, {}) if ent in data else f"{ent} absent"))
    cm = object.__new__(ConnectivityManager)
    cm.session = None
    frames, _ = ConnectivityManager._extract_successfactors(
        cm, _Fake(data), ["performance_goals"], dictionary_for_system("successfactors"), None)
    fo = frames["FOCOMPANY"]
    assert fo["FOCOMPANY.NAME"].tolist() == ["Komatsu South Africa"]
    assert fo["FOCOMPANY.cust_region"].tolist() == ["SADC"]  # not in the dictionary, still extracted
    assert any(c.endswith(".customString7") for f in frames.values() for c in f.columns)
