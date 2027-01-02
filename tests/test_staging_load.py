"""Migration Cockpit staging writer with a mocked RFC connection: discovery, dry run and load."""
import pandas as pd

from api.services.migration import staging_load as sl
from sap.base import SAPConnectorError

STG = "/1LT/DSXYZ000001"


def _dfies(*fields):
    return {"DFIES_TAB": [{"FIELDNAME": n, "KEYFLAG": "X" if k else "", "DATATYPE": t, "LENG": ln, "DECIMALS": 0}
                          for n, k, t, ln in fields]}


class Conn:
    def __init__(self, params=("IV_TABNAME", "IT_DATA", "IV_TESTRUN", "ET_RETURN"), ret=()):
        self.params = params
        self.ret = list(ret)
        self.calls = []

    def call(self, fn, **kw):
        self.calls.append((fn, kw))
        if fn == "DDIF_FIELDINFO_GET":
            t = kw["TABNAME"]
            if t == sl.MAPPING_TABLE:
                return _dfies(("MANDT", True, "CLNT", 3), ("OBJ", True, "CHAR", 40), ("STRUCT", True, "CHAR", 30),
                              ("TAB", False, "CHAR", 30))
            if t == STG:
                return _dfies(("MANDT", True, "CLNT", 3), (".INCLUDE", False, "", 0), ("MATNR", True, "CHAR", 40),
                              ("MAKTX", False, "CHAR", 5))
            raise SAPConnectorError("NOT_FOUND")
        if fn == "RFC_GET_FUNCTION_INTERFACE":
            if kw["FUNCNAME"] != "Z_LOAD":
                raise SAPConnectorError("FU_NOT_FOUND")
            return {"PARAMS": [{"PARAMETER": p} for p in self.params]}
        return {"ET_RETURN": self.ret}

    def read_table_full(self, table, fields, key_fields, where=None):
        return pd.DataFrame([{"MANDT": "100", "OBJ": "Z_MATERIAL", "STRUCT": "S_MARA", "TAB": STG},
                             {"MANDT": "100", "OBJ": "Z_OTHER", "STRUCT": "S_X", "TAB": "/1LT/DSGONE"}])


def test_discover_reads_mapping_and_confirms_tables():
    found = sl.discover(Conn())
    assert found["available"]
    assert list(found["tables"]) == [STG]  # /1LT/DSGONE is not in DDIC
    assert [f.name for f in found["tables"][STG]] == ["MANDT", "MATNR", "MAKTX"]
    assert len(sl.discover(Conn(), "z_material")["mapping"]) == 1


def test_discover_without_mapping_table():
    class NoMap(Conn):
        def call(self, fn, **kw):
            raise SAPConnectorError("NOT_FOUND")
    assert sl.discover(NoMap()) == {"available": False, "mapping": [], "tables": {}}


def test_suggest_and_validate():
    fields = sl.discover(Conn())["tables"]
    assert sl.suggest({"MARA": ["MATNR", "X"], "LFA1": ["LIFNR"]}, fields) == {"MARA": STG}
    df = pd.DataFrame({"MATNR": ["M1", "", "M3"], "MAKTX": ["ok", "toolong", "a\tb"], "EXTRA": [1, 2, 3]})
    r = sl.validate(df, fields[STG])
    assert r["unknown_columns"] == ["EXTRA"] and r["missing_keys"] == []
    assert r["blank_keys"] == {"MATNR": 1} and r["too_long"] == {"MAKTX": 1}
    assert r["tab_or_newline_values"] == 1 and not r["ok"]
    assert sl.validate(pd.DataFrame({"MAKTX": ["a"]}), fields[STG])["missing_keys"] == ["MATNR"]


def test_rows_of():
    df = pd.DataFrame({"MATNR": ["M1", None], "MAKTX": ["a", "b"]})
    assert sl.rows_of(df, ["MATNR", "MAKTX"]) == ["MATNR\tMAKTX", "M1\ta", "\tb"]


GOOD = pd.DataFrame({"MATNR": ["M1", "M2"], "MAKTX": ["a", "b"]})


def _fields():
    return sl.fields_of(Conn(), STG)


