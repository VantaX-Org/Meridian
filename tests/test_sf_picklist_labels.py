"""Every picklist-coded SF field comes with its label text (defaultValue, then en_US, then any locale),
and a position's org codes bring their FO objects. Synthetic values only; no system is contacted."""
import math

from sap.ddic import dictionary_for_system
from sap.successfactors import org_context_tables, picklist_option


def test_picklist_option_keeps_every_locale_and_picks_en_us_before_others():
    rec = {"PickListV2_id": "ecEmplStatus", "externalCode": "A", "optionId": 101.0,
           "label_de_DE": "Aktiv", "label_en_US": "Active", "label_localized": "Active"}
    assert picklist_option(rec) == {"picklist": "ecEmplStatus", "optionId": "101", "externalCode": "A",
                                    "label": "Active", "labels": {"de_DE": "Aktiv", "en_US": "Active"},
                                    "source": "mdf"}
    rec = {"PickListV2_id": "x", "externalCode": "T", "optionId": math.nan,
           "label_en_US": " ", "label_defaultValue": None, "label_pt_BR": "Terminado"}
    got = picklist_option(rec)
    assert (got["optionId"], got["label"], got["labels"]) == ("", "Terminado", {"pt_BR": "Terminado"})
    assert picklist_option({"PickListV2_id": "x", "externalCode": "Z"})["label"] is None


def test_discovery_stores_labels_of_every_option():
    import pandas as pd
    from types import SimpleNamespace
    from workers.tasks import run_discovery
    import api.services.source_design as sd

    stored, selects = {}, []

    class Conn:
        def metadata(self, ent):
            raise RuntimeError("skip")

        def read_entity_set(self, name, select=None, filter_expr=None):
            selects.append(select)
            return pd.DataFrame([{"PickListV2_id": "contractType", "externalCode": "P", "status": "A",
                                  "label_en_US": "Permanent"}])

    orig_store, orig_snap = run_discovery._store_config, sd.store_snapshot
    run_discovery._store_config = lambda s, t, sid, m, table, recs: stored.__setitem__(table, recs)
    sd.store_snapshot = lambda *a, **k: {}
    try:
        run_discovery._discover_successfactors(SimpleNamespace(), "t", "s", "snap", Conn())
    finally:
        run_discovery._store_config, sd.store_snapshot = orig_store, orig_snap
    assert selects == [None]  # every property, so the label_* texts arrive
    assert stored["PICKLIST_OPTION"] == [{"picklist": "contractType", "optionId": "", "externalCode": "P",
                                          "label": "Permanent", "labels": {"en_US": "Permanent"}, "source": "mdf"}]


class _Fake:
    def __init__(self, data):
        self.data = data

    def read_entity_set(self, entity, select=None, **kw):
        import pandas as pd
        rows = self.data.get(entity, [])
        return pd.DataFrame([{k: v for k, v in r.items() if select is None or k in select} for r in rows])


class _Session:
    def __init__(self, options):
        self.options = options

    def execute(self, *a, **k):
        return self

    def first(self):
        return (self.options,)


def test_extract_puts_label_beside_every_picklist_code(monkeypatch):
    import api.services.source_design as sd
    from api.services.connectivity_manager import ConnectivityManager
    data = {"EmpJob": [{"userId": "U1", "startDate": "2024-01-01", "seqNumber": 1, "emplStatus": "101",
                        "contractType": "P"}],
            "EmpEmployment": [{"userId": "U1", "personIdExternal": "P1"}]}
    monkeypatch.setattr(sd, "latest_snapshot_id", lambda *_: None)
    monkeypatch.setattr(ConnectivityManager, "_sf_entity_model", staticmethod(
        lambda _c, ent: ({k for r in data.get(ent, []) for k in r}, {}) if ent in data else f"{ent} absent"))
    cm = object.__new__(ConnectivityManager)
    # tenant picklist ids differ from the canonical ones: the unique-code fallback still labels them
    cm.session = _Session([
        {"picklist": "ecEmplStatus", "optionId": "101", "externalCode": "A", "label": "Active"},
        {"picklist": "ecContractType", "optionId": "", "externalCode": "P", "label": "Permanent"},
    ])
    frames, _ = ConnectivityManager._extract_successfactors(
        cm, _Fake(data), ["performance_goals"], dictionary_for_system("successfactors"), "sys-1")
    job = next(f for f in frames.values() if any(c.endswith(".STATUS") for c in f.columns)
               and any(c.endswith(".CONTRACT_TYPE") for c in f.columns))
    status = next(c for c in job.columns if c.endswith(".STATUS"))
    contract = next(c for c in job.columns if c.endswith(".CONTRACT_TYPE"))
    assert job[status].tolist() == ["A"]
    assert job[f"{status}_LABEL"].tolist() == ["Active"]
    assert job[f"{contract}_LABEL"].tolist() == ["Permanent"]


def test_position_org_codes_bring_their_fo_objects():
    got = org_context_tables(dictionary_for_system("successfactors"), {"POSITION"})
    assert {"FOCOMPANY", "FODEPARTMENT", "FOCOSTCENTER", "FOJOBCODE"} <= got
