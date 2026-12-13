"""Read-only source connectors. File connector: real files on disk and a stubbed minio client. SQL: a real SQLite
engine (so the SQL runs), no Postgres/MySQL/SQL Server/Oracle server. See docs/connectors/capability-matrix.md."""

import io
import json
from types import SimpleNamespace

import pandas as pd
import pytest

from api.config import settings
from api.services.connectors import (ConnectorError, FileConnector, SQLConnector, WritebackDisabled, map_to_object,
                                     open_connector)
from api.services.connectors.sql import check_select_only, paginate
from api.services.crypto import encrypt_api_key


@pytest.fixture
def drop(tmp_path):
    (tmp_path / "bp.csv").write_text("PARTNER,NAME1,N\n1,Acme,5\n2,Beta,6\n3,Gamma,7\n")
    (tmp_path / "bp.tsv").write_text("PARTNER\tNAME1\n1\tAcme\n")
    (tmp_path / "bp.json").write_text(json.dumps([{"PARTNER": "1", "NAME1": "A"}]))
    (tmp_path / "bp.ndjson").write_text('{"PARTNER":"1"}\n{"PARTNER":"2"}\n')
    df = pd.DataFrame({"PARTNER": ["1", "2"], "AMT": [1.5, 2.5]})
    df.to_parquet(tmp_path / "bp.parquet")
    df.to_excel(tmp_path / "bp.xlsx", index=False)
    (tmp_path / "x.bin").write_bytes(b"\0")
    return tmp_path


def test_file_formats_roundtrip(drop):
    c = FileConnector({"root": str(drop)})
    assert c.ping()
    assert set(c.list_objects()) == {"bp.csv", "bp.tsv", "bp.json", "bp.ndjson", "bp.parquet", "bp.xlsx"}
    assert len(c.read("bp.csv")) == 3 and len(c.read("bp.tsv")) == 1 and len(c.read("bp.json")) == 1
    assert len(c.read("bp.ndjson")) == 2 and len(c.read("bp.parquet")) == 2 and len(c.read("bp.xlsx")) == 2


def test_file_pagination_and_schema(drop):
    c = FileConnector({"root": str(drop)})
    assert len(c.read("bp.csv", 2, 1)) == 2
    assert [len(p) for p in c.pages("bp.csv", 2)] == [2, 1]
    assert c.infer_schema("bp.parquet") == {"PARTNER": "string", "AMT": "float"}
    assert c.infer_schema("bp.xlsx")["AMT"] == "float"


def test_file_rejects_traversal_and_bad_type(drop):
    c = FileConnector({"root": str(drop / "sub")}) if False else FileConnector({"root": str(drop)})
    with pytest.raises(ConnectorError):
        c.read("../outside.csv")
    with pytest.raises(ConnectorError):
        c.read("x.bin")


def test_s3_uses_get_and_list_only(monkeypatch):
    calls = []

    class FakeResp:
        def read(self):
            return b"A,B\n1,2\n"

        def close(self): ...
        def release_conn(self): ...

    class FakeMinio:
        def __init__(self, endpoint, access_key, secret_key, secure):
            calls.append(("init", endpoint, secret_key))

        def bucket_exists(self, b):
            return True

        def list_objects(self, b, prefix, recursive):
            return [SimpleNamespace(object_name="in/a.csv"), SimpleNamespace(object_name="in/readme.md")]

        def get_object(self, b, n):
            calls.append(("get", b, n))
            return FakeResp()

    import minio
    monkeypatch.setattr(minio, "Minio", FakeMinio)
    cfg = {"root": "s3://bkt/in", "endpoint": "h:9000", "access_key": "k",
           "secret_key_enc": encrypt_api_key("s3cret", "jwt")}
    c = FileConnector(cfg, "jwt")
    assert calls[0] == ("init", "h:9000", "s3cret")
    assert c.ping() and c.list_objects() == ["in/a.csv"]
    assert c.read("in/a.csv").to_dict("records") == [{"A": "1", "B": "2"}]


