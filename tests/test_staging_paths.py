"""The three Migration Cockpit staging paths (slice C8), offline: no SAP, no SAP HANA, no driver.

* cockpit_file, the default: the approved workbook handed off as the Cockpit's own template file (check_handoff);
* hana_sql: parameterised INSERTs into the remote SAP HANA staging schema on a fake DB-API connection, with the
  defaults KBA 3588725 asks of a direct write, one transaction per load, for S/4HANA on premise and S/4HANA Cloud
  Public Edition (the schema SAP_COM_0678 connects);
* function_module: the legacy customer function module, off by default, registered with state customer.
Every write goes through the live-write gate with the approval bound to the rows' or the file's sha256.
"""
from __future__ import annotations

import contextlib
import uuid
from pathlib import Path

import pandas as pd
import pytest

from api.services import live_write_gate as gate
from api.services.migration import staging_hana as sh
from api.services.migration import staging_load as sl
from sap import interface_register as ir
from sap.base import SAPConnectorError

ROOT = Path(__file__).resolve().parents[1]
STG = "/1LT/DSMAT000001"
SCHEMA = "MIG_STAGING"
# /1LT/DS_MAPPING and one staging table as SYS.TABLE_COLUMNS gives them: (column, type, length, scale, nullable,
# default). The Cockpit's tables carry their DDIC initial values as defaults; ZNOTE has none and is NOT NULL.
COLUMNS = {
    sl.MAPPING_TABLE: [("COBJ_IDENT", "NVARCHAR", 40, 0, "FALSE", ""), ("STRUCT_IDENT", "NVARCHAR", 30, 0, "FALSE", ""),
                       ("STAGING_TAB", "NVARCHAR", 30, 0, "FALSE", "")],
    STG: [("MATNR", "NVARCHAR", 40, 0, "FALSE", None), ("MAKTX", "NVARCHAR", 5, 0, "TRUE", None),
          ("ERSDA", "NVARCHAR", 8, 0, "FALSE", "00000000"), ("BSTME", "NVARCHAR", 4, 0, "FALSE", "0000"),
          ("ZNOTE", "NVARCHAR", 10, 0, "FALSE", None)],
}
KEYS = {STG: ["MATNR"], sl.MAPPING_TABLE: ["COBJ_IDENT", "STRUCT_IDENT"]}
MAPPING = [("Z_MATERIAL", "S_MARA", STG), ("Z_OTHER", "S_X", "/1LT/DSGONE")]


class FakeHana:
    """A PEP 249 connection to SAP HANA: answers the catalogue and the mapping, keeps INSERTs pending until commit."""

    def __init__(self, fail_on=None):
        self.statements: list[tuple[str, object]] = []
        self.pending: list[tuple[str, tuple]] = []
        self.committed: list[tuple[str, tuple]] = []
        self.rollbacks = self.commits = 0
        self.closed = False
        self.fail_on = fail_on

    def cursor(self):
        return _Cursor(self)

    def commit(self):
        self.commits += 1
        self.committed += self.pending
        self.pending = []

    def rollback(self):
        self.rollbacks += 1
        self.pending = []

    def close(self):
        self.closed = True


class _Cursor:
    def __init__(self, db):
        self.db, self.description, self._rows = db, None, []

    def execute(self, sql, params=()):
        self.db.statements.append((sql, params))
        self.description, self._rows = ("x",), []
        if sql == "SELECT 1 FROM DUMMY":
            self._rows = [(1,)]
        elif "SYS.TABLE_COLUMNS" in sql:
            assert params[0] == SCHEMA
            self._rows = COLUMNS.get(params[1], [])
        elif "SYS.CONSTRAINTS" in sql:
            self._rows = [(k,) for k in KEYS.get(params[1], [])]
        elif "DS_MAPPING" in sql:
            assert sql.endswith(f'FROM "{SCHEMA}"."/1LT/DS_MAPPING"')
            self._rows = MAPPING
        else:
            raise AssertionError(f"unexpected SQL {sql}")

    def executemany(self, sql, rows):
        self.db.statements.append((sql, rows))
        assert sql.startswith(f'INSERT INTO "{SCHEMA}"."/1LT/DS')
        if self.db.fail_on and self.db.fail_on in sql:
            raise RuntimeError(301, "unique constraint violated")
        self.db.pending += [(sql, r) for r in rows]

    def fetchall(self):
        return self._rows

    def close(self):
        pass


