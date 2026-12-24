"""Field detail in the source edit guard: the pure part (docs/phase2/W6-closeout-spec.md section 3.8)."""
from api.services.source_guard import MAX_CHANGED_FIELDS, field_name, judged_changed, narrow_positions
from sap.change_documents import CLASS_TABLES

TABLES = CLASS_TABLES["MATERIAL"][1]
KEY = "MATNR=000000000000000100"


def pos(tab, fname, tabkey="800000000000000000100", ind="U"):
    return {"TABNAME": tab, "TABKEY": tabkey, "FNAME": fname, "CHNGIND": ind}


def test_key_narrowing_by_tabkey():
    mine, other = pos("MARA", "MTART"), pos("MARA", "MATKL", tabkey="800000000000000000200")
    reported, own = narrow_positions([mine, other], "MARA", KEY, TABLES)
    assert reported == own == ["MARA.MTART"]


def test_other_table_of_the_class_is_reported_but_never_judged():
    reported, own = narrow_positions([pos("MAKT", "MAKTX"), pos("ZZZ", "X")], "MARA", KEY, TABLES)
    assert reported == ["MAKT.MAKTX"] and own == []


def test_key_marker_names_a_created_or_deleted_row():
    assert field_name("MARC", "KEY", "I") == "MARC.(row created)"
    assert field_name("MARC", "KEY", "D") == "MARC.(row deleted)"
    assert field_name("MARC", "KEY", "E") == "MARC.(row deleted)"
    reported, _ = narrow_positions([pos("MARA", "KEY", ind="I")], "MARA", KEY, TABLES)
    assert reported == ["MARA.(row created)"]


def test_changed_fields_are_capped_at_fifty_sorted_distinct():
    many = [pos("MARA", f"F{i:03d}") for i in range(80)] + [pos("MARA", "F000")]
    reported, own = narrow_positions(many, "MARA", KEY, TABLES)
    assert len(reported) == MAX_CHANGED_FIELDS and reported == sorted(set(reported)) and len(set(reported)) == 50
    assert len(own) == 80


def test_judged_field_true_false_and_null():
    reported, own = narrow_positions([pos("MARA", "MTART")], "MARA", KEY, TABLES)
    assert judged_changed(own, reported, ["MARA.MTART", "MARA.MATNR"], "MARA") is True
    assert judged_changed(own, reported, ["MARA.MATKL"], "MARA") is False
    assert judged_changed(own, reported, ["MTART"], "MARA") is True      # a plain name is the grain table's field
    assert judged_changed([], [], ["MARA.MTART"], "MARA") is None        # no positions: no field detail
    assert judged_changed(own, reported, [], "MARA") is None             # the decision names no field
    # only another table changed: positions exist and none is judged
    r2, o2 = narrow_positions([pos("MAKT", "MAKTX")], "MARA", KEY, TABLES)
    assert judged_changed(o2, r2, ["MARA.MTART"], "MARA") is False
