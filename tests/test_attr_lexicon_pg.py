"""Lane B: lexicon mining against Postgres (W5 spec 6.3 stage 2). Needs MERIDIAN_TEST_DB_URL."""
import pytest
from sqlalchemy import text

from api.services import attr_extraction as svc
from tests import workflow_seed as seed
from tests.attr_support import _con
from tests.cutover_pg_support import PG, session

pytestmark = PG


@pytest.fixture
def pipe(monkeypatch):
    monkeypatch.setattr(svc, "_register", lambda *a, **k: {})
    monkeypatch.setattr(svc, "_languages", lambda s, t: ["E"])


def test_mined_entry_needs_support_and_agreement(pipe):
    eng = seed.engine()
    w = seed.seed_tenant(eng)
    tid = w["tid"]
    with session(eng, tid) as s:
        # 300 objects hold a value; the token VALVE is in every text and RED is held by 299 of them, TOKX only by 19
        c = _con(extra_text=lambda i: "VALVE" + (" TOKX" if i <= 19 else ""))
        n = svc.mine_lexicon(c, s, tid, "v", "material_master")
        s.commit()
        rows = {r.token: r for r in s.execute(text("SELECT token, value, support, confidence::float AS c, source FROM attr_lexicon "
                                                   "WHERE tenant_id = CAST(:t AS uuid)"), {"t": tid})}
        assert n == 1 and set(rows) == {"VALVE"} and rows["VALVE"].value == "RED" and rows["VALVE"].support == 300
        # a steward entry is never overwritten by mining
        s.execute(text("UPDATE attr_lexicon SET source = 'steward', value = 'BLUE' WHERE tenant_id = CAST(:t AS uuid)"), {"t": tid})
        s.commit()
        svc.mine_lexicon(c, s, tid, "v", "material_master")
        assert s.execute(text("SELECT value FROM attr_lexicon WHERE tenant_id = CAST(:t AS uuid)"), {"t": tid}).scalar() == "BLUE"
        s.rollback()
