"""Advisory rules (W2 section 6.4): findings and work lists leave them out by default, and carry the flag."""
import asyncio
import inspect
import uuid

from sqlalchemy.dialects import postgresql

from api.routes import findings as fr
from api.routes import work as wk


class _Res:
    def scalar(self):
        return 0

    def scalars(self):
        return self

    def all(self):
        return []

    def fetchall(self):
        return []


class _Db:
    def __init__(self):
        self.stmts = []

    async def execute(self, stmt, params=None):
        self.stmts.append(stmt)
        return _Res()


class _Tenant:
    id = uuid.uuid4()


def _findings_sql(advisory):
    db = _Db()
    kw = {} if advisory is None else {"advisory": advisory}
    out = asyncio.run(fr.list_findings(**{**_defaults(fr.list_findings), "version_id": str(uuid.uuid4()),
                                                      "db": db, "tenant": _Tenant(), **kw}))
    sql = " ".join(str(s.compile(dialect=postgresql.dialect())) for s in db.stmts if not isinstance(s, str) and hasattr(s, "compile")
                   and "FROM findings" in str(s))
    return sql, out


def _defaults(fn):
    return {k: (v.default.default if hasattr(v.default, "default") else v.default)
            for k, v in inspect.signature(fn).parameters.items() if v.default is not inspect.Parameter.empty}


def test_findings_exclude_advisory_by_default_and_carry_the_flag():
    sql, out = _findings_sql(None)
    assert "findings.advisory IS false" in sql.lower() or "findings.advisory is false" in sql.lower()
    assert "advisory" not in out["filters_applied"]
    sql, out = _findings_sql("only")
    assert "findings.advisory IS true".lower() in sql.lower() and out["filters_applied"]["advisory"] == "only"
    sql, _ = _findings_sql("include")
    assert "findings.advisory is" not in sql.lower()


def test_work_lists_exclude_advisory_by_default():
    for fn in (wk.groups, wk.records):
        assert _defaults(fn)["advisory"] == "exclude"
    p: dict = {}
    assert wk._advisory_where("exclude", [], p, "check_id") is None  # nothing advisory: no clause, no cost
    assert wk._advisory_where("include", ["R1"], p, "check_id") is None
    assert wk._advisory_where("exclude", ["R1"], p, "check_id") == "NOT (check_id = ANY(CAST(:adv AS text[])))"
    assert wk._advisory_where("only", ["R1"], p, "check_id") == "check_id = ANY(CAST(:adv AS text[]))"
    assert p["adv"] == ["R1"]
    # a record is advisory only when every rule it fails is
    assert wk._advisory_where("exclude", ["R1"], {}, "w.checks", many=True) == "NOT (w.checks <@ CAST(:adv AS text[]))"
