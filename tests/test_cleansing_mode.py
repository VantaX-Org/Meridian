"""Manual and Auto cleansing modes: SQL shape and route table (no database)."""

from __future__ import annotations

from api.services import cleansing_mode as cm


def test_check_mode() -> None:
    assert cm.check_mode("manual") is None
    assert cm.check_mode("auto") is None
    assert "manual" in (cm.check_mode("sometimes") or "")


def test_event_sql_fills_target() -> None:
    assert ":to" in cm.event_sql(True) and "{to}" not in cm.event_sql(True)
    assert "NULL" in cm.event_sql() and ":to" not in cm.event_sql()


def test_auto_accepts_only_rule_high_confidence_with_value() -> None:
    s = cm.AUTO_ACCEPT_SQL
    assert "proposal_source = 'rule'" in s and "'auto'" in s
    assert cm.SCORE_OF.format(t="it") in s and cm.THRESHOLD_OF.format(t="it") in s
    assert "NOT it.accepted" in s


def test_rule_mode_overrides_object_mode() -> None:
    m = cm.MODE_OF.format(t="it")
    assert m.index("cm.rule_id = it.check_id") < m.index("cm.rule_id IS NULL")
    assert m.rstrip().endswith("'manual')")


def test_allocation_is_bounded_to_the_team() -> None:
    for s in (cm.TEAM_SQL, cm.ALLOCATABLE_SQL, cm.TARGET_OK_SQL):
        assert s.startswith(cm.TEAM_CTE)
        assert ":actor" in s and ":tid" in s
    assert "u.is_active" in cm.TARGET_OK_SQL
    assert "{who}" in cm.QUEUE_SQL and "{mode}" not in cm.QUEUE_SQL


def test_undo_keeps_human_acceptances() -> None:
    assert "action = 'auto_accepted'" in cm.UNDO_AUTO_SQL
    assert "NOT EXISTS" in cm.UNDO_AUTO_SQL and "action = 'accepted'" in cm.UNDO_AUTO_SQL


def test_routes() -> None:
    from api.routes.cleansing_mode import router

    paths = {(r.path, m) for r in router.routes for m in r.methods}
    assert paths >= {("/api/v1/cleansing/modes", "GET"), ("/api/v1/cleansing/modes", "PUT"),
                     ("/api/v1/cleansing/queue", "GET"), ("/api/v1/cleansing/team", "GET"),
                     ("/api/v1/cleansing/allocate", "POST"), ("/api/v1/cleansing/gaps", "GET"),
                     ("/api/v1/cleansing/batches/{batch_id}/undo-auto", "POST"),
                     ("/api/v1/cleansing/auto-batches", "GET"),
                     ("/api/v1/cleansing/threshold-suggestion", "GET")}


def test_queue_says_why_an_item_is_held() -> None:
    from api.services.cleansing_mode import QUEUE_SQL

    assert "AS held_reason" in QUEUE_SQL and "{held}" not in QUEUE_SQL and "{mode}" not in QUEUE_SQL
    for code in ("manual_mode", "not_rule_proposal", "low_confidence", "no_value", "not_applied"):
        assert f"'{code}'" in QUEUE_SQL


def test_auto_batches_route_is_typed() -> None:
    from api.routes.cleansing_mode import AutoBatchesOut, router

    route = next(r for r in router.routes if r.path == "/api/v1/cleansing/auto-batches")
    assert route.response_model is AutoBatchesOut
    out = AutoBatchesOut(batches=[{"id": "b1", "name": "Auto", "status": "draft", "created_at": "2026-12-01T08:00:00",
                                   "version_id": None, "modules": ["sd_customer_master"], "items": 4,
                                   "auto_accepted": 3, "held": 1, "unrouted": 1}])
    assert out.batches[0].auto_accepted == 3 and out.batches[0].modules == ["sd_customer_master"]


def test_accept_queue_is_mine_with_a_value_and_four_eyes() -> None:
    s = cm.ACCEPT_QUEUE_SQL
    assert "it.assigned_to = CAST(:actor AS uuid)" in s and "NOT it.accepted" in s and "b.status = 'draft'" in s
    assert "b.created_by IS DISTINCT FROM" in s and "RETURNING it.id" in s


def test_queue_xlsx_round_trips() -> None:
    from io import BytesIO

    from openpyxl import load_workbook

    ws = load_workbook(BytesIO(cm.queue_xlsx([{"module": "customer", "field": "LAND1", "proposed_value": "ZA"}]))).active
    assert [c.value for c in ws[1]][:2] == ["module", "check_id"]
    assert ws[2][0].value == "customer" and ws[2][5].value == "ZA" and ws[2][1].value in (None, "")


def test_queue_accept_and_export_routes() -> None:
    from api.routes.cleansing_mode import router

    paths = {(r.path, m) for r in router.routes for m in r.methods}
    assert {("/api/v1/cleansing/queue/accept", "POST"), ("/api/v1/cleansing/queue/export", "GET")} <= paths