GOOD = pd.DataFrame([{"MATNR": "M-1", "MAKTX": "Bolt", "ERSDA": "2026-12-31", "BSTME": "12", "ZNOTE": "n"},
                     {"MATNR": "M-2", "MAKTX": "", "ERSDA": "", "BSTME": "", "ZNOTE": "n"}])


def _db(fail_on=None, guard=None) -> tuple[sh.HanaStaging, FakeHana]:
    fake = FakeHana(fail_on)
    return sh.HanaStaging(fake, SCHEMA, guard), fake


# ── KBA 3588725 defaults and the SQL rows ──────────────────────────────────────────────────────────────────────

def _ddic(*fields):
    return [sl.StagingField(n, k, t, ln) for n, k, t, ln in fields]


def test_dry_run_flags_a_blank_numc_and_a_blank_dats_as_kba_3588725_describes():
    fields = _ddic(("MATNR", True, "CHAR", 40), ("BSTME", False, "NUMC", 4), ("ERSDA", False, "DATS", 8),
                   ("UZEIT", False, "TIMS", 6))
    df = pd.DataFrame([{"MATNR": "M-1", "BSTME": "", "ERSDA": "", "UZEIT": ""},
                       {"MATNR": "M-2", "BSTME": "7", "ERSDA": "2026-01-02", "UZEIT": "10:11:12"}])
    v = sl.validate(df, fields, transport="sql")
    assert v["ok"] and v["transport"] == "sql"
    assert v["defaults"] == {"BSTME": 1, "ERSDA": 1, "UZEIT": 1} and v["numc_padded"] == {"BSTME": 1}
    assert sl.sql_rows(df, v["columns"], fields) == [("M-1", "0000", "00000000", "000000"),
                                                     ("M-2", "0007", "20260102", "101112")]


def test_a_blank_the_database_cannot_default_and_a_non_digit_numc_block_the_load():
    fields = [sl.StagingField("MATNR", True, "NVARCHAR", 40), sl.StagingField("ZNOTE", False, "NVARCHAR", 10),
              sl.StagingField("BSTME", False, "NUMC", 4)]
    v = sl.validate(pd.DataFrame([{"MATNR": "M", "ZNOTE": "", "BSTME": "1A"}]), fields, transport="sql")
    assert not v["ok"] and v["not_null_blank"] == {"ZNOTE": 1} and v["numc_not_digits"] == {"BSTME": 1}


def test_the_sql_transport_has_no_tab512_limits_and_the_file_transport_checks_keys_and_lengths():
    fields = _ddic(("MATNR", True, "CHAR", 40), ("MAKTX", False, "CHAR", 600))
    df = pd.DataFrame([{"MATNR": "M", "MAKTX": "a\tb" + "x" * 550}])
    assert not sl.validate(df, fields)["ok"]  # the legacy function module's IT_DATA cannot carry it
    assert sl.validate(df, fields, transport="sql")["ok"]
    f = sl.validate(pd.DataFrame([{"MATNR": "", "MAKTX": "x"}]), fields, transport="file")
    assert not f["ok"] and f["blank_keys"] == {"MATNR": 1} and "rows_over_512" not in f


def test_rows_sha256_names_the_rows_the_tables_and_the_columns():
    fields = _ddic(("MATNR", True, "CHAR", 40), ("ERSDA", False, "DATS", 8))
    df = pd.DataFrame([{"MATNR": "M", "ERSDA": "2026-01-02"}])
    a = sl.rows_sha256([(STG, df, fields)])
    assert a == sl.rows_sha256([(STG, df.copy(), fields)])
    assert a == sl.rows_sha256([(STG, pd.DataFrame([{"MATNR": "M", "ERSDA": "20260102"}]), fields)])  # as sent
    assert a != sl.rows_sha256([(STG, pd.DataFrame([{"MATNR": "N", "ERSDA": "2026-01-02"}]), fields)])
    assert a != sl.rows_sha256([("/1LT/DSOTHER", df, fields)])


