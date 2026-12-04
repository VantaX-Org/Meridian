import numpy as np
import pandas as pd

from checks.cause_clusters import rule_clusters, segments


def test_one_plant_driving_five_rules_is_one_cluster_and_one_segment():
    rng = np.random.default_rng(7)
    keys = [f"M{i:04d}" for i in range(1000)]
    attrs = pd.DataFrame({"WERKS": ["P9" if i < 100 else f"P{i % 5}" for i in range(1000)],
                          "MATKL": [f"G{i % 7}" for i in range(1000)]}, index=keys)
    bad_plant = set(keys[:100])
    noise = lambda: {k for k in keys[100:] if rng.random() < 0.01}
    failing = {f"R{i}": bad_plant | noise() for i in range(5)}
    failing["R_other"] = {k for k in keys if rng.random() < 0.05}
    clusters = rule_clusters(failing)
    assert len(clusters) == 1 and clusters[0]["rules"] == [f"R{i}" for i in range(5)]
    segs = segments(failing, attrs)
    plant = [s for s in segs if s["column"] == "WERKS"]
    assert len(plant) == 1 and plant[0]["value"] == "P9" and plant[0]["lift"] > 3
    assert not [s for s in segs if s["column"] == "MATKL"]
    assert segments(failing, attrs) == segs  # deterministic
