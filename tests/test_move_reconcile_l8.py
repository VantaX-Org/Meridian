"""Slice L8: reconciliation by catalogue key and Edm type, the per-record report, the before-image and the undo plan.

Synthetic catalogue and rows only: two made-up sets shaped like SF's (an effective-dated person set that is not
deletable, and a deletable person set keyed without a date)."""
import pandas as pd

from api.services.migration import instance_move as im
from api.services.migration import reconcile as rc
from sap.successfactors import catalogue

EDMX = """<?xml version="1.0"?>
<edmx:Edmx xmlns:edmx="http://schemas.microsoft.com/ado/2007/06/edmx"
  xmlns:sap="http://www.successfactors.com/edm/sap"><edmx:DataServices><Schema Namespace="SFOData">
 <EntityType Name="ToyJob"><Key><PropertyRef Name="userId"/><PropertyRef Name="startDate"/></Key>
  <Property Name="userId" Type="Edm.String" sap:filterable="true"/>
  <Property Name="startDate" Type="Edm.DateTime"/>
  <Property Name="grade" Type="Edm.Decimal"/>
  <Property Name="title" Type="Edm.String"/>
  <Property Name="lastModifiedDateTime" Type="Edm.DateTimeOffset" sap:upsertable="false"/>
 </EntityType>
 <EntityType Name="ToyPhone"><Key><PropertyRef Name="personIdExternal"/><PropertyRef Name="phoneType"/></Key>
  <Property Name="personIdExternal" Type="Edm.String"/>
  <Property Name="phoneType" Type="Edm.String"/>
  <Property Name="number" Type="Edm.String"/>
 </EntityType>
 <EntityContainer Name="EntityContainer">
  <EntitySet Name="ToyJob" EntityType="SFOData.ToyJob" sap:upsertable="true" sap:deletable="false"/>
  <EntitySet Name="ToyPhone" EntityType="SFOData.ToyPhone" sap:upsertable="true" sap:deletable="true"/>
 </EntityContainer></Schema></edmx:DataServices></edmx:Edmx>"""
CAT = catalogue(EDMX)


def _d(day: str) -> str:  # as the move sends it
    return im._odata_date(day)


SENT = [("USERID=u1|START_DATE=2020-01-01", {"userId": "u1", "startDate": _d("2020-01-01"), "grade": "10.00", "title": "A"}),
        ("USERID=u1|START_DATE=2022-01-01", {"userId": "u1", "startDate": _d("2022-01-01"), "grade": "11", "title": "B"}),
        ("USERID=u2|START_DATE=2021-06-01", {"userId": "u2", "startDate": _d("2021-06-01"), "grade": "5", "title": "C"})]
# as re-read with fromDate=1900-01-01 (ISO dates, decimals as SF writes them)
TARGET = [{"userId": "u1", "startDate": "2020-01-01", "grade": "10", "title": "A"},
          {"userId": "u1", "startDate": "2022-01-01", "grade": "11.0", "title": "B"},
          {"userId": "u2", "startDate": "2021-06-01", "grade": "5", "title": "X"}]


def test_history_rows_are_not_reported_missing():
    summary, rows = rc.reconcile_records("ToyJob", SENT, TARGET, CAT, {SENT[0][0]: {"status": "ok"}})
    assert summary["missing"] == 0 and summary["found"] == 3
    assert summary["history_rows_sent"] == 1 and summary["history_rows_found"] == 1
    assert summary["field_diffs"] == {"title": 1}  # dates and decimals compare by Edm type, not as text
    assert [r["diff_fields"] for r in rows] == [[], [], ["title"]]
    assert rows[0]["sent_status"] == "ok" and rows[1]["sent_status"] is None and all(r["found"] for r in rows)
    # what the old reconcile read (today's record only) reports the history row missing
    today = [TARGET[1], TARGET[2]]
    assert rc.reconcile_records("ToyJob", SENT, today, CAT)[0]["missing"] == 1


class FakeConn:
    def __init__(self, rows):
        self.rows, self.calls = rows, []

    def read_entity_set(self, entity, filter_expr=None, **kw):
        self.calls.append((entity, filter_expr, kw))
        return pd.DataFrame(self.rows)


def test_reread_asks_full_history_filtered_to_loaded_people():
    conn = FakeConn(TARGET)
    rc.reread(conn, "ToyJob", CAT, {"u2", "o'b"})
    assert conn.calls == [("ToyJob", "userId in 'o''b','u2'", {"from_date": "1900-01-01", "to_date": "9999-12-31"})]
    rc.reread(conn, "ToyPhone", CAT, None)
    assert conn.calls[-1] == ("ToyPhone", None, {})


def test_before_image_covers_only_the_planned_keys():
    target = TARGET + [{"userId": "u9", "startDate": "2019-01-01", "grade": "1", "title": "Z"}]
    img = rc.before_image("ToyJob", CAT, [SENT[0][1]], target)
    assert set(img) == {"u1"} and len(img["u1"]) == 2  # the whole person (a full purge restores all its slices)
    phones = [{"personIdExternal": "p1", "phoneType": "B", "number": "1"},
              {"personIdExternal": "p1", "phoneType": "H", "number": "2"}]
    img = rc.before_image("ToyPhone", CAT, [{"personIdExternal": "p1", "phoneType": "B"},
                                            {"personIdExternal": "p2", "phoneType": "B"}], phones)
    assert img == {"personIdExternal=p1|phoneType=B": [phones[0]], "personIdExternal=p2|phoneType=B": []}