def test_load_refuses_invalid_without_calling_function():
    c = Conn()
    r = sl.load(c, "Z_LOAD", STG, pd.DataFrame({"MATNR": [""], "MAKTX": ["a"]}), _fields(), testrun=False)
    assert r["status"] == "refused" and r["reason"] == "validation"
    assert not [x for x in c.calls if x[0] == "Z_LOAD"]


def test_load_refuses_missing_function_or_interface():
    assert sl.load(Conn(), "Z_NONE", STG, GOOD, _fields(), testrun=False)["reason"] == "interface"
    assert sl.load(Conn(params=("IV_TABNAME",)), "Z_LOAD", STG, GOOD, _fields(), testrun=False)["reason"] == "interface"


def test_testrun_needs_iv_testrun():
    r = sl.load(Conn(params=("IV_TABNAME", "IT_DATA")), "Z_LOAD", STG, GOOD, _fields(), testrun=True)
    assert r["status"] == "skipped" and r["reason"] == "no_testrun"


def test_testrun_and_write():
    c = Conn()
    r = sl.load(c, "Z_LOAD", STG, GOOD, _fields(), testrun=True)
    assert r["status"] == "checked" and r["rows"] == 0
    fn, kw = c.calls[-1]
    assert fn == "Z_LOAD" and kw["IV_TESTRUN"] == "X" and kw["IV_TABNAME"] == STG
    assert kw["IT_DATA"] == [{"WA": "MATNR\tMAKTX"}, {"WA": "M1\ta"}, {"WA": "M2\tb"}]
    w = sl.load(c, "Z_LOAD", STG, GOOD, _fields(), testrun=False)
    assert w["status"] == "written" and w["rows"] == 2 and c.calls[-1][1]["IV_TESTRUN"] == ""


def test_error_message_means_not_written():
    c = Conn(ret=[{"TYPE": "S", "MESSAGE": "ok"}, {"TYPE": "E", "MESSAGE": "duplicate key"}])
    r = sl.load(c, "Z_LOAD", STG, GOOD, _fields(), testrun=False)
    assert r["status"] == "error" and r["rows"] == 0 and r["messages"][1]["message"] == "duplicate key"


# ── P1.2: documented mapping columns, batches, writer, target guard, SAP HCM target map ──

class DocConn(Conn):
    """/1LT/DS_MAPPING with the columns SAP's synonym procedure reads (SYS_ID, MT_ID, COBJ_IDENT, STRUCT_IDENT,
    STAGING_TAB) and a second /1LT/DS value in a column that is not STAGING_TAB."""

    def call(self, fn, **kw):
        if fn == "DDIF_FIELDINFO_GET" and kw["TABNAME"] == sl.MAPPING_TABLE:
            return _dfies(("SYS_ID", True, "CHAR", 30), ("MT_ID", True, "CHAR", 3), ("COBJ_IDENT", True, "CHAR", 40),
                          ("STRUCT_IDENT", True, "CHAR", 40), ("STAGING_TAB", False, "CHAR", 30),
                          ("NOTE", False, "CHAR", 40))
        if fn == "DDIF_FIELDINFO_GET" and kw["TABNAME"] == "/1LT/DSXYZ000002":
            return _dfies(("MATNR", True, "CHAR", 40))
        return super().call(fn, **kw)

    def read_table_full(self, table, fields, key_fields, where=None):
        return pd.DataFrame([
            {"SYS_ID": "S", "MT_ID": "001", "COBJ_IDENT": "Z_MATERIAL", "STRUCT_IDENT": "S_MARA", "STAGING_TAB": STG,
             "NOTE": "/1LT/DSXYZ000002"},
            {"SYS_ID": "S", "MT_ID": "001", "COBJ_IDENT": "Z_OTHER", "STRUCT_IDENT": "Z_MATERIAL",
             "STAGING_TAB": "/1LT/DSXYZ000002", "NOTE": ""}])


def test_discover_uses_documented_columns():
    found = sl.discover(DocConn())
    assert sorted(found["tables"]) == [STG, "/1LT/DSXYZ000002"]
    one = sl.discover(DocConn(), "Z_MATERIAL")  # COBJ_IDENT only, not STRUCT_IDENT of the second row
    assert len(one["mapping"]) == 1 and list(one["tables"]) == [STG]  # NOTE's /1LT/DS value is not a table


