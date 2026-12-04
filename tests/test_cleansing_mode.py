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
    assert "proposal_source = 'rule'" in s and "confidence = 'high'" in s and "'auto'" in s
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
                     ("/api/v1/cleansing/batches/{batch_id}/undo-auto", "POST")}
