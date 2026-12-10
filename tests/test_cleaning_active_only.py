from checks.record_context import drop_inactive


def test_inactive_employees_are_skipped_unknown_kept():
    index = {"u1": {"employee.status": "A"}, "u2": {"employee.status": "T"}, "u3": {"employee.status": "R"}}
    cands = [{"record_key": f"USERID={u}"} for u in ("u1", "u2", "u3", "u4")]
    kept, dropped = drop_inactive(cands, index)
    assert [c["record_key"] for c in kept] == ["USERID=u1", "USERID=u4"]
    assert dropped == 2


def test_person_keyed_record_maps_to_user():
    kept, dropped = drop_inactive([{"record_key": "PERSON_ID=p1"}], {"u1": {"employee.status": "T"}}, {"p1": "u1"})
    assert kept == [] and dropped == 1
