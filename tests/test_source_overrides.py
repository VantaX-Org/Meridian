"""A tenant's own API surface must win over the shared canonical map, and one system's corrections must never reach
another tenant's system.

The canonical dictionaries describe the standard SuccessFactors API. A tenant differs - entity sets suffixed per
tenant (``Goal_<planId>``), spellings that vary (``workscheduleCode``) - and when a canonical source does not resolve
there, the rule reading it is silently not evaluated. Corrections therefore belong to the system they were found on,
stored per tenant and system (system_overrides, migration 240), not in the code every customer runs.

The database is SQLite here with the two tables of migration 240 (JSON as text, as there); RLS on Postgres is held
by tests/test_rls_conformance.py statically.
"""

import uuid

import pytest
import yaml
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from api.services import source_overrides as so
from api.services import sf_catalogue_cache as cc


def test_a_builtin_default_applies_for_any_system():
    """SuccessFactors' own quirks ship as defaults so a deployment need not rediscover them."""
    assert so.resolve_source("successfactors", None, "GOALPLAN", "GOAL_ID", "Goal.id") == "Goal_*.id"
    assert so.resolve_source("successfactors", so.NONE, "GOALPLAN", "GOAL_ID", "Goal.id") == "Goal_*.id"


def test_a_system_override_wins_then_its_alias_applies():
    ov = so.SystemOverrides(sources={"GOALPLAN.GOAL_ID": "Goal_9.id"}, set_aliases={"EmpJob": "EmpJobX"})
    assert so.resolve_source("successfactors", ov, "GOALPLAN", "GOAL_ID", "Goal.id") == "Goal_9.id"
    assert so.resolve_source("successfactors", ov, "EMPJOB", "SOME_FIELD", "EmpJob.someField") == "EmpJobX.someField"
    # the built-in default is aliased too
    ov2 = so.SystemOverrides(set_aliases={"EmpJob": "EmpJobX"})
    assert so.resolve_source("successfactors", ov2, "EMPJOBHIST", "WORK_SCHEDULE", "x") == "EmpJobX.workscheduleCode"


def test_canonical_is_kept_when_there_is_no_override():
    assert so.resolve_source("successfactors", so.NONE, "EMPJOB", "SOME_FIELD", "EmpJob.someField") == "EmpJob.someField"
    assert so.resolve_source("successfactors", so.NONE, "EMPJOB", "SOME_FIELD", None) is None


def test_the_shipped_defaults_name_real_canonical_fields():
    """Every builtin key must be a field the canonical SF dictionary declares, so a typo in the
    override table cannot silently do nothing."""
    canon = yaml.safe_load(
        (so.ROOT / "sap" / "dictionaries" / "canonical" / "successfactors.yaml").read_text(encoding="utf-8")
    )["tables"]
    bad = []
    for system_type, by_system in so.BUILTIN.items():
        assert set(by_system) == {"*"}, "the shipped defaults are for every system, never one system id"
        for key in by_system["*"]:
            table, _, field = key.partition(".")
            if table not in canon or field not in (canon[table].get("fields") or {}):
                bad.append(f"{system_type}:{key}")
    assert not bad, f"override keys that do not exist in the canonical dictionary: {bad}"


