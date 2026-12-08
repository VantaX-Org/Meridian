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
