"""Lane B: stage 1 parser, confidence merge and lexicon rule (W5 spec 6.3 to 6.5). Pure, no database."""
from api.services import attr_extraction as svc

U = svc.units()


def char(values, **kw):
    return {"kind": "characteristic", "id": "100", "name": "MATERIAL", "format": "CHAR", "length": 20, "decimals": 0,
            "unit": None, "single": True, "additional": False, "values": values, "ranges": [], **kw}


def num(unit="MM", **kw):
    return {"kind": "characteristic", "id": "200", "name": "LENGTH", "format": "NUM", "length": 10, "decimals": 1,
            "unit": unit, "single": True, "additional": False, "values": [], "ranges": [], **kw}


def test_allowed_value_with_span():
    text = "VALVE BALL 2IN  ss 316L  FLANGED"
    [hit] = svc.parse(text, char(["SS 316L", "SS304"]), U)
    assert hit["value"] == "SS 316L" and hit["method"] == "allowed_value" and hit["conf"] == 0.95
    assert svc._norm(text[hit["start"]:hit["end"]]) == svc._norm(hit["value"]) and text[hit["start"]:hit["end"]] == "ss 316L"
    assert svc.parse("SS3041", char(["SS304"]), U) == []  # inside a longer token is not a match


def test_number_unit_and_decimal_comma():
    for text, span in (("PIPE 12,5 mm", "12,5 mm"), ("PIPE 12.5mm", "12.5mm")):
        [h] = svc.parse(text, num(), U)
        assert h["value"] == "12.5" and h["unit"] == "MM" and text[h["start"]:h["end"]] == span and h["method"] == "number_unit"
    [h] = svc.parse("PIPE 1,25 cm", num(), U)  # converted to the target unit
    assert (h["value"], h["unit"]) == ("12.5", "MM")
    assert svc._number("1.234,5") == 1234.5 and svc._number("1,234.5") == 1234.5 and svc._number("1,234,567") == 1234567


def test_unknown_unit_goes_to_review():
    [h] = svc.parse("RIB 12 qq", num(), U)
    assert h["outcome"] == "unit_unknown" and "12 qq" == "RIB 12 qq"[h["start"]:h["end"]]
    [h] = svc.parse("RIB 12 mm", num(unit="ZZZ"), U)  # the target's own unit is not in the table
    assert h["outcome"] == "unit_unknown"
    assert svc.parse("RIB 12 kg", num(), U) == []  # another dimension is simply not this target
    assert svc.parse("10 x 20", num(), U) == []  # a dimension separator is not a unit


def test_value_outside_cawn_is_rejected_unless_additional_values():
    t = num(ranges=[(5.0, 10.0)])
    assert svc.parse("12 mm", t, U) == [] and len(svc.parse("7 mm", t, U)) == 1
    assert len(svc.parse("12 mm", {**t, "additional": True}, U)) == 1
    assert svc.valid("WHATEVER", char(["A"], additional=True)) and not svc.valid("WHATEVER", char(["A"]))
    assert svc.parse("123456789 mm", num(length=5), U) == []  # does not fit ANZST


def test_two_values_for_a_single_value_characteristic_are_ambiguous():
    t = char(["RED", "BLUE"])
    cands = [{**c, "source": "MAKT.MAKTX", "language": "E", "text": "RED AND BLUE"} for c in svc.parse("RED AND BLUE", t, U)]
    assert len(cands) == 2
    rows = svc.merge(cands, t, None, None, U, 0.9)
    assert {r["outcome"] for r in rows} == {"ambiguous"} and len(rows) == 2
    multi = svc.merge(cands, {**t, "single": False}, None, None, U, 0.9)
    assert {r["outcome"] for r in multi} == {"proposed"}


def test_confidence_agreement_threshold_and_conflict():
    t = char(["RED"])
    base = {"value": "RED", "value_num": None, "unit": None, "start": 0, "end": 3, "outcome": None, "source": "S",
            "language": "E", "text": "RED"}
    a = {**base, "method": "model_span", "conf": 0.6}
    b = {**base, "method": "lexicon", "conf": 0.96}
    [r] = svc.merge([a, b], t, None, None, U, 0.9)
    assert r["method"] == "lexicon" and abs(r["conf"] - (1 - 0.4 * 0.04)) < 1e-9 and r["outcome"] == "proposed"
    [low] = svc.merge([a], t, None, None, U, 0.9)
    assert low["outcome"] == "review"
    assert svc.merge([a], t, ["red"], None, U, 0.9) == []  # stored value agrees: nothing to propose
    [c] = svc.merge([b], t, ["BLUE"], None, U, 0.9)
    assert c["outcome"] == "conflict" and c["existing_value"] == "BLUE"
    [m] = svc.merge([b], {**t, "single": False}, ["BLUE"], None, U, 0.9)  # a multi-value characteristic just gains one
    assert m["outcome"] == "proposed"
    [o] = svc.merge([{**a, "method": "model_span"}], t, None, None, U, 0.9, {("100", "model_span"): 0.97})
    assert o["conf"] == 0.97 and o["outcome"] == "proposed"  # an observed acceptance rate replaces the prior


def test_field_pattern_targets():
    t = {x["id"]: x for x in svc.field_targets()}
    [h] = svc.parse("BOLT M8 DIN 933 ZINC", t["MARA.NORMT"], U)
    assert h["value"] == "DIN 933" and h["method"] == "pattern"
    [h] = svc.parse("PLATE 100 x 50 X 25", t["MARA.GROES"], U)
    assert h["value"] == "100x50x25"


def test_field_number_unit_converts_to_the_record_unit():
    t = {x["id"]: x for x in svc.field_targets()}["MARA.BRGEW"]
    cands = [{**c, "source": "MAKT.MAKTX", "language": "E", "text": "PUMP 2,5 kg"} for c in svc.parse("PUMP 2,5 kg", t, U)]
    [r] = svc.merge(cands, t, None, "G", U, 0.9)
    assert (r["value"], r["unit"], r["outcome"]) == ("2500", "G", "proposed")
    [r] = svc.merge(cands, t, None, None, U, 0.9)  # the record has no unit: a steward decides
    assert r["outcome"] == "unit_unknown"
    assert svc.merge(cands, t, ["2.5"], "KG", U, 0.9) == []


def test_lexicon_entry_needs_support_and_agreement():
    ok = svc.lexicon_entries([("100", "SS316", "1.4401", 19), ("100", "SS316", "1.4404", 1)])  # 20 objects, 95%
    assert len(ok) == 1 and ok[0]["confidence"] == 0.95 and ok[0]["value"] == "1.4401"
    assert svc.lexicon_entries([("100", "SS316", "1.4401", 19)]) == []  # 19 objects
    assert svc.lexicon_entries([("100", "SS316", "1.4401", 18), ("100", "SS316", "1.4404", 2)]) == []  # 90%