# ── the SAP HANA staging schema ─────────────────────────────────────────────────────────────────────────────────

def test_staging_tables_read_the_mapping_and_the_catalogue():
    db, fake = _db()
    found = db.staging_tables("z_material")
    assert found["available"] and list(found["tables"]) == [STG]  # /1LT/DSGONE is not in the schema
    f = {x.name: x for x in found["tables"][STG]}
    assert f["MATNR"].key and not f["MATNR"].nullable and f["MAKTX"].nullable and f["ERSDA"].default == "00000000"
    assert all(p[0] == SCHEMA for sql, p in fake.statements if "SYS." in sql)  # bound, never formatted in


def test_without_the_mapping_table_nothing_is_available():
    db, _ = _db()
    db.fields_of = lambda t: []
    assert db.staging_tables() == {"available": False, "mapping": [], "tables": {}}


def test_the_writer_inserts_parameterised_rows_with_the_defaults_and_commits_once():
    db, fake = _db()
    fields = db.staging_tables()["tables"][STG]
    w = sh.HanaSqlWriter(db, frozenset({STG}), batch_size=1)
    assert w.write(STG, GOOD, fields, testrun=True)["status"] == "checked"
    assert fake.rollbacks == 1 and fake.pending == [] and fake.committed == []  # the test run keeps nothing
    r = w.write(STG, GOOD, fields, testrun=False)
    assert r["status"] == "written" and r["rows"] == 2 and fake.committed == []
    assert w.finish(True) == {"committed": True, "rolled_back": False}
    sql = {s for s, _ in fake.committed}
    assert sql == {f'INSERT INTO "{SCHEMA}"."{STG}" ("MATNR", "MAKTX", "ERSDA", "BSTME", "ZNOTE") VALUES (?, ?, ?, ?, ?)'}
    assert [r for _, r in fake.committed] == [("M-1", "Bolt", "20261231", "12", "n"),
                                             ("M-2", None, "00000000", "0000", "n")]


def test_the_writer_refuses_a_table_the_mapping_does_not_name_and_a_failed_insert_rolls_back():
    db, fake = _db(fail_on=STG)
    fields = db.staging_tables()["tables"][STG]
    assert sh.HanaSqlWriter(db, frozenset()).write(STG, GOOD, fields, False)["reason"] == "not_mapped"
    r = sh.HanaSqlWriter(db, frozenset({STG})).write(STG, GOOD, fields, False)
    assert r["status"] == "error" and r["rows"] == 0 and "unique constraint" in r["messages"][0]["message"]
    assert fake.rollbacks == 1 and fake.committed == []


def test_quoted_identifiers_cannot_break_out():
    assert sh.quote('A"; DROP TABLE X; --') == '"A""; DROP TABLE X; --"'


def test_every_statement_passes_the_interface_guard_and_is_counted():
    guard = ir.InterfaceGuard("s4hana_cloud")
    guard.bind("released", "MIG_USER")
    db, _ = _db(guard=guard)
    assert db.ping()
    db.staging_tables()
    rows = [r for r in guard.ledger.rows() if r["interface"] == sh.INTERFACE]
    assert rows and rows[0]["kind"] == "sql" and rows[0]["calls"] >= 4 and rows[0]["technical_user"] == "MIG_USER"


def test_the_register_holds_both_live_paths_with_their_states():
    reg = ir.register()
    sql, fm = reg.by_id[sh.INTERFACE], reg.by_id["customer.staging_load_function"]
    assert sql.kind == "sql" and sql.state == "documented-sql" and sql.access == "write"
    assert set(sql.systems) == {"s4hana_onprem", "s4hana_cloud"}
    assert fm.state == "customer" and "not certifiable" in fm.purpose
    assert ir.allowed(sql, "released") and ir.allowed(sql, "classic")
    assert not ir.allowed(fm, "released") and not ir.allowed(fm, "classic") and ir.allowed(fm, "any")


def test_the_driver_is_never_shipped():
    """SAP Developer License Agreement 3.2, 2(b): no making it available to a third party. The customer installs it."""
    for f in ("requirements.txt", "requirements.lock"):
        assert "hdbcli" not in (ROOT / f).read_text().lower(), f
    assert not list((ROOT / "vendor").rglob("*hdbcli*"))
    overlay = (ROOT / sh.OVERLAY).read_text()
    assert "pip install" in overlay and "hdbcli" in overlay and "developer-license" in overlay