def test_undo_plan_restores_deletes_and_lists_the_rest():
    keys, types = rc.keys_of(CAT, "ToyJob"), rc.types_of(CAT, "ToyJob")
    sent = [rc.sf_key(p, keys, types) for _, p in SENT] + ["userId=u3|startDate=2024-01-01"]
    images = {"u1": [TARGET[0]], "u2": [], "u3": []}  # u1 existed; u2 and u3 are new to the target
    job = rc.undo_plan("ToyJob", CAT, 3, sent, images)
    assert job["restore"] == {"purge_type": "full", "keys": ["u1"]} and job["delete"] == []
    assert job["not_undoable"][0]["reason"] == rc.NO_DELETE
    assert job["not_undoable"][0]["keys"] == [sent[2], sent[3]]  # a non-deletable set: listed, never guessed
    phone = rc.undo_plan("ToyPhone", CAT, 4, ["personIdExternal=p1|phoneType=B", "personIdExternal=p2|phoneType=B",
                                              "personIdExternal=p3|phoneType=B"],
                         {"personIdExternal=p1|phoneType=B": [{"personIdExternal": "p1", "phoneType": "B", "number": "1"}],
                          "personIdExternal=p2|phoneType=B": []})
    assert phone["restore"] == {"purge_type": "incremental", "keys": ["personIdExternal=p1|phoneType=B"]}
    assert phone["delete"] == ["personIdExternal=p2|phoneType=B"]
    assert phone["not_undoable"] == [{"reason": rc.NO_IMAGE, "keys": ["personIdExternal=p3|phoneType=B"]}]
    counts = rc.undo_counts(job)
    assert (counts["restore"], counts["delete"], counts["not_undoable"]) == (1, 0, 2)
    assert rc.undo_hash([job]) != rc.undo_hash([phone])


def test_undo_steps_whole_person_full_purge_then_deletes():
    job = rc.undo_plan("ToyJob", CAT, 3, ["userId=u1|startDate=2022-01-01"], {"u1": [
        {**TARGET[0], "lastModifiedDateTime": "2020-02-01T10:00:00"}]})
    phone = rc.undo_plan("ToyPhone", CAT, 4, ["personIdExternal=p2|phoneType=B"], {"personIdExternal=p2|phoneType=B": []})
    steps = rc.undo_steps([job, phone], {"ToyJob": {"u1": [{**TARGET[0], "lastModifiedDateTime": "x"}]}}, CAT)
    restore, delete = steps
    assert restore["method"] == "upsert" and restore["purge_type"] == "full" and restore["wave"] == 3
    (batch,) = restore["batches"]
    assert batch == [("userId=u1|startDate=2020-01-01",
                      {"userId": "u1", "startDate": _d("2020-01-01"), "grade": "10", "title": "A"})]  # not upsertable dropped
    assert im.batch_purges(restore, restore["batches"]) == ["full"]
    assert delete["method"] == "delete" and delete["wave"] == rc.DELETE_WAVE_BASE - 4
    assert delete["batches"] == [[("personIdExternal=p2|phoneType=B", {"path": "ToyPhone(personIdExternal='p2',phoneType='B')"})]]
    assert rc.key_path("ToyJob", "userId=u1|startDate=2020-01-01", CAT) == \
        "ToyJob(userId='u1',startDate=datetime'2020-01-01T00:00:00')"


class WriteConn:
    def __init__(self):
        self.sent = []

    def ping(self):
        return True

    def upsert(self, entity, records, purge_type, chunk_size, strict_isolate):
        self.sent.append(("upsert", entity, purge_type, len(records)))
        return [{"status": "ok", "http_code": 200, "message": ""} for _ in records]

    def delete(self, path):
        self.sent.append(("delete", path))
        return {"status": "ok", "http_code": 204, "message": ""}


def test_undo_steps_go_through_load_and_a_dry_run_sends_nothing():
    phone = rc.undo_plan("ToyPhone", CAT, 4, ["personIdExternal=p2|phoneType=B"], {"personIdExternal=p2|phoneType=B": []})
    steps = rc.undo_steps([phone], {}, CAT)
    conn = WriteConn()
    dry = im.load(steps, conn, im.MemoryStore(), dry_run=True)
    assert conn.sent == [] and dry["waves"][0]["steps"][0]["calls"] == {"DELETE": 1}
    live = im.load(steps, conn, im.MemoryStore(), dry_run=False)
    assert conn.sent == [("delete", "ToyPhone(personIdExternal='p2',phoneType='B')")]
    assert live["waves"][0]["steps"][0]["ok"] == 1


def test_undo_approval_never_matches_a_load_approval():
    assert rc.undo_approval_hash("r1", "h") != rc.undo_approval_hash("r2", "h")
    assert rc.undo_approval_hash("r1", "h").startswith("undo:")


def test_reread_filters_on_the_person_key_person_of_reads():
    cat = {"sets": {"Emp": {"type": "Emp", "effective_dated": False}},
           "types": {"Emp": {"keys": ["personIdExternal", "userId"],
                             "properties": {"personIdExternal": {"filterable": True}, "userId": {"filterable": True}}}}}
    conn = FakeConn([])
    people = rc.people_of(cat, "Emp", [{"personIdExternal": "p1", "userId": "u1"}])
    rc.reread(conn, "Emp", cat, people)
    assert people == {"u1"} and conn.calls[0][1] == "userId in 'u1'"
