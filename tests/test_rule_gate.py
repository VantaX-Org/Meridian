"""Precision gate: pure parts and the enforcement modes (docs/phase2/W5-scale-aletheia-spec.md section 4), no database."""
import pytest

from api.services import rule_gate as g

TH = {"sample": 30, "min_low": 0.80, "min_precision": 0.90, "min_evidence": 10, "provisional_days": 90}


def test_wilson_golden_values():
    assert [round(g.wilson_low(k, 30), 3) for k in (30, 29, 28)] == [0.886, 0.833, 0.787]


@pytest.mark.parametrize("args,want", [
    ((0, 0, 0, 0, False), "provisional"),      # a rule that flags nothing
    ((9, 0, 0, 9, True), "provisional"),       # census below the evidence floor, nothing wrong
    ((8, 1, 0, 9, True), "failed"),            # below the floor and one wrong
    ((10, 0, 0, 10, True), "passed"),          # census at the floor, precision 1.0
    ((9, 1, 0, 10, True), "passed"),           # census precision 0.90 meets the bar
    ((8, 2, 0, 10, True), "failed"),           # census precision 0.80 does not
    ((30, 0, 0, 5000, False), "passed"),       # sample: lower bound 0.886
    ((29, 1, 0, 5000, False), "passed"),       # 0.833
    ((28, 2, 0, 5000, False), "failed"),       # 0.787
    ((20, 0, 10, 5000, False), "passed"),      # unsure rows are not judged: 20 of 20 -> 0.839
])
def test_decide_table(args, want):
    correct, wrong, unsure, hits, census = args
    status, reason = g.decide(correct, wrong, unsure, hits, census, TH)
    assert status == want and (reason is None) == (want == "passed")


def test_candidate_hash_ignores_severity_and_message():
    body = {"check_class": "null_check", "field": "MARA.MATKL", "severity": "high", "message": "Group is empty",
            "why_it_matters": "x", "applies_when": {"MARA.MTART": ["FERT"]}}
    h = g.candidate_hash(body)
    assert len(h) == 16
    assert g.candidate_hash({**body, "severity": "low", "message": "other words", "why_it_matters": "y"}) == h
    assert g.candidate_hash({**body, "field": "MARA.MTART"}) != h
    assert g.candidate_hash({**body, "applies_when": {"MARA.MTART": ["HALB"]}}) != h


class _Rules:
    """require() with the table reads replaced: reviews by status."""

    def __init__(self, monkeypatch, mode, existing=None):
        self.opened = []
        monkeypatch.setattr(g, "mode", lambda: mode)
        monkeypatch.setattr(g, "_find", lambda s, t, c: existing)
        monkeypatch.setattr(g, "open_review",
                            lambda s, t, c, actor=None, intent_id=None: self.opened.append(c) or {"id": "r1", "status": "sampling"})


CAND = g.Candidate("learned", "p1", "material_master", None, {"check_class": "null_check", "field": "MARA.MATKL"})


def test_require_off_returns_nothing_and_opens_nothing(monkeypatch):
    r = _Rules(monkeypatch, "off")
    assert g.require(None, "t", CAND) is None and r.opened == []


def test_require_without_a_review_opens_one_and_raises(monkeypatch):
    r = _Rules(monkeypatch, "enforce")
    with pytest.raises(g.GateRequired) as e:
        g.require(None, "t", CAND)
    assert e.value.review["id"] == "r1" and r.opened == [CAND]


@pytest.mark.parametrize("status", ["passed", "provisional", "grandfathered"])
def test_require_passes_a_passing_review(monkeypatch, status):
    _Rules(monkeypatch, "enforce", {"id": "r1", "status": status})
    assert g.require(None, "t", CAND)["status"] == status


@pytest.mark.parametrize("status", ["open", "failed", "sampling"])
def test_require_refuses_a_review_that_does_not_pass(monkeypatch, status):
    _Rules(monkeypatch, "enforce", {"id": "r1", "status": status})
    with pytest.raises(g.GateRequired):
        g.require(None, "t", CAND)


def test_revoked_review_starts_again(monkeypatch):
    r = _Rules(monkeypatch, "enforce", {"id": "r1", "status": "revoked"})
    with pytest.raises(g.GateRequired):
        g.require(None, "t", CAND)
    assert r.opened == [CAND]


def test_advise_mode_blocks_nothing(monkeypatch):
    _Rules(monkeypatch, "advise")
    out = g.require(None, "t", CAND)
    assert out["advice"] is True and out["status"] == "sampling"