def test_no_per_system_yaml_ships_in_the_repository():
    """Per-customer corrections live in the database; the repository keeps only the generic defaults."""
    assert not list(so.OVERRIDE_DIR.glob("*.yaml"))
    readme = (so.OVERRIDE_DIR / "README.md").read_text(encoding="utf-8")
    assert not __import__("re").search(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", readme)


# ── the database: two tenants, the same system id string ─────────────────────

DDL = (
    "CREATE TABLE system_overrides (tenant_id text NOT NULL, system_id text NOT NULL, sources text NOT NULL "
    "DEFAULT '{}', set_aliases text NOT NULL DEFAULT '{}', excluded_sets text NOT NULL DEFAULT '[]', locale text, "
    "page_size integer, updated_by text, updated_at timestamp, PRIMARY KEY (tenant_id, system_id))",
    "CREATE TABLE system_catalogue_cache (tenant_id text NOT NULL, system_id text NOT NULL, metadata_hash text NOT "
    "NULL, etag text, edmx text NOT NULL, fetched_at timestamp, checked_at timestamp, preflight text, "
    "preflight_at timestamp, PRIMARY KEY (tenant_id, system_id))",
)
A, B = str(uuid.uuid4()), str(uuid.uuid4())
SYSTEM = str(uuid.uuid4())  # one id string in both tenants: the worst case for a lookup keyed by system id alone


@pytest.fixture
def db():
    eng = create_engine("sqlite://")
    with eng.begin() as c:
        for d in DDL:
            c.execute(text(d))
    with Session(eng) as s:
        yield s


def _save(s, tenant, ov):
    s.execute(so.SAVE_SQL, so.save_params(tenant, SYSTEM, ov, "steward@example.test"))
    s.commit()


def test_two_tenants_with_different_overrides_do_not_leak(db):
    _save(db, A, so.SystemOverrides(sources={"GOALPLAN.GOAL_ID": "Goal_7.id"}, set_aliases={"EmpJob": "EmpJobA"},
                                     excluded_sets=frozenset({"Photo"}), locale="de_DE", page_size=200))
    _save(db, B, so.SystemOverrides(sources={"EMPJOB.PAY_GRADE": "EmpJob.payGradeB"}))
    a, b = so.load(db, A, SYSTEM), so.load(db, B, SYSTEM)
    assert so.resolve_source("successfactors", a, "GOALPLAN", "GOAL_ID", "Goal.id") == "Goal_7.id"
    assert so.resolve_source("successfactors", b, "GOALPLAN", "GOAL_ID", "Goal.id") == "Goal_*.id"  # the default
    assert so.resolve_source("successfactors", b, "EMPJOB", "PAY_GRADE", "EmpJob.payGrade") == "EmpJob.payGradeB"
    assert so.resolve_source("successfactors", a, "EMPJOB", "PAY_GRADE", "EmpJob.payGrade") == "EmpJobA.payGrade"
    assert (a.excluded_sets, a.locale, a.page_size) == (frozenset({"Photo"}), "de_DE", 200)
    assert (b.excluded_sets, b.locale, b.page_size, b.set_aliases) == (frozenset(), None, None, {})
    # a third tenant with the same system id has nothing
    assert so.load(db, str(uuid.uuid4()), SYSTEM) == so.NONE
    # saving again replaces, it does not merge
    _save(db, A, so.SystemOverrides(locale="ja_JP"))
    assert so.load(db, A, SYSTEM).as_dict() == {"sources": {}, "set_aliases": {}, "excluded_sets": [],
                                                "locale": "ja_JP", "page_size": None}


class _Conn:
    """A connector answering $metadata with an ETag and 304 on a matching If-None-Match, as SF does."""

    def __init__(self, doc, etag):
        self.doc, self.etag, self.calls = doc, etag, []

    def metadata(self, etag=None):
        self.calls.append(etag)
        self.metadata_etag = self.etag
        return None if etag and etag == self.etag else self.doc


def test_the_catalogue_cache_is_per_tenant_and_hits_on_the_second_run(db):
    ca, cb = _Conn("<A/>", '"e1"'), _Conn("<B/>", '"e9"')
    assert cc.metadata(db, A, SYSTEM, ca) == ("<A/>", cc.digest("<A/>"), False)
    assert cc.metadata(db, B, SYSTEM, cb) == ("<B/>", cc.digest("<B/>"), False)
    assert cc.metadata(db, A, SYSTEM, ca) == ("<A/>", cc.digest("<A/>"), True)  # 304
    assert ca.calls == [None, '"e1"']
    assert cc.metadata(db, B, SYSTEM, cb)[:2] == ("<B/>", cc.digest("<B/>"))
    # a changed document replaces the row and clears its pre-flight
    runs = []
    pre = cc.preflight(db, A, SYSTEM, cc.digest("<A/>"), lambda: runs.append(1) or [{"set": "X", "status": "ok"}])
    assert pre == ([{"set": "X", "status": "ok"}], False)
    assert cc.preflight(db, A, SYSTEM, cc.digest("<A/>"), lambda: runs.append(1) or [])[1] is True
    assert cc.preflight(db, B, SYSTEM, cc.digest("<B/>"), lambda: runs.append(1) or [{"set": "Y"}])[1] is False
    assert cc.preflight(db, A, SYSTEM, cc.digest("<A/>"), lambda: [], force=True)[1] is False
    ca.doc, ca.etag = "<A2/>", '"e2"'
    assert cc.metadata(db, A, SYSTEM, ca) == ("<A2/>", cc.digest("<A2/>"), False)
    assert db.execute(text("SELECT preflight FROM system_catalogue_cache WHERE tenant_id = :t"), {"t": A}).scalar() is None
    assert len(runs) == 2


def test_without_an_etag_an_unchanged_document_is_a_hit_by_hash(db):
    c = _Conn("<A/>", None)
    assert cc.metadata(db, A, SYSTEM, c)[2] is False
    assert cc.metadata(db, A, SYSTEM, c)[2] is True
    assert c.calls == [None, None]


def test_the_extract_applies_the_systems_overrides(db, monkeypatch):
    """The manager loads the system's overrides: the page size reaches the connector, excluded sets are not
    requested by the pre-flight, and the catalogue comes from the cache."""
    from api.services.connectivity_manager import ConnectivityManager

    _save(db, A, so.SystemOverrides(excluded_sets=frozenset({"Photo"}), page_size=250))
    edmx = ('<edmx:Edmx xmlns:edmx="http://schemas.microsoft.com/ado/2007/06/edmx"><Schema>'
            '<EntityType Name="P"><Key><PropertyRef Name="id"/></Key><Property Name="id" Type="Edm.String"/>'
            '</EntityType><EntityContainer><EntitySet Name="Photo" EntityType="S.P"/>'
            '<EntitySet Name="FOCompany" EntityType="S.P"/></EntityContainer></Schema></edmx:Edmx>')

    class Conn(_Conn):
        page_size = None

        def count(self, n):
            self.counted.append(n)
            return 3

    conn = Conn(edmx, '"e1"')
    conn.counted = []
    mgr = ConnectivityManager.__new__(ConnectivityManager)
    mgr.session, mgr.tenant_id = db, A
    mgr._sf_edmx = None
    mgr._sf_scope(conn, SYSTEM)
    pre = {r["set"]: r["status"] for r in mgr._sf_preflight(conn)}
    assert conn.page_size == 250 and conn.counted == ["FOCompany"]
    assert pre == {"FOCompany": "ok", "Photo": "excluded"}
    # the second run: the catalogue answers 304 and the pre-flight is reused
    mgr2 = ConnectivityManager.__new__(ConnectivityManager)
    mgr2.session, mgr2.tenant_id, mgr2._sf_edmx = db, A, None
    mgr2._sf_scope(conn, SYSTEM)
    mgr2._sf_preflight(conn)
    assert mgr2.sf_catalogue_hit is True and conn.counted == ["FOCompany"]
    # tenant B, same system id: none of A's corrections and its own catalogue
    conn_b = Conn(edmx, '"e1"')
    conn_b.counted = []
    mgr3 = ConnectivityManager.__new__(ConnectivityManager)
    mgr3.session, mgr3.tenant_id, mgr3._sf_edmx = db, B, None
    mgr3._sf_scope(conn_b, SYSTEM)
    mgr3._sf_preflight(conn_b)
    assert conn_b.page_size is None and sorted(conn_b.counted) == ["FOCompany", "Photo"]
    assert mgr3.sf_catalogue_hit is False
