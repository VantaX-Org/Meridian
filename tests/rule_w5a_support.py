"""Helpers of the lane A (precision gate, intent check) Postgres tests. Same seed as tests/m2_seed.py: ``s["user"]`` is
Ann (admin), ``s["bob"]`` a steward, ``s["cara"]`` an approver; ``s["run"]`` is a finished run."""
from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import text

from api.services import rule_gate
from tests.test_ledger_support import PG, owner, q, s, session  # noqa: F401

MODULE = "accounts_payable"
BODY = {"check_class": "null_check", "field": "LFA1.LAND1", "dimension": "completeness", "message": "Country is mandatory"}
ANN = lambda s: {"user_id": s["user"], "label": "ann"}  # noqa: E731
BOB = lambda s: {"user_id": s["bob"], "label": "bob"}  # noqa: E731


@pytest.fixture(autouse=True)
def no_broker(monkeypatch):
    """Nothing is sent to Celery; the tests play the worker."""
    sent = []
    monkeypatch.setattr(rule_gate, "_queue", lambda task, tenant, *a: sent.append((task, a)))
    return sent


def proposal(owner, s, body=None, module=MODULE) -> str:
    pid = str(uuid.uuid4())
    q(owner, s["tid"], "INSERT INTO learned_rule_proposals (id, tenant_id, module, kind, table_name, field, fingerprint, "
                       "body, confidence, support_rows, violations) VALUES (:i, :t, :m, 'null', 'LFA1', 'LFA1.LAND1', :f, "
                       "CAST(:b AS jsonb), 1, 100, 5)", i=pid, t=s["tid"], m=module, f=pid, b=json.dumps(body or BODY))
    return pid


def sample(n=30, hits=None, start=0, top_up=False) -> dict:
    """What ``checks.runner.failing_sample`` returns for ``n`` drawn of ``hits`` failing records."""
    hits = n if hits is None else hits
    return {"evaluated": True, "reason": None, "population": 1000, "hits": hits, "census": hits <= n,
            "keys": [f"LIFNR={i:08d}" for i in range(start, start + n)],
            "values": [{"LFA1.LAND1": ""} for _ in range(n)], "grain": "LFA1", "strata": None, "top_up": top_up}


def judge(ses, tid, rid, correct, wrong=0, unsure=0, actor=None):
    """Answer every open row of review ``rid`` (correct first, then wrong, then unsure) and return the answers."""
    ids = [r[0] for r in ses.execute(text("SELECT id::text FROM rule_gate_samples WHERE review_id = CAST(:r AS uuid) "
                                          "AND verdict IS NULL ORDER BY ordinal"), {"r": rid})]
    verdicts = ["correct"] * correct + ["wrong"] * wrong + ["unsure"] * unsure
    assert len(ids) >= len(verdicts)
    return rule_gate.answer(ses, tid, rid, [{"sample_id": i, "verdict": v} for i, v in zip(ids, verdicts)],
                            actor or {"user_id": None, "label": "tester"})


def review_of(ses, tid, cand, n=30, correct=None, wrong=0, hits=None, closer=None, version=None):
    """Open the review of ``cand``, play the worker, answer and close it. Returns the closed review."""
    with pytest.raises(rule_gate.GateRequired) as e:
        rule_gate.require(ses, tid, cand)
    rid = e.value.review["id"]
    rule_gate.fill_sample(ses, tid, rid, sample(n, hits), version or ses.execute(
        text("SELECT id::text FROM analysis_versions WHERE tenant_id = CAST(:t AS uuid) LIMIT 1"), {"t": tid}).scalar())
    judge(ses, tid, rid, n - wrong if correct is None else correct, wrong)
    return rule_gate.close(ses, tid, rid, closer or {"user_id": None, "label": "tester"})


def suppressed(ses, rule_id) -> bool:
    return bool(ses.execute(text("SELECT 1 FROM rule_suppressions WHERE check_id = :c AND record_key IS NULL "
                                 "AND expires_at > now()"), {"c": rule_id}).scalar())
