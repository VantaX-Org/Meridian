"""Unit of measure normaliser against a system's own T006 / T006A (synthetic rows)."""
from decimal import Decimal

import pytest

from api.services.country_normalisers import (
    normalise_unit, same_dimension, si_factor, unit_dimension, unit_table,
)
from api.services.standardisers import sap_uom

T006 = [
    {"MSEHI": "ST", "DIMID": "AAAADL", "ZAEHL": "1", "NENNR": "1", "EXP10": "0", "ISOCODE": "PCE", "PRIMARY": "X"},
    {"MSEHI": "KG", "DIMID": "MASS", "ZAEHL": "1", "NENNR": "1", "EXP10": "0", "ISOCODE": "KGM", "PRIMARY": "X"},
    {"MSEHI": "G", "DIMID": "MASS", "ZAEHL": "1", "NENNR": "1", "EXP10": "3-", "ISOCODE": "GRM", "PRIMARY": "X"},
    {"MSEHI": "M", "DIMID": "LENGTH", "ZAEHL": "1", "NENNR": "1", "EXP10": "0", "ISOCODE": "MTR", "PRIMARY": "X"},
    {"MSEHI": "L", "DIMID": "VOLUME", "ZAEHL": "1", "NENNR": "1", "EXP10": "-3", "ISOCODE": "LTR", "PRIMARY": "X"},
    {"MSEHI": "PAL", "DIMID": "AAAADL", "ZAEHL": "1", "NENNR": "1", "EXP10": "0", "ISOCODE": "PF", "PRIMARY": "X"},
    {"MSEHI": "BOX", "DIMID": "AAAADL", "ZAEHL": "1", "NENNR": "1", "EXP10": "0", "ISOCODE": "BX", "PRIMARY": ""},
    {"MSEHI": "CAR", "DIMID": "AAAADL", "ZAEHL": "1", "NENNR": "1", "EXP10": "0", "ISOCODE": "", "PRIMARY": ""},
]
T006A = [
    {"SPRAS": "E", "MSEHI": "ST", "MSEH3": "PC", "MSEH6": "PCS", "MSEHT": "Piece", "MSEHL": "Piece"},
    {"SPRAS": "D", "MSEHI": "ST", "MSEH3": "STK", "MSEH6": "STUECK", "MSEHT": "Stueck", "MSEHL": "Stueck"},
    {"SPRAS": "E", "MSEHI": "KG", "MSEH3": "KGM", "MSEH6": "KILOGM", "MSEHT": "Kilogram", "MSEHL": "Kilogram"},
    {"SPRAS": "E", "MSEHI": "PAL", "MSEH3": "PAL", "MSEH6": "PALLET", "MSEHT": "Crate", "MSEHL": "Pallet"},
    {"SPRAS": "E", "MSEHI": "CAR", "MSEH3": "CAR", "MSEH6": "CARTN", "MSEHT": "Crate", "MSEHL": "Carton unit"},
]


@pytest.fixture
def units():
    return unit_table({"T006": T006, "T006A": T006A})


def test_internal_code_is_unchanged(units):
    assert normalise_unit("ST", units).status == "unchanged"


def test_commercial_code_maps_through_t006a(units):
    r = normalise_unit("PC", units)
    assert (r.value, r.status) == ("ST", "normalised")
    assert normalise_unit("STK", units, "D").value == "ST"       # the given language first
    assert normalise_unit("STK", units, "E").value == "ST"       # another language when it names one code


def test_technical_iso_and_text_forms(units):
    assert normalise_unit("UNKNOWN9", units).status == "invalid"
    assert normalise_unit("PALLET", units).value == "PAL"        # MSEH6
    assert normalise_unit("PCE", units).value == "ST"            # primary ISO code
    assert normalise_unit("kilogram", units).value == "KG"       # MSEHL, case ignored
    assert normalise_unit("BX", units).status == "invalid"       # BOX is not the primary unit of its ISO code


def test_ambiguous_is_not_guessed(units):
    r = normalise_unit("crate", units)                            # MSEHT of PAL and CAR
    assert (r.value, r.status) == ("crate", "ambiguous")


def test_never_maps_to_a_code_the_system_lacks(units):
    assert sap_uom("each") == "EA"
    r = normalise_unit("each", units)
    assert (r.value, r.status) == ("each", "invalid")
    ea = unit_table({"T006": T006 + [{"MSEHI": "EA", "DIMID": "AAAADL", "ZAEHL": "1", "NENNR": "1", "EXP10": "0"}]})
    assert normalise_unit("each", ea).value == "EA"


def test_idempotent(units):
    for v in ("ST", "PC", "STK", "PALLET", "PCE", "kilogram", "crate", "each", "nonsense", " kg "):
        once = normalise_unit(v, units)
        assert normalise_unit(once.value, units).value == once.value
    for v in ("each", "kg", "Metre", "weird"):
        once = normalise_unit(v, None)
        assert normalise_unit(once.value, None).value == once.value


def test_without_unit_table_falls_back_to_sap_uom():
    for v in ("each", "KG", "kilogram", "xyz", "m2"):
        assert normalise_unit(v, None).value == sap_uom(v)


def test_word_list_replaces_the_fixed_map_and_a_retired_word_stops_applying():
    base = {"T006": T006 + [{"MSEHI": "EA", "DIMID": "AAAADL", "ZAEHL": "1", "NENNR": "1", "EXP10": "0"}]}
    assert normalise_unit("each", unit_table(base, {"each": "EA"})).value == "EA"
    assert normalise_unit("each", unit_table(base, {})).status == "invalid"


def test_dimension_found_from_iso_code(units):
    assert unit_dimension(units, "mass") == "MASS"
    assert unit_dimension(units, "length") == "LENGTH"
    assert unit_dimension(units, "volume") is None               # no MTQ unit in the table
    assert unit_dimension(unit_table({"T006": [T006[0]]}), "mass") is None


def test_si_factor_and_same_dimension(units):
    assert si_factor(units, "KG") / si_factor(units, "G") == Decimal(1000)
    assert same_dimension(units, "KG", "G") is True
    assert same_dimension(units, "KG", "M") is False
    assert same_dimension(units, "KG", "NOPE") is None
