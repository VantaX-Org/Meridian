"""Rule result identity against Postgres (docs/phase2/W2-semantic-spec.md section 5): the run writes the logic hash, the
revision and the snapshot on each finding."""
from __future__ import annotations

import json
import time
import uuid
from unittest.mock import patch

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from tests.rule_w2_support import PG, new_version, owner, q, s, session  # noqa: F401
from tests.test_run_checks_checkpoint_pg import FakeRules, MODULES, RULES, engines  # noqa: F401
from tests.test_run_checks_checkpoint_pg import _run as _run_task

pytestmark = PG
MM1 = "CKPT-MM-1"


class HashedRules(FakeRules):
    """FakeRules whose results carry a logic hash, as the real runner sets them; ``hashes`` is changed between runs."""

    def __init__(self, hashes: dict | None = None, **kw) -> None:
        super().__init__(**kw)
        self.hashes = hashes or {}

    def __call__(self, module, frames, tenant_id, **kw):
        out = super().__call__(module, frames, tenant_id, **kw)
        for r in out:
            r.rule_hash = self.hashes.get(r.check_id, f"hash-{r.check_id}")
            r.details = {**(r.details or {}), "rule_hash": r.rule_hash}
        return out


def run(app, tid, vid, rules) -> None:
    with patch("celery.app.base.Celery.send_task"):  # the tuning task queued after a run needs no broker here
        _run_task(app, tid, vid, rules)


def findings(owner, vid, check=MM1):
    return q(owner, q_tenant(owner, vid), "SELECT rule_hash, rule_revision, snapshot_id::text, advisory, "
                                          "details->>'rule_hash' FROM findings WHERE version_id = :v AND check_id = :c",
             v=vid, c=check)[0]


def q_tenant(owner, vid) -> str:
    with owner.begin() as c:
        return str(c.execute(text("SELECT tenant_id FROM analysis_versions WHERE id = :v"), {"v": vid}).scalar())


def revisions(owner, tid, check=MM1):
    return q(owner, tid, "SELECT revision, rule_hash, source, tenant_version FROM rule_revisions "
                         "WHERE tenant_id = :t AND check_id = :c ORDER BY revision", t=tid, c=check)


def test_same_logic_same_revision(engines):
    owner_e, app = engines
    tid, v1 = new_version(owner_e)
    _, v2 = new_version(owner_e, tid)
    run(app, tid, v1, HashedRules())
    run(app, tid, v2, HashedRules())
    assert [findings(owner_e, v)[:2] for v in (v1, v2)] == [(f"hash-{MM1}", 1), (f"hash-{MM1}", 1)]
    assert len(revisions(owner_e, tid)) == 1


def test_changed_logic_next_revision(engines):
    owner_e, app = engines
    tid, v1 = new_version(owner_e)
    _, v2 = new_version(owner_e, tid)
    run(app, tid, v1, HashedRules())
    run(app, tid, v2, HashedRules({MM1: "changed"}))
    assert findings(owner_e, v2)[:2] == ("changed", 2)
    assert [r[:2] for r in revisions(owner_e, tid)] == [(1, f"hash-{MM1}"), (2, "changed")]
    assert findings(owner_e, v1)[1] == 1  # the old finding keeps its revision


def test_finding_carries_snapshot_id(engines):
    owner_e, app = engines
    tid, v1 = new_version(owner_e)
    _, v2 = new_version(owner_e, tid)
    with owner_e.begin() as c:
        c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tid})
        mid = c.execute(text("INSERT INTO snapshot_manifests (tenant_id, version_id, extraction_mode, prefix, "
                             "table_count, row_count, bytes, manifest_sha256, sealed_by) VALUES (:t, :v, 'upload', "
                             "'p/', 0, 0, 0, 'x', 'extraction') RETURNING id::text"), {"t": tid, "v": v1}).scalar()
    run(app, tid, v1, HashedRules())
    run(app, tid, v2, HashedRules())
    assert findings(owner_e, v1)[2] == mid and findings(owner_e, v2)[2] is None


def test_details_rule_hash_still_written(engines):
    owner_e, app = engines
    tid, v1 = new_version(owner_e)
    run(app, tid, v1, HashedRules())
    f = findings(owner_e, v1)
    assert f[0] == f[4] == f"hash-{MM1}"  # the Wave 1 capture trigger reads the details key


