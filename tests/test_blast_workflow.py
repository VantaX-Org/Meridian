"""Lane C: workflow additions that need no database: the merge kind, its link, the three facts, BLAST_STEP."""
from api.services import workflow


def test_merge_is_a_workflow_kind_with_a_default_and_a_link():
    assert "merge" in workflow.OBJECT_KINDS and "merge" in workflow.DEFAULTS
    assert workflow.link_of("merge", "abc") == "/mdm/match/abc"
    workflow.parse(workflow.DEFAULTS["merge"][2])


def test_blast_facts_are_documented_and_testable_in_conditions():
    for f in ("blast_level", "blast_codes", "open_documents"):
        assert f in workflow.FACTS
    cond = workflow.Condition(fact="blast_codes", op="contains", value="merge_open_documents")
    assert workflow.holds(cond, {"blast_codes": ["merge_open_documents"]})


def test_blast_step_is_a_four_eyes_step_of_its_own():
    assert workflow.BLAST_STEP.name == "Open document approval" and workflow.BLAST_STEP.name != workflow.CRITICAL_STEP.name
    assert workflow.BLAST_STEP.requester_may_approve is False
    assert workflow._extra_step("fix_batch") is workflow.BLAST_STEP and workflow._extra_step("change_request") is workflow.CRITICAL_STEP


def test_the_four_existing_proven_metrics_are_untouched():
    from datetime import date

    from api.services import proven_cost as pc
    from checks.frames import TableFrames

    rows = pc.compute(TableFrames({}), date(2026, 1, 1), {}, {}) if hasattr(TableFrames, "__init__") else []
    assert [r["metric"] for r in rows] == ["late_po", "grir_uom_variance", "blocked_sales", "duplicate_payment"]
    assert not any(m in {r["metric"] for r in rows} for m in pc.EXPOSURE_METRICS)
