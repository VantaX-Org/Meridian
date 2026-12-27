from workers.tasks.run_extraction import refused_reason


def test_refused_tables_are_counted_with_the_first_sap_message():
    cov = [{"table": "MARA", "status": "failed", "detail": "You are not authorized to perform this activity"},
           {"table": "MARC", "status": "failed", "detail": "x"},
           {"table": "VBUK", "status": "live", "rows": 0},
           {"table": "T001", "status": "live", "purpose": "config"}]
    assert refused_reason(cov) == "SAP refused 2 of 3 tables: You are not authorized to perform this activity"


def test_no_refusal_gives_none():
    assert refused_reason([{"table": "MARA", "status": "live", "rows": 0}]) is None
    assert refused_reason([{"table": "CDHDR:delta", "status": "failed"}]) is None


def test_a_table_sap_counts_but_returns_empty_is_marked_not_read():
    from workers.tasks.run_extraction import mark_silent_zeros
    cov = [{"table": "MAKT", "status": "live", "rows": 0, "source_rows": 5},
           {"table": "MARA", "status": "live", "rows": 5, "source_rows": 5},
           {"table": "EMPTY", "status": "live", "rows": 0, "source_rows": 0},
           {"table": "WIN", "status": "live", "rows": 0, "source_rows": 9, "window": "ERDAT >= '20260101'"},
           {"table": "DLT", "status": "live", "rows": 0, "source_rows": 9, "delta": {"changed": 0}}]
    assert mark_silent_zeros(cov) == 1
    assert cov[0]["status"] == "not_read" and cov[0]["complete"] is False
    assert [c["status"] for c in cov[1:]] == ["live"] * 4
    assert refused_reason(cov).startswith("SAP refused 1 of 5 tables: SAP counts rows")
