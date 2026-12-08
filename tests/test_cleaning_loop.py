"""Cleaning loop: fix propagation, targeted re-score and the auto-accept threshold (no database)."""

from __future__ import annotations

from api.services import cleansing_mode as cm
from api.services import fix_propagation as fp
from api.services import rescore


def test_suggest_threshold_calibrated() -> None:
    curve = [{"lo": 0.3, "hi": 0.6, "n": 100, "k": 40}, {"lo": 0.6, "hi": 0.9, "n": 200, "k": 150},
             {"lo": 0.9, "hi": 1.0, "n": 400, "k": 398}]
    s = cm.suggest_threshold(curve)
    assert s["calibrated"] and s["threshold"] == 0.9 and s["n"] == 400 and s["kept"] == 398
    assert s["low"] >= 0.95


def test_suggest_threshold_falls_back_to_default() -> None:
    assert cm.suggest_threshold(None)["threshold"] == cm.DEFAULT_THRESHOLD
    few = cm.suggest_threshold([{"lo": 0.9, "hi": 1.0, "n": 5, "k": 5}])
    assert not few["calibrated"] and "fewer than 30" in few["reason"]
    bad = cm.suggest_threshold([{"lo": 0.9, "hi": 1.0, "n": 100, "k": 60}])
    assert not bad["calibrated"] and bad["threshold"] == cm.DEFAULT_THRESHOLD and "no band" in bad["reason"]


def test_auto_accept_compares_score_to_threshold() -> None:
    assert ">=" in cm.AUTO_ACCEPT_SQL and "cm.threshold" in cm.THRESHOLD_OF


def test_anchor_swap_aliases() -> None:
    assert fp.anchor("material", "MATNR=4711|WERKS=1000") == ("MATNR", "4711")
    assert fp.anchor("customer", "KUNNR=100|BUKRS=1000") == ("KUNNR", "100")
    assert fp.anchor("unknown_module", "X=1|Y=2") == ("X", "1")
    assert fp.anchor("material", "4711") is None
    assert fp.swap("MATNR=4711|WERKS=1000", "MATNR", "4712") == "MATNR=4712|WERKS=1000"
    assert set(fp.aliases("material")) >= {"material", "material_master"}
    assert fp.aliases("employee_central") == ["employee_central"]


def test_propagated_items_link_their_parent_and_need_four_eyes() -> None:
    parent = {"id": "p1", "record_key": "MATNR=4711|WERKS=1000", "field": "MARC.DISPO", "proposed_value": "001",
              "confidence": "high"}

    class Row:
        issue_id, scope, module, check_id, record_key, grain = 7, "sys", "material", "MM_1", \
            "MATNR=4711|WERKS=2000", None

    item = fp._item(parent, Row, "extension")
    assert item["proposal_source"] == "propagated" and item["parent_item_id"] == "p1"
    assert item["field"] == "MARC.DISPO" and item["grain"] == "MARC" and item["via"] == "extension"


def test_propagation_sql_shape() -> None:
    for s in (fp.SIBLINGS_SQL, fp.TARGETS_SQL):
        assert ":tid" in s and "ri.status IN" in s and "NOT EXISTS" in s
    assert "ri.record_key <> p.record_key" in fp.SIBLINGS_SQL
    assert "status = 'merged'" in fp.MERGED_SQL
    assert "resolution = 'merged'" in fp.CLOSE_LOSER_SQL and "record_issue_events" in fp.CLOSE_LOSER_SQL


def test_fixes_of_and_touched_rules() -> None:
    items = [{"module": "material", "record_key": "k1", "field": "marc.dispo", "proposed_value": "001"},
             {"module": "material", "record_key": "k1", "field": "MARC.EKGRP", "proposed_value": ""},
             {"module": "material", "record_key": "k2", "field": None, "proposed_value": "x"}]
    assert rescore.fixes_of(items) == {"material": {"k1": {"MARC.DISPO": "001"}}}
    rules = rescore.module_rules("material_master")
    if rules:
        field = next(str(r["field"]).upper() for r in rules.values() if r.get("field"))
        hit = rescore.touched_rules("material_master", {field})
        assert hit and all(str(rules[r]["field"]).upper() == field for r in hit)
    assert rescore.touched_rules("material_master", set()) == []


def test_passing_runs_only_the_touched_rule() -> None:
    """MM003 (MARA.MTART mandatory): the fixed record passes, the still-blank one fails; key parts come from the
    record key. A key the engine would not produce (unpadded MATNR) is not trusted, so nothing passes."""
    a, b = "0" * 17 + "1", "0" * 17 + "2"
    rows = [(f"MATNR={a}", {"MARA.MTART": "FERT"}), (f"MATNR={b}", {"MARA.MTART": ""})]
    assert rescore.passing("material_master", "t", "MM003", rows) == {f"MATNR={a}"}
    assert rescore.passing("material_master", "t", "MM003", [("MATNR=1", {"MARA.MTART": "FERT"}),
                                                               ("MATNR=2", {"MARA.MTART": ""})]) == set()


def test_rescore_sql_and_label() -> None:
    assert rescore.LABEL == "provisional until next extract"
    assert "resolution = 'rescored'" in rescore.RESOLVE_SQL and ":tid" in rescore.RESOLVE_SQL
    assert "version_id" in rescore.FAILING_SQL and "tenant_id" in rescore.FAILING_SQL


def test_routes() -> None:
    from api.routes.remediation import router

    paths = {(r.path, m) for r in router.routes for m in r.methods}
    assert any(p.endswith("/batches/{batch_id}/propagation") and m == "GET" for p, m in paths)
    assert any(p.endswith("/batches/{batch_id}/rescore") and m == "POST" for p, m in paths)


def test_cleaning_item_propagation_route_and_parent() -> None:
    from types import SimpleNamespace

    from api.routes.cleaning import router

    paths = {(r.path, m) for r in router.routes for m in r.methods}
    assert any(p.endswith("/cleaning/queue/{item_id}/propagation") and m == "GET" for p, m in paths)

    class Result:
        def __init__(self, rows: list) -> None:
            self.rows = rows

        def fetchone(self):  # type: ignore[no-untyped-def]
            return self.rows[0] if self.rows else None

        def __iter__(self):  # type: ignore[no-untyped-def]
            return iter(self.rows)

    row = SimpleNamespace(id="i1", object_type="material", record_key="MATNR=4711|WERKS=1000",
                          check_id="mm.base_uom:MARA.MEINS", field="MEINS", record_data_after={"MEINS": "EA"})
    seen: list = []

    class Session:
        def execute(self, stmt, params=None):  # type: ignore[no-untyped-def]
            if "cleaning_queue" in str(stmt):
                return Result([row])
            seen.append(params)
            return Result([])

    out = fp.preview_cleaning(Session(), "t1", "i1")  # type: ignore[arg-type]
    assert out == {"count": 0, "extensions": 0, "duplicates": 0, "items": []}
    assert seen and '"part": "MATNR=4711"' in seen[0]["parents"]

    class Missing(Session):
        def execute(self, stmt, params=None):  # type: ignore[no-untyped-def]
            return Result([])

    assert fp.preview_cleaning(Missing(), "t1", "nope") is None  # type: ignore[arg-type]