def test_load_in_batches_each_with_the_field_row():
    c = Conn()
    df = pd.DataFrame({"MATNR": ["M1", "M2", "M3"], "MAKTX": ["a", "b", "c"]})
    r = sl.load(c, "Z_LOAD", STG, df, _fields(), testrun=False, batch_size=2)
    sent = [kw["IT_DATA"] for fn, kw in c.calls if fn == "Z_LOAD"]
    assert r["status"] == "written" and r["rows"] == 3 and r["batches"] == 2
    assert sent == [[{"WA": "MATNR\tMAKTX"}, {"WA": "M1\ta"}, {"WA": "M2\tb"}], [{"WA": "MATNR\tMAKTX"}, {"WA": "M3\tc"}]]


def test_batch_error_stops_and_counts_rows_written_before():
    class Second(Conn):
        n = 0

        def call(self, fn, **kw):
            if fn == "Z_LOAD":
                self.n += 1
                self.calls.append((fn, kw))
                return {"ET_RETURN": [{"TYPE": "E", "MESSAGE": "x"}] if self.n == 2 else []}
            return super().call(fn, **kw)

    df = pd.DataFrame({"MATNR": ["M1", "M2", "M3", "M4", "M5"], "MAKTX": ["a"] * 5})
    c = Second()
    r = sl.load(c, "Z_LOAD", STG, df, _fields(), testrun=False, batch_size=2)
    assert r["status"] == "error" and r["rows"] == 2 and r["batches"] == 2  # the third batch is never sent


def test_function_module_writer_is_a_staging_writer():
    c = Conn()
    w: sl.StagingWriter = sl.FunctionModuleWriter(c, "Z_LOAD", batch_size=1)
    r = w.write(STG, GOOD, _fields(), testrun=True)
    assert r["status"] == "checked" and r["batches"] == 2 and r["rows"] == 0
    assert all(kw["IV_TESTRUN"] == "X" for fn, kw in c.calls if fn == "Z_LOAD")


def test_target_refusal():
    src = {"id": "a", "host": "h1", "client": "100", "sysnr": "00"}
    tgt = {"id": "b", "host": "h2", "client": "100", "sysnr": "00", "environment": "QAS", "migration_target": True}
    assert sl.target_refusal(src, tgt, write=True) is None
    assert "production" in sl.target_refusal(src, {**tgt, "environment": "PRD"}, write=True)
    assert "production" in sl.target_refusal(src, {**tgt, "environment": "prd"}, write=False)
    assert "not flagged" in sl.target_refusal(src, {**tgt, "migration_target": False}, write=True)
    assert sl.target_refusal(src, {**tgt, "migration_target": False}, write=False) is None
    assert "same system" in sl.target_refusal(src, {**tgt, "id": "a"}, write=False)


def test_sap_hcm_target_map_names_are_in_the_ddic_and_the_model():
    from api.services.migration import mapping_packs as mp
    from sap.ddic import get_dictionary

    tmap = mp._target_file("sap_hcm")
    d, model = get_dictionary("ecc6"), mp.canonical()["tables"]
    for name, spec in tmap["entities"].items():
        ent = spec.get("entity", name)
        assert d.table(ent) is not None, ent
        assert set(spec["fields"]) <= set(d.table(ent).fields), ent
        assert set(spec["fields"].values()) <= set(model[spec["from"]]["fields"]), ent