def test_without_the_driver_connect_says_how_to_install_it(monkeypatch):
    monkeypatch.setattr(sh, "driver_installed", lambda: False)
    with pytest.raises(SAPConnectorError, match="Dockerfile.hana"):
        sh.connect(sh.StagingDatabase("hana.example", 443, "U", SCHEMA), "secret")


# ── the route's worker on the SQL path: S/4HANA Cloud Public Edition and on premise ─────────────────────────────

class _Rows:
    def __init__(self, row, rows=()):
        self.row, self.rows = row, list(rows)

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
    def __init__(self, systems):
        self.systems, self.staging_filled = systems, None

    def execute(self, sql, params=None):
        from types import SimpleNamespace
        q = str(sql)
        if q.startswith("UPDATE"):
            return _Rows(None)
        if "SELECT staging_filled" in q:
            return _Rows(self.staging_filled)
        if "staging_db IS NOT NULL" in q:
            return _Rows(True)
        if "migration_runs" in q:
            return _Rows(SimpleNamespace(status="analysed", dest_system_id="tgt", source_system_id="src"))
        if "sf_target_rules" in q or "config_snapshots" in q or "ddic_snapshots" in q:
            return _Rows(None, [])
        return _Rows(self.systems.get(params["s"]))

    def commit(self):
        pass


def _worker(monkeypatch, system_type, env="QAS", fail_on=None, approved=True):
    import api.services.golden_writeback as gw
    import api.services.migration.export as ex
    import workers.db as wdb
    from api.config import settings
    from api.routes import staging_load as route

    systems = {"src": {"id": "src", "host": "h1", "client": "100", "sysnr": "00"},
               "tgt": {"id": "tgt", "system_type": system_type, "base_url": "https://my.s4hana.example",
                       "migration_target": True, "environment": env,
                       "staging_db": {"host": "hc.example", "port": 443, "user": "MIG", "schema": SCHEMA},
                       "write_credential": True, "write_username": "MERIDIAN_WRITE", "write_staging_user": "MIG_WRITE"}}
    session = _Session(systems)
    fake = FakeHana(fail_on)
    fake.logons = []
    monkeypatch.setattr(wdb, "get_sync_engine", lambda: None)
    monkeypatch.setattr(wdb, "tenant_session", lambda e, t: contextlib.nullcontext(session))
    monkeypatch.setattr(ex, "load_run_tables", lambda s, run: ({"MARA": GOOD}, None))
    monkeypatch.setattr(gw, "connect_system", lambda *a: pytest.fail("the SQL path needs no RFC or OData connection"))
    # dry runs read with the staging schema's own user; a test run or load logs on with the staging write user
    monkeypatch.setattr(route, "_hana", lambda s, t, sid, write=None: fake.logons.append(
        write["staging_user"] if write else "MIG") or sh.HanaStaging(fake, SCHEMA))
    monkeypatch.setattr("api.services.write_credential.write_params", lambda s, t, sid, credential="sap": (
        {"staging_user": "MIG_WRITE", "staging_password": "w"} if credential == "staging"
        else pytest.fail("the SQL path uses the staging write user only")))
    monkeypatch.setattr(settings, "live_writeback_enabled", True)
    monkeypatch.setattr("api.services.sandbox.held_back_sync", lambda *a, **k: False)
    monkeypatch.setattr(gate, "target_row", lambda s, t, sid: systems.get(str(sid)))
    monkeypatch.setattr(gate, "run_lock", lambda *a, **k: contextlib.nullcontext())
    monkeypatch.setattr(gate, "load_approval", lambda s, t, run, sha=None: gate.Approval(
        "approved" if approved else None, "approver", sha, {"tgt": gate.fingerprint(systems["tgt"])}))

    def work(mode, **k):
        return route._work("t", uuid.UUID(int=1), "Z_MATERIAL", {}, mode, starter="starter", path="hana_sql", **k)
    return work, session, fake, systems


