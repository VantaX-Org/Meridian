"""Advisory rules in a run and in the work around it (docs/phase2/W2-semantic-spec.md section 6.4), against Postgres.

The run is the checkpoint test's fake rule engine through the task's own storage, scoring and fingerprint code."""
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.rule_w2_support import PG, new_version, owner, q, s, session  # noqa: F401
from tests.test_rule_identity_pg import HashedRules, run
from tests.test_run_checks_checkpoint_pg import RULES, _version, engines  # noqa: F401

pytestmark = PG
MM1 = "CKPT-MM-1"


@pytest.fixture(autouse=True)
def tuning_on(monkeypatch):
    from api.config import settings
    monkeypatch.setattr(settings, "rule_tuning", "on")


def advise(owner, tid, check, state="advisory") -> None:
    q(owner, tid, 'INSERT INTO rule_demotions (tenant_id, check_id, rule_hash, module, state, floor, "precision", '
                  "n_eff, actors) VALUES (:t, :c, '', 'material_master', :s, 0.8, 0.4, 40, 2)", t=tid, c=check, s=state)


class Critical(HashedRules):
    """The first rule of material_master is critical, so counting it would cap the module's score."""

    def __call__(self, module, frames, tenant_id, **kw):
        out = super().__call__(module, frames, tenant_id, **kw)
        for r in out:
            if r.check_id == MM1:
                r.severity = "critical"
        return out


def score(owner, vid, key="composite_score"):
    return _version(owner, vid)[1]["material_master"][key]


def test_advisory_rule_runs_and_is_marked(engines):
    owner_e, app = engines
    tid, vid = new_version(owner_e)
    advise(owner_e, tid, MM1)
    run(app, tid, vid, HashedRules())
    row = q(owner_e, tid, "SELECT advisory, details->'advisory'->>'floor', affected_count FROM findings "
                          "WHERE version_id = :v AND check_id = :c", v=vid, c=MM1)[0]
    assert row[0] is True and float(row[1]) == 0.8 and row[2] == 2  # it ran, and says why it is out of the score
    assert q(owner_e, tid, "SELECT count(*) FROM finding_records WHERE version_id = :v AND check_id = :c",
             v=vid, c=MM1)[0][0] == 2  # its failing records are stored and reviewable
    assert q(owner_e, tid, "SELECT count(*) FROM findings WHERE version_id = :v AND advisory", v=vid)[0][0] == 1


def test_advisory_rule_is_out_of_the_score(engines):
    from unittest.mock import patch
    owner_e, app = engines
    tid, counted = new_version(owner_e)
    _, advisory = new_version(owner_e, tid)
    _, without = new_version(owner_e, tid)
    run(app, tid, counted, Critical())
    advise(owner_e, tid, MM1)
    run(app, tid, advisory, Critical())
    rest = {"material_master": RULES["material_master"][1:]}
    with patch.dict("tests.test_run_checks_checkpoint_pg.RULES", rest):
        run(app, tid, without, Critical())
    assert score(owner_e, advisory) == score(owner_e, without)  # as if the rule had not run
    assert score(owner_e, counted) <= score(owner_e, advisory)  # and it did count before
    assert score(owner_e, advisory, "critical_count") == 0  # a critical advisory rule caps nothing
    assert score(owner_e, counted, "critical_count") == 1


def test_record_failing_only_advisory_rules_is_clean(engines):
    from unittest.mock import patch
    owner_e, app = engines
    tid, counted = new_version(owner_e)
    _, advisory = new_version(owner_e, tid)
    _, without = new_version(owner_e, tid)
    run(app, tid, counted, HashedRules())
    advise(owner_e, tid, MM1)
    advise(owner_e, tid, "CKPT-MM-2")
    run(app, tid, advisory, HashedRules())
    with patch.dict("tests.test_run_checks_checkpoint_pg.RULES", {"material_master": RULES["material_master"][2:]}):
        run(app, tid, without, HashedRules())
    a, b, c = (_version(owner_e, v)[1]["material_master"].get("clean_record_pct") for v in (advisory, without, counted))
    assert a == b  # records failing only advisory rules are clean, as if those rules had not run
    if c is not None:
        assert c < a


def test_advisory_set_is_in_the_rule_set_fingerprint(engines):
    owner_e, app = engines
    tid, before = new_version(owner_e)
    _, after = new_version(owner_e, tid)
    run(app, tid, before, HashedRules())
    advise(owner_e, tid, MM1)
    run(app, tid, after, HashedRules())
    assert _version(owner_e, before)[2]["rule_set"] != _version(owner_e, after)[2]["rule_set"]


def test_shadow_rows_do_not_make_a_rule_advisory(engines, monkeypatch):
    from api.config import settings
    monkeypatch.setattr(settings, "rule_tuning", "shadow")
    owner_e, app = engines
    tid, vid = new_version(owner_e)
    advise(owner_e, tid, MM1, "advisory")  # left over from a time the engine was on
    run(app, tid, vid, HashedRules())
    assert q(owner_e, tid, "SELECT advisory FROM findings WHERE version_id = :v AND check_id = :c",
             v=vid, c=MM1)[0][0] is False


def test_advisory_issues_get_no_sla_or_auto_assignment(s, owner, monkeypatch):
    from api.services import triage
    t = s["tid"]
    q(owner, t, 'INSERT INTO rule_demotions (tenant_id, check_id, rule_hash, module, state) '
                "VALUES (:t, 'MM014', '', 'material_master', 'advisory')", t=t)
    q(owner, t, "UPDATE record_issues SET assigned_to = :b, assigned_at = now() WHERE tenant_id = :t AND check_id = "
                "'MM031'", t=t, b=s["bob"])  # an assigned issue of a rule that counts: it gets a clock
    with session(owner, t) as ses:
        out = triage.run_tenant(ses, t)
        ses.commit()
    assert q(owner, t, "SELECT count(*) FROM record_issues WHERE tenant_id = :t AND check_id = 'MM014' "
                       "AND assigned_to IS NOT NULL", t=t)[0][0] == 0
    assert q(owner, t, "SELECT count(*) FROM record_issues WHERE tenant_id = :t AND check_id = 'MM031' "
                       "AND sla_started_at IS NOT NULL", t=t)[0][0] == 1
    q(owner, t, "UPDATE record_issues SET assigned_to = :b, assigned_at = now() WHERE tenant_id = :t AND "
                "check_id = 'MM014'", t=t, b=s["bob"])
    with session(owner, t) as ses:
        triage.apply_sla(ses, t)
        ses.commit()
    assert q(owner, t, "SELECT count(*) FROM record_issues WHERE tenant_id = :t AND check_id = 'MM014' "
                       "AND sla_started_at IS NOT NULL", t=t)[0][0] == 0  # assigned by hand, still no clock
    q(owner, t, "DELETE FROM rule_demotions WHERE tenant_id = :t", t=t)  # the rule counts again
    with session(owner, t) as ses:
        triage.apply_sla(ses, t)
        ses.commit()
    assert q(owner, t, "SELECT count(*) FROM record_issues WHERE tenant_id = :t AND check_id = 'MM014' "
                       "AND sla_started_at IS NOT NULL", t=t)[0][0] == 3
