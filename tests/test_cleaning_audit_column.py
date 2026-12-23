"""cleaning_audit's JSON column is `metadata_` (migration 005). The audit writers used `metadata`, the insert failed and
the try/except around it dropped the proposed/edited values of an approval without a trace."""
import asyncio
import uuid

from api.routes import cleaning
from api.services import undo
from workers import scheduler


class _Db:
    def __init__(self):
        self.calls = []

    def begin_nested(self):
        return _Nested()

    async def execute(self, stmt, params=None):
        self.calls.append((str(stmt), params))


class _Nested:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


def test_create_audit_writes_the_metadata_underscore_column():
    db = _Db()
    asyncio.run(cleaning._create_audit(db, uuid.uuid4(), str(uuid.uuid4()), "approved", "K1", "material_master",
                                       metadata={"proposed": {"MEINS": "EA"}, "edited": {"MEINS": "PC"}}))
    sql, params = db.calls[0]
    assert "metadata_" in sql and " metadata," not in sql
    assert '"proposed"' in params["metadata"] and '"edited"' in params["metadata"]


def test_other_audit_writers_use_the_same_column():
    import inspect
    assert "metadata_" in scheduler._AUTO_AUDIT_SQL and ", metadata," not in scheduler._AUTO_AUDIT_SQL
    assert "object_type, metadata_)" in inspect.getsource(undo)