@pytest.mark.parametrize("system_type", ["s4hana_cloud", "s4hana_onprem"])
def test_discover_validate_load_on_the_staging_schema(monkeypatch, system_type):
    """C8 acceptance: a destination with a staging schema runs discover, validate and load on fakes."""
    work, session, fake, _ = _worker(monkeypatch, system_type)
    dry = work("dry")
    assert dry["ok"] and dry["path"] == "hana_sql" and dry["checks"][0]["defaults"] == {"ERSDA": 1, "BSTME": 1}
    assert fake.pending == [] and fake.committed == []  # a dry run inserts nothing
    session.staging_filled = {"sha256": dry["rows_sha256"]}
    before = len(fake.statements)
    out = work("load")
    assert [r["status"] for r in out["results"]] == ["written"] and out["finish"]["committed"]
    assert len(fake.committed) == 2 and fake.closed
    assert fake.statements[before][0] == "SELECT 1 FROM DUMMY"  # the gate's preflight before anything else
    assert fake.logons[0] == "MIG" and fake.logons[-1] == "MIG_WRITE"


def test_a_load_whose_rows_differ_from_the_approved_sends_nothing(monkeypatch):
    work, session, fake, _ = _worker(monkeypatch, "s4hana_cloud")
    session.staging_filled = {"sha256": "f" * 64}
    with pytest.raises(gate.LiveWriteRefused, match="differs from what was approved"):
        work("load")
    assert not [s for s, _ in fake.statements if s.startswith("INSERT")]


def test_a_failing_table_rolls_the_whole_load_back(monkeypatch):
    work, session, fake, _ = _worker(monkeypatch, "s4hana_onprem", fail_on=STG)
    session.staging_filled = {"sha256": work("dry")["rows_sha256"]}
    out = work("load")
    assert out["results"][0]["status"] == "error" and fake.committed == []


def test_the_sql_path_refuses_production_and_an_unapproved_load(monkeypatch):
    work, session, fake, _ = _worker(monkeypatch, "s4hana_cloud", env="PRD")
    with pytest.raises(gate.LiveWriteRefused, match="production"):
        work("load")
    work, session, fake, _ = _worker(monkeypatch, "s4hana_cloud", approved=False)
    session.staging_filled = {"sha256": work("dry")["rows_sha256"]}
    with pytest.raises(gate.LiveWriteRefused) as e:
        work("load")
    assert e.value.code == "approval" and not any(s.startswith("INSERT") for s, _ in fake.statements)


def test_a_staging_schema_edited_after_the_approval_voids_it():
    t = {"id": "tgt", "system_type": "s4hana_cloud", "environment": "QAS", "base_url": "https://x"}
    plain = gate.fingerprint(t)
    with_db = gate.fingerprint({**t, "staging_db": {"host": "hc", "port": 443, "user": "U", "schema": "S"}})
    assert plain == gate.fingerprint({**t, "staging_db": None})  # systems without one keep their fingerprint
    assert with_db != plain
    assert with_db != gate.fingerprint({**t, "staging_db": {"host": "hc", "port": 443, "user": "U", "schema": "T"}})
    assert with_db == gate.fingerprint({**t, "staging_db": {"host": "hc", "port": 443, "user": "U", "schema": "S",
                                                            "password_encrypted": "another"}})


def test_the_staging_load_approval_binds_the_rows():
    assert gate.POLICIES["staging_load"].binds_content and gate.POLICIES["staging_workbook"].binds_content
    assert "api.services.migration.staging_hana.HanaSqlWriter.write" in gate.SENDERS


# ── the paths for a target ──────────────────────────────────────────────────────────────────────────────────────

def _paths(monkeypatch, system_type, staging_db=None, driver=False, live=True, function="", policy=None):
    import workers.db as wdb
    from api.config import settings
    from api.routes import staging_load as route
    from types import SimpleNamespace

    target = {"id": "tgt", "name": "Target", "system_type": system_type, "environment": "QAS",
              "interface_policy": policy, "staging_db": staging_db}

    class S:
        def execute(self, sql, params=None):
            if "migration_runs" in str(sql):
                return _Rows(SimpleNamespace(id="r", dest_system_id="tgt"))
            return _Rows(target)
    monkeypatch.setattr(wdb, "get_sync_engine", lambda: None)
    monkeypatch.setattr(wdb, "tenant_session", lambda e, t: contextlib.nullcontext(S()))
    monkeypatch.setattr(sh, "driver_installed", lambda: driver)
    monkeypatch.setattr(settings, "live_writeback_enabled", live)
    monkeypatch.setattr(settings, "staging_load_function", function)
    out = route._paths("t", uuid.UUID(int=1))
    return out, {p["id"]: p for p in out["paths"]}


