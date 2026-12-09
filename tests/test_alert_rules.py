"""docker/monitoring/prometheus/alerts.yml: every rule is well formed and only uses metrics the app exports."""
from __future__ import annotations

import re
from pathlib import Path

import yaml

RULES = Path(__file__).parents[1] / "docker/monitoring/prometheus/alerts.yml"


def _alerts():
    return [r for g in yaml.safe_load(RULES.read_text())["groups"] for r in g["rules"] if "alert" in r]


def test_alerts_are_well_formed_and_unique():
    alerts = _alerts()
    names = [a["alert"] for a in alerts]
    assert len(names) == len(set(names)) and {"StuckJobs", "CeleryTaskFailures", "JobRegistryUnreadable"} <= set(names)
    for a in alerts:
        assert a["labels"]["severity"] in {"warning", "critical"} and a["annotations"]["summary"], a["alert"]


def test_alerts_reference_only_exported_metrics():
    from api.utils.metrics import REGISTRY

    exported = {m.name for m in REGISTRY.collect()}
    exported |= {n + s for n in list(exported) for s in ("_total", "_bucket", "_count", "_sum")}
    for a in _alerts():
        for metric in re.findall(r"\bmeridian_[a-z_]+", a["expr"]):
            assert metric in exported, f"{a['alert']} uses unknown metric {metric}"