def test_canonical_to_sap_hcm_rows_to_staging_dry_and_test_run():
    """Source PA0002 -> canonical -> SAP HCM target rows -> the staging table sharing their fields -> test run."""
    from api.services.migration import mapping_packs as mp

    pack = {**mp.shipped()["sap_hcm_infotypes"], "target": "sap_hcm", "targets": {}, "value_maps": {}}
    src = {"PA0002": pd.DataFrame({"PERNR": ["00000001"], "BEGDA": ["20200101"], "ENDDA": ["99991231"],
                                   "VORNA": ["Ann"], "NACHN": ["Example"]})}
    rows = mp.apply(pack, src)["rows"]["PA0002"]
    df = pd.DataFrame([rec for _, rec, _ in rows])
    assert df.loc[0, "PERNR"] == "00000001" and df.loc[0, "NACHN"] == "Example"

    stg = "/1LT/DSXYZ000009"
    fields = [sl.StagingField("MANDT", True, "CLNT", 3), sl.StagingField("PERNR", True, "NUMC", 8),
              sl.StagingField("BEGDA", True, "DATS", 8), sl.StagingField("ENDDA", False, "DATS", 8),
              sl.StagingField("VORNA", False, "CHAR", 40), sl.StagingField("NACHN", False, "CHAR", 40)]
    staging = {stg: fields, STG: _fields()}
    assert sl.suggest({"PA0002": list(df.columns)}, staging) == {"PA0002": stg}
    assert sl.validate(df, fields)["ok"]

    class Fake(Conn):
        def call(self, fn, **kw):
            if fn == "RFC_GET_FUNCTION_INTERFACE":
                return {"PARAMS": [{"PARAMETER": p} for p in self.params]}
            return super().call(fn, **kw)

    c = Fake()
    r = sl.FunctionModuleWriter(c, "Z_LOAD").write(stg, df, fields, testrun=True)
    assert r["status"] == "checked"
    head = c.calls[-1][1]["IT_DATA"][0]["WA"].split("\t")
    assert {"PERNR", "BEGDA", "VORNA", "NACHN"} <= set(head)


def test_dates_and_times_in_ddic_form():
    f = [sl.StagingField("D", True, "DATS", 8), sl.StagingField("T", False, "TIMS", 6)]
    df = pd.DataFrame({"D": ["2020-01-31", "20200201"], "T": ["13:05:00", ""]})
    assert sl.rows_of(df, ["D", "T"], f) == ["D\tT", "20200131\t130500", "20200201\t"]
    assert sl.validate(df, f)["too_long"] == {}


# ── the route's worker: guards run before any write ──

class _Rows:
    def __init__(self, row, rows=()):
        self.row = row
        self.rows = list(rows)

    def fetchone(self):
        return self.row

    def fetchall(self):
        return self.rows

    def mappings(self):
        return self

    def first(self):
        return self.row

    def scalar(self):
        return self.row


class _Session:
    """The worker's session: the run, its systems, the target's stored rules and nothing else."""

    def __init__(self, systems, rules=()):
        self.systems = systems
        self.rules = list(rules)  # sf_target_rules rows (set, rules, metadata_hash, params, gaps, generated_at)
        self.updates = []
        self.staging_filled = None  # the run's last dry run (migration_runs.staging_filled)

    def execute(self, sql, params=None):
        from types import SimpleNamespace
        q = str(sql)
        if q.startswith("UPDATE"):
            self.updates.append(params)
            return _Rows(None)
        if "SELECT staging_filled" in q:
            return _Rows(self.staging_filled)
        if "migration_runs" in q:
            return _Rows(SimpleNamespace(status="analysed", dest_system_id="tgt", source_system_id="src"))
        if "sf_target_rules" in q:
            return _Rows(None, self.rules)
        if "config_snapshots" in q or "ddic_snapshots" in q:
            return _Rows(None, [])
        return _Rows(self.systems.get(params["s"]))

    def commit(self):
        pass