def test_a_public_edition_target_without_a_staging_schema_is_offered_the_cockpit_file_with_the_reason(monkeypatch):
    out, p = _paths(monkeypatch, "s4hana_cloud")
    assert out["default"] == "cockpit_file" and p["cockpit_file"]["available"] and not p["cockpit_file"]["writes"]
    assert not p["hana_sql"]["available"] and "SAP_COM_0678" in p["hana_sql"]["reason"]
    assert any("SAP_COM_0678" in u for u in p["hana_sql"]["unverified"])
    assert not p["function_module"]["available"] and not p["function_module"]["certifiable"]


def test_the_sql_path_is_available_once_schema_driver_and_switch_are_there(monkeypatch):
    db = {"host": "hc.example", "port": 443, "user": "MIG", "schema": SCHEMA, "password_encrypted": "x"}
    out, p = _paths(monkeypatch, "s4hana_cloud", db, driver=False)
    assert "hdbcli" in p["hana_sql"]["reason"] and out["staging_db"]["schema"] == SCHEMA
    assert "password_encrypted" not in out["staging_db"]
    _, p = _paths(monkeypatch, "s4hana_cloud", db, driver=True, live=False)
    assert "MERIDIAN_LIVE_WRITEBACK_ENABLED" in p["hana_sql"]["reason"]
    _, p = _paths(monkeypatch, "s4hana_cloud", db, driver=True, policy="released")
    assert p["hana_sql"]["available"] and p["hana_sql"]["certifiable"]
    _, p = _paths(monkeypatch, "ecc", db, driver=True)
    assert not p["hana_sql"]["available"]


def test_the_legacy_function_module_is_off_by_default_and_refused_by_the_clean_core_policies(monkeypatch):
    _, p = _paths(monkeypatch, "s4hana_onprem")
    assert "MERIDIAN_STAGING_LOAD_FUNCTION" in p["function_module"]["reason"]
    _, p = _paths(monkeypatch, "s4hana_onprem", function="Z_LOAD", policy="released")
    assert not p["function_module"]["available"] and "released" in p["function_module"]["reason"]
    _, p = _paths(monkeypatch, "s4hana_onprem", function="Z_LOAD", policy="any")
    assert p["function_module"]["available"] and not p["function_module"]["certifiable"]


def test_the_live_load_defaults_to_sql_never_to_the_function_module():
    from api.routes.staging_load import DEFAULT_PATH, StagingLoadIn

    assert DEFAULT_PATH == "cockpit_file" and StagingLoadIn().path == "hana_sql"


# ── the Cockpit file hand-off ───────────────────────────────────────────────────────────────────────────────────

def _handoff(monkeypatch, approval, target=None, filled_sha="a" * 64):
    monkeypatch.setattr(gate, "load_approval", lambda s, t, run, sha=None: approval if sha == filled_sha else None)
    monkeypatch.setattr(gate, "target_row", lambda s, t, sid: target)
    return lambda sha, starter="downloader": gate.check_handoff(None, "t", run_id="r", target_id="tgt" if target else None,
                                                                 content_sha256=sha, starter=starter)


def test_the_cockpit_file_needs_a_second_users_approval_of_these_bytes(monkeypatch):
    sha = "a" * 64
    check = _handoff(monkeypatch, gate.Approval("approved", "approver", sha))
    assert check(sha) is None
    with pytest.raises(gate.LiveWriteRefused, match="different user"):
        check(sha, starter="approver")
    with pytest.raises(gate.LiveWriteRefused):
        check("b" * 64)  # another workbook: no approval names it
    check = _handoff(monkeypatch, None)
    with pytest.raises(gate.LiveWriteRefused):
        check(sha)


