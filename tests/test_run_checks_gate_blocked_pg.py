"""The precision gate's hold-back in a whole run (docs/phase2/W6-closeout-spec.md section 8), against Postgres.

The run is the checkpoint test's task harness: the real ``run_checks`` task with its storage, scoring and metadata
code. Only the rule engine is a stand-in (as there), and it fails every tenant rule it is handed in ``extra_rules``,
so a custom rule that reaches the engine has a stored finding and one that does not has none."""
from __future__ import annotations

import json

import pytest
from sqlalchemy import text

from tests.rule_w2_support import PG, new_version, q, session  # noqa: F401
from tests.test_rule_identity_pg import run
from tests.test_run_checks_checkpoint_pg import MATNR, FakeRules, _result, _version, engines  # noqa: F401

pytestmark = PG
HELD, PASSED = "CUS-GATE-1", "CUS-GATE-2"
MODULE = "material_master"


class TenantRules(FakeRules):
    """The fake engine, plus one failing result per custom rule the task passes in ``extra_rules``."""

    def __call__(self, module, frames, tenant_id, *, extra_rules=(), **kw):
        out = super().__call__(module, frames, tenant_id, **kw)
        for r in extra_rules:
            if r.get("id") in (HELD, PASSED):
                res = _result(module, r["id"], "MARA.MTART", "MARA", [f"MATNR={MATNR[0]}"])
                kw["on_result"](res)
                out.append(res)
        return out


def _setup(owner, tid) -> None:
    """Two custom rules on the tenant; ``PASSED`` has a passed review. The tenant is grandfathered first, so the
    back-fill of the gate's first run does not give both rules a review."""
    from api.services import rule_gate
    with session(owner, tid) as ses:
        rule_gate.grandfather(ses, tid)
        ses.commit()
    for rid in (HELD, PASSED):
        q(owner, tid, "INSERT INTO rules (tenant_id, name, module, category, severity, enabled, conditions, source) "
                      "VALUES (:t, :n, :m, 'validity', 'high', true, CAST(:c AS jsonb), 'custom')",
          t=tid, n=f"{rid}: material type is set", m=MODULE, c=json.dumps({"type": "required", "field": "MARA.MTART"}))
    q(owner, tid, "INSERT INTO rule_gate_reviews (tenant_id, source, source_ref, module, rule_id, rule_hash, rule_body, "
                  "status, sample_size, created_by_label, thresholds) VALUES (:t, 'authored', :r, :m, :rid, 'h1', "
                  "'{}'::jsonb, 'passed', 30, 'tester', '{}'::jsonb)", t=tid, r=f"{MODULE}:{PASSED}", m=MODULE, rid=PASSED)


def _findings(owner, tid, vid) -> set[str]:
    return {r[0] for r in q(owner, tid, "SELECT check_id FROM findings WHERE version_id = :v AND check_id LIKE 'CUS-GATE-%'", v=vid)}


def test_custom_rule_without_a_passed_review_is_not_run_and_is_named(engines, monkeypatch):
    from api.config import settings
    monkeypatch.setattr(settings, "rule_gate", "enforce")
    owner, app = engines
    tid, vid = new_version(owner)
    _setup(owner, tid)
    run(app, tid, vid, TenantRules())
    assert _findings(owner, tid, vid) == {PASSED}  # the reviewed rule ran and has a finding; the other did not run
    assert _version(owner, vid)[2]["gate_blocked"] == [HELD]  # and the run says which rule was held back
    # the reason is the gate's one reason: no passed sample review. The run stores the ids, the reason is the review lookup
    assert q(owner, tid, "SELECT count(*) FROM rule_gate_reviews WHERE rule_id = :r AND status IN "
                         "('passed', 'provisional', 'grandfathered')", r=HELD)[0][0] == 0


@pytest.mark.parametrize("mode", ["off", "advise"])
def test_gate_not_enforcing_blocks_nothing(engines, monkeypatch, mode):
    from api.config import settings
    monkeypatch.setattr(settings, "rule_gate", mode)
    owner, app = engines
    tid, vid = new_version(owner)
    _setup(owner, tid)
    run(app, tid, vid, TenantRules())
    assert _findings(owner, tid, vid) == {HELD, PASSED}  # both ran
    assert not _version(owner, vid)[2].get("gate_blocked")  # nothing is named
