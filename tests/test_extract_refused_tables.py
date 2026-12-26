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