def _route_work(monkeypatch, target_env, ping=True, rules=()):
    import contextlib
    import uuid

    import api.services.golden_writeback as gw
    import api.services.migration.export as ex
    import workers.db as wdb
    from api.routes import staging_load as route

    systems = {"src": {"id": "src", "host": "h1", "client": "100", "sysnr": "00"},
               "tgt": {"id": "tgt", "host": "h2", "client": "100", "sysnr": "00", "migration_target": True,
                       "environment": target_env, "write_credential": True, "write_username": "MERIDIAN_WRITE"}}
    session = _Session(systems, rules)
    monkeypatch.setattr(wdb, "get_sync_engine", lambda: None)
    monkeypatch.setattr(wdb, "tenant_session", lambda e, t: contextlib.nullcontext(session))
    monkeypatch.setattr(ex, "load_run_tables", lambda s, run: ({"MARA": GOOD}, None))
    conn = Conn()
    conn.ping = lambda: ping
    conn.close = lambda: None
    opened = []
    monkeypatch.setattr(gw, "connect_system", lambda s, t, sid: opened.append(sid) or conn)
    # a test run or load logs on with the target's write credential (api/services/write_credential.py)
    monkeypatch.setattr("api.services.write_credential.write_params", lambda s, t, sid, credential="sap": {
        "system_type": "ecc", "user": "MERIDIAN_WRITE", "target": str(sid)})
    monkeypatch.setattr("api.services.connectivity_manager.connect_sap_system",
                        lambda st, p: opened.append(p["target"]) or conn)
    # the live-write gate on the fake session: live write-back on, no sandbox, the systems above, the run's approval
    # by a second user bound to the target as it is, a lock nobody else holds
    from api.config import settings
    from api.services import live_write_gate as gate
    monkeypatch.setattr(settings, "live_writeback_enabled", True)
    monkeypatch.setattr("api.services.sandbox.held_back_sync", lambda *a, **k: False)
    monkeypatch.setattr(gate, "target_row", lambda s, t, sid: systems.get(str(sid)))
    monkeypatch.setattr(gate, "run_lock", lambda *a, **k: contextlib.nullcontext())
    monkeypatch.setattr(gate, "load_approval", lambda s, t, run, sha=None: gate.Approval(
        "approved", "approver", sha, {"tgt": gate.fingerprint(systems["tgt"])}))
    work = lambda *a, **k: route._work(*a, **{"starter": "starter", "path": "function_module", **k})  # noqa: E731
    work.session = session
    return work, conn, opened, uuid.uuid4()


def test_route_refuses_prd_target_before_connecting(monkeypatch):
    import pytest

    from api.services.live_write_gate import LiveWriteRefused

    work, conn, opened, rid = _route_work(monkeypatch, "PRD")
    with pytest.raises(LiveWriteRefused) as e:
        work("t", rid, None, {}, "load")
    assert e.value.status == 409 and "production" in e.value.detail and opened == []
    assert work("t", rid, None, {}, "dry")["ok"]  # the dry run reads metadata only, and is allowed


def test_route_stops_on_failed_preflight(monkeypatch):
    import pytest

    from api.services.live_write_gate import LiveWriteRefused

    work, conn, opened, rid = _route_work(monkeypatch, "QAS", ping=False)
    with pytest.raises(LiveWriteRefused) as e:
        work("t", rid, None, {}, "test")
    assert e.value.status == 502 and not [c for c in conn.calls if c[0] == "Z_LOAD"]


def test_route_load_test_runs_then_writes(monkeypatch):
    from api.config import settings

    monkeypatch.setattr(settings, "staging_load_function", "Z_LOAD")
    work, conn, opened, rid = _route_work(monkeypatch, "QAS")
    dry = work("t", rid, None, {}, "dry")
    work.session.staging_filled = {"sha256": dry["rows_sha256"]}  # what the dry run kept and the approver saw
    out = work("t", rid, None, {}, "load")
    assert [r["status"] for r in out["results"]] == ["written"]
    assert [kw["IV_TESTRUN"] for fn, kw in conn.calls if fn == "Z_LOAD"] == ["X", ""]
    assert out["rows_sha256"] == dry["rows_sha256"] and out["finish"] == {"committed": True, "rolled_back": False}


def test_route_load_refuses_rows_other_than_the_approved(monkeypatch):
    """The approval names the rows' sha256; a load whose rows hash differently sends nothing."""
    import pytest

    from api.config import settings
    from api.services.live_write_gate import LiveWriteRefused

    monkeypatch.setattr(settings, "staging_load_function", "Z_LOAD")
    work, conn, opened, rid = _route_work(monkeypatch, "QAS")
    work.session.staging_filled = {"sha256": "0" * 64}
    with pytest.raises(LiveWriteRefused) as e:
        work("t", rid, None, {}, "load")
    assert e.value.status == 409 and "differs from what was approved" in e.value.detail
    assert not [c for c in conn.calls if c[0] == "Z_LOAD"]
