"""Unsupervised Fellegi-Sunter: EM recovers m, u and the match prevalence from simulated agreement patterns,
and calibrate() falls back to it, labelled as an estimate, when steward decisions are too few."""
import numpy as np

from api.services.match_calibration import calibrate, em_estimate, recommended_weights

M = np.array([0.95, 0.85, 0.9, 0.7])
U = np.array([0.05, 0.2, 0.01, 0.3])
P = 0.2


def _simulate(n: int = 20_000, seed: int = 7) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    is_match = rng.random(n) < P
    prob = np.where(is_match[:, None], M, U)
    agree = (rng.random((n, len(M))) < prob).astype(float)
    present = (rng.random((n, len(M))) > 0.1).astype(float)  # one value in ten missing
    return agree, present, is_match


def test_em_recovers_known_m_u_and_prevalence() -> None:
    agree, present, _ = _simulate()
    m, u, p, _ = em_estimate(agree, present)
    assert np.all(np.abs(m - M) < 0.05), m
    assert np.all(np.abs(u - U) < 0.05), u
    assert abs(p - P) < 0.05


def test_em_is_deterministic_and_seeding_with_labels_keeps_them() -> None:
    agree, present, truth = _simulate(5_000, seed=3)
    assert np.array_equal(em_estimate(agree, present)[0], em_estimate(agree, present)[0])
    labels = np.full(len(truth), np.nan)
    labels[:40] = truth[:40]
    m, u, _, _ = em_estimate(agree, present, labels)
    assert np.all(np.abs(m - M) < 0.05) and np.all(np.abs(u - U) < 0.05)


RULES = [{"field": f"F{i}", "match_type": "exact", "weight": 25, "threshold": 1.0} for i in range(len(M))]


def _pairs(agree: np.ndarray, present: np.ndarray, decisions: dict[int, str]) -> list[dict]:
    return [{"steward_decision": decisions.get(i),
             "field_scores": {f"F{j}": ({"skipped": True} if not present[i, j] else {"score": float(agree[i, j])})
                              for j in range(len(M))}}
            for i in range(len(agree))]


def test_calibrate_estimates_weights_for_a_new_tenant() -> None:
    agree, present, truth = _simulate(3_000, seed=11)
    res = calibrate(RULES, _pairs(agree, present, {}))
    assert res["status"] == "insufficient"
    src = res["weights_source"]
    assert src["kind"] == "estimated" and src["text"] == "estimated from 3000 unlabelled pairs"
    assert abs(src["prevalence"] - P) < 0.05
    w = recommended_weights(res)
    assert w is not None and w["F2"] == max(w.values())  # the field that almost never agrees by chance

    decisions = {i: ("accept" if truth[i] else "reject") for i in range(5)}
    seeded = calibrate(RULES, _pairs(agree, present, decisions))["weights_source"]
    assert seeded["text"] == "estimated from 2995 unlabelled pairs, seeded with 5 decisions"


def test_enough_decisions_keep_the_supervised_estimate() -> None:
    agree, present, truth = _simulate(400, seed=5)
    idx_m, idx_u = np.flatnonzero(truth)[:12], np.flatnonzero(~truth)[:12]
    decisions = {int(i): "accept" for i in idx_m} | {int(i): "reject" for i in idx_u}
    res = calibrate(RULES, _pairs(agree, present, decisions))
    assert res["status"] == "ready" and res["weights_source"]["text"] == "learned from 24 decisions"


def test_too_few_pairs_give_no_weights() -> None:
    agree, present, _ = _simulate(50, seed=1)
    res = calibrate(RULES, _pairs(agree, present, {}))
    assert res["weights_source"]["kind"] == "none" and recommended_weights(res) is None
