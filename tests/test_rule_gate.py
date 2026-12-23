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


# ---- the extractor source samples from the run's artefact (workers/tasks/rule_gate.extractor_sample)

def _artefact(tmp_path, monkeypatch, n: int):
    import pyarrow as pa
    import pyarrow.parquet as pq

    from api.config import settings

    monkeypatch.setenv("MERIDIAN_SNAPSHOT_FS", f"local:{tmp_path}")
    key = "attrs/t/run1.parquet"
    path = tmp_path / settings.minio_bucket_uploads / key
    path.parent.mkdir(parents=True)
    rows = [{"object_key": f"MATNR={i:018d}", "target": "LENGTH", "target_name": "Length", "value": str(i), "span_text": f"{i} mm",
             "existing_value": None, "confidence": 0.9, "method": "number_unit", "outcome": "proposed"} for i in range(n)]
    rows += [{"object_key": "MATNR=X", "target": "LENGTH", "target_name": "Length", "value": "1", "span_text": "1 mm",
              "existing_value": None, "confidence": 0.4, "method": "number_unit", "outcome": "review"}]
    pq.write_table(pa.Table.from_pylist(rows), path)
    return key


class _Session:
    def __init__(self, row):
        self.row = row

    def execute(self, *_a, **_k):
        row = self.row
        return type("R", (), {"fetchone": lambda s: row})()


def test_extractor_sample_is_uniform_reproducible_and_only_proposed(tmp_path, monkeypatch):
    from workers.tasks.rule_gate import extractor_sample

    key = _artefact(tmp_path, monkeypatch, 100)
    review = {"rule_body": {"run_id": "r1", "target": "LENGTH", "method": "number_unit", "artefact_sha256": "abc"}}
    ses = _Session((key, "abc", "00000000-0000-0000-0000-000000000001"))
    a, b = extractor_sample(ses, review, 30, 7), extractor_sample(ses, review, 30, 7)
    assert a["evaluated"] and a["hits"] == 100 and a["census"] is False and len(a["keys"]) == 30 == len(set(a["keys"]))
    assert a["keys"] == b["keys"] and "MATNR=X" not in a["keys"]  # same seed, same sample; "review" outcomes are not proposals
    assert extractor_sample(ses, review, 200, 7)["census"] is True
    assert a["values"][0].keys() == {"value", "span", "held", "confidence"}


def test_extractor_sample_refuses_a_changed_artefact(tmp_path, monkeypatch):
    from workers.tasks.rule_gate import extractor_sample

    key = _artefact(tmp_path, monkeypatch, 5)
    out = extractor_sample(_Session((key, "other", None)), {"rule_body": {"run_id": "r1", "target": "LENGTH", "method": "m", "artefact_sha256": "abc"}}, 30, 1)
    assert out["evaluated"] is False and "changed" in out["reason"]
    assert extractor_sample(_Session(None), {"rule_body": {"run_id": "r1"}}, 30, 1)["evaluated"] is False