def test_the_cockpit_file_approval_binds_the_target_without_the_switch(monkeypatch):
    from api.config import settings

    monkeypatch.setattr(settings, "live_writeback_enabled", False)  # nothing is sent: the switch does not apply
    sha = "a" * 64
    t = {"id": "tgt", "system_type": "s4hana_cloud", "environment": "PRD", "base_url": "https://x"}
    check = _handoff(monkeypatch, gate.Approval("approved", "approver", sha, {"tgt": gate.fingerprint(t)}), t)
    assert check(sha) == t  # production is the customer's Cockpit's to load
    check = _handoff(monkeypatch, gate.Approval("approved", "approver", sha,
                                                {"tgt": gate.fingerprint({**t, "base_url": "https://y"})}), t)
    with pytest.raises(gate.LiveWriteRefused, match="changed after the approval"):
        check(sha)


def _client(monkeypatch, refuse=None):
    """The staging router on a TestClient: no database, the run and the hand-off check faked, the Cockpit file faked."""
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    import workers.db as wdb
    from api.deps import Tenant, get_db, get_tenant
    from api.routes import staging_load as route
    from api.services.migration import cockpit_templates as ct

    class _NoDB:
        async def execute(self, *a, **k):
            return _Rows(None)

        async def commit(self):
            pass
    calls: dict = {"handoff": [], "audit": []}

    def handoff(s, t, **k):
        calls["handoff"].append(k)
        if refuse:
            raise gate.LiveWriteRefused(409, refuse, "approval")

    async def audit(db, tenant, request, action, run_id, status, after):
        calls["audit"].append((action, after))
    monkeypatch.setenv("MERIDIAN_DEV_ROLE_HEADER", "1")
    monkeypatch.setattr(wdb, "get_sync_engine", lambda: None)
    monkeypatch.setattr(wdb, "tenant_session", lambda e, t: contextlib.nullcontext(None))
    monkeypatch.setattr(route, "_run", lambda s, t, r, need_target=True: SimpleNamespace(dest_system_id="tgt"))
    monkeypatch.setattr(route, "_filled_tables", lambda r, f: {"S_MARA": GOOD})
    monkeypatch.setattr(route, "_audit", audit)
    monkeypatch.setattr(gate, "check_handoff", handoff)
    monkeypatch.setattr(ct, "to_cockpit", lambda *a: (b"<Workbook/>", "xml"))
    from api.routes import licence
    monkeypatch.setattr(licence.licence_mw, "revalidate", _hq_down)
    app = FastAPI()
    app.include_router(route.router)

    async def _db():
        yield _NoDB()
    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_tenant] = lambda: Tenant(uuid.uuid4(), "T", [])
    from api.services.step_up import require_step_up
    app.dependency_overrides[require_step_up] = lambda: None  # the step-up itself: tests/test_step_up_routes.py
    return TestClient(app, raise_server_exceptions=False), calls


async def _hq_down():
    return None, "unreachable"


def _post_file(client):
    rid = uuid.uuid4()
    return client.post(f"/api/v1/migration/runs/{rid}/staging/template/cockpit-file",
                       files={"filled": ("filled.xlsx", b"filled-bytes"), "template": ("t.xml", b"<t/>")},
                       headers={"X-User-Role": "admin"})


def test_the_cockpit_file_route_hands_off_only_an_approved_workbook_and_names_its_hash(monkeypatch):
    import hashlib

    client, calls = _client(monkeypatch)
    r = _post_file(client)
    assert r.status_code == 200, r.text
    assert r.headers["X-Meridian-Workbook-Sha256"] == hashlib.sha256(b"filled-bytes").hexdigest()
    assert r.headers["X-Meridian-File-Sha256"] == hashlib.sha256(b"<Workbook/>").hexdigest()
    assert calls["handoff"][0]["content_sha256"] == hashlib.sha256(b"filled-bytes").hexdigest()
    assert calls["audit"][0][0] == "staging_cockpit_file"
    client, calls = _client(monkeypatch, refuse="A different user from the one starting the live move must have "
                                                "approved it.")
    r = _post_file(client)
    assert r.status_code == 409 and "different user" in r.json()["detail"] and not calls["audit"]