@pytest.fixture
def db(tmp_path):
    import sqlite3
    p = tmp_path / "t.db"
    con = sqlite3.connect(p)
    con.execute("create table but000 (partner text, name1 text)")
    con.executemany("insert into but000 values (?,?)", [(str(i), f"n{i}") for i in range(10)])
    con.commit()
    con.close()
    return str(p)


def test_sql_reads_and_paginates(db):
    c = SQLConnector({"dialect": "sqlite", "database": db, "queries": {"top": "select partner from but000 where partner > '3'"}})
    assert c.ping()
    assert "but000" in c.list_objects() and "top" in c.list_objects()
    assert len(c.read("but000")) == 10
    assert c.read("but000", 3, 8)["partner"].tolist() == ["8", "9"]
    assert [len(p) for p in c.pages("but000", 4)] == [4, 4, 2]
    assert len(c.read("top")) == 6
    assert c.infer_schema("but000") == {"partner": "string", "name1": "string"}
    with pytest.raises(ConnectorError):
        c.read("nope; drop table but000")
    assert len(c.read("but000")) == 10


@pytest.mark.parametrize("bad", [
    "delete from t", "select 1; drop table t", "insert into t values (1)", "update t set a=1",
    "with x as (delete from t returning *) select * from x", "select * into t2 from t", "exec sp_x",
    "select 1 /* ok */; select 2", "-- hi\ndrop table t", "create table t(a int)",
])
def test_select_allow_list_refuses(bad):
    with pytest.raises(ConnectorError):
        check_select_only(bad)


def test_select_allow_list_accepts_and_ignores_literals():
    assert check_select_only("SELECT 'drop; table' AS a -- delete\nFROM t;") .startswith("SELECT")
    check_select_only("with a as (select 1) select * from a")


def test_pagination_sql_per_dialect():
    assert "LIMIT 5 OFFSET 10" in paginate("postgresql", "select 1", 5, 10)
    assert "LIMIT 5 OFFSET 10" in paginate("mysql", "select 1", 5, 10)
    assert "ORDER BY (SELECT NULL) OFFSET 10 ROWS FETCH NEXT 5 ROWS ONLY" in paginate("mssql", "select 1", 5, 10)
    o = paginate("oracle", "select 1 from dual", 5, 10)
    assert "OFFSET 10 ROWS FETCH NEXT 5 ROWS ONLY" in o and " AS mx_q" not in o
    assert paginate("oracle", "select 1", 0, 0) == "select 1"


def test_sql_password_decrypted_never_in_errors():
    c = SQLConnector({"dialect": "postgresql", "host": "127.0.0.1", "port": 1, "database": "d", "username": "u",
                      "password_enc": encrypt_api_key("hunter2", "jwt")}, "jwt")
    assert c._engine.url.password == "hunter2"
    assert not c.ping()
    with pytest.raises(ConnectorError) as e:
        c.query("select 1")
    assert "hunter2" not in str(e.value)
    with pytest.raises(ConnectorError):
        SQLConnector({"dialect": "db2"})


def test_write_refused_when_flag_off(drop, monkeypatch):
    c = FileConnector({"root": str(drop)})
    monkeypatch.setattr(settings, "live_writeback_enabled", False)
    with pytest.raises(WritebackDisabled):
        c.write("bp.csv", [])
    monkeypatch.setattr(settings, "live_writeback_enabled", True)
    with pytest.raises(NotImplementedError):  # on: still no connector writes
        c.write("bp.csv", [])


def test_map_to_object_and_registry(drop):
    m = map_to_object(["partner", "name1", "junk"], "BUT000", {"junk": "TYPE"})
    assert m["mapping"]["partner"] == "PARTNER" and m["mapping"]["junk"] == "TYPE"
    assert m["unmapped_columns"] == ["name1"]
    with pytest.raises(ConnectorError):
        map_to_object(["a"], "NOPE_TABLE")
    assert isinstance(open_connector("file", {"root": str(drop)}), FileConnector)
    with pytest.raises(ConnectorError):
        open_connector("ftp", {})