def test_resume_restores_rule_hash(engines):
    from workers.tasks.run_checks import _restore_module
    from celery.exceptions import SoftTimeLimitExceeded
    owner_e, app = engines
    tid, v1 = new_version(owner_e)
    with pytest.raises(SoftTimeLimitExceeded):
        run(app, tid, v1, HashedRules(stop_in="accounts_payable"))
    run(app, tid, v1, HashedRules())  # resumes: material_master is not run again
    assert findings(owner_e, v1)[:2] == (f"hash-{MM1}", 1)
    with Session(owner_e) as ses:
        ses.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": tid})
        out = _restore_module(ses, v1, "material_master", {"checks": {MM1: ["MARA", "MARA.MTART"]}}, set(),
                              lambda *a: None)
    assert [r.rule_hash for r in out] == [f"hash-{MM1}"]


def test_flag_off_writes_nothing(engines, monkeypatch):
    from api.config import settings
    monkeypatch.setattr(settings, "rule_identity", False)
    owner_e, app = engines
    tid, v1 = new_version(owner_e)
    run(app, tid, v1, HashedRules())
    f = findings(owner_e, v1)
    assert f[0] is None and f[1] is None and f[2] is None and f[3] is False
    assert revisions(owner_e, tid) == []
    assert q(owner_e, tid, "SELECT count(*) FROM findings WHERE version_id = :v", v=v1)[0][0] == 5


def test_register_numbers_by_hash_and_names_the_source(s, owner):
    from api.services import rule_identity
    from checks.runner import logic_hash
    t = s["tid"]
    rule = {"id": "MM001", "module": "material_master", "severity": "high"}
    reordered = {"severity": "high", "module": "material_master", "id": "MM001"}
    h1 = logic_hash(rule)
    assert logic_hash(reordered) == h1  # key order is not a change
    with session(owner, t) as ses:
        assert rule_identity.register(ses, t, s["run"], [(rule, h1)]) == {("MM001", h1): 1}
        assert rule_identity.register(ses, t, s["run"], [(reordered, logic_hash(reordered))]) == {("MM001", h1): 1}
        ses.execute(text("INSERT INTO rule_versions (tenant_id, rule_id, version, body, state) "
                         "VALUES (CAST(:t AS uuid), 'MM001', 3, '{}', 'active')"), {"t": t})
        h2 = logic_hash({**rule, "severity": "low"})
        assert rule_identity.register(ses, t, s["run"], [({**rule, "severity": "low"}, h2)]) == {("MM001", h2): 2}
        ses.commit()
        hist = rule_identity.history(ses, t, "MM001")
        assert [(r["revision"], r["source"], r["tenant_version"]) for r in hist] == [(1, "shipped", None),
                                                                                    (2, "tenant_version", 3)]
        assert rule_identity.current(ses, t)["MM001"]["revision"] == 2
        assert rule_identity.current(ses, t, ["nope"]) == {}
        assert rule_identity.snapshot_id(ses, t, s["run"]) is None


def test_backfill_from_details_is_idempotent(s, owner):
    from api.services import rule_identity
    t = s["tid"]
    with owner.begin() as c:
        c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": t})
        for i, h in enumerate(("ha", "hb")):  # two logic hashes of one rule, created a day apart
            vid = str(uuid.uuid4())
            c.execute(text("INSERT INTO analysis_versions (id, tenant_id, status) VALUES (:v, :t, 'complete')"),
                      {"v": vid, "t": t})
            c.execute(text("INSERT INTO findings (version_id, tenant_id, module, check_id, severity, dimension, "
                           "details, created_at) VALUES (:v, :t, 'customer', 'BF1', 'high', 'validity', "
                           "CAST(:d AS jsonb), now() - make_interval(days => :n))"),
                      {"v": vid, "t": t, "d": json.dumps({"rule_hash": h}), "n": 2 - i})
    with session(owner, t) as ses:
        first = rule_identity.backfill(ses, t)
        ses.commit()
        assert first["rule_hash"] == 2 and first["rule_revision"] == 2 and first["done"]
        assert [(r["rule_hash"], r["revision"]) for r in rule_identity.history(ses, t, "BF1")] == [("ha", 1), ("hb", 2)]
        second = rule_identity.backfill(ses, t)
        assert (second["rule_hash"], second["revisions"], second["rule_revision"], second["done"]) == (0, 0, 0, True)
    assert q(owner, t, "SELECT count(*) FROM findings WHERE check_id = 'BF1' AND rule_revision IS NULL")[0][0] == 0


@pytest.mark.perf
def test_register_19000_rules_within_budget(s, owner):
    from api.services import rule_identity
    t = s["tid"]
    rules = [({"id": f"PERF{i}", "module": "customer"}, f"{i:016x}") for i in range(19000)]
    from checks import lifecycle
    from checks.runner import generated_rule_ids
    lifecycle.shipped_rules(), generated_rule_ids()  # the catalogue is read once per process; a run has it already
    with session(owner, t) as ses:
        started = time.monotonic()
        out = rule_identity.register(ses, t, s["run"], rules)
        assert len(out) == 19000 and time.monotonic() - started <= 2
