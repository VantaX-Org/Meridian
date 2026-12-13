"""Edge cases of the four match_engine scorers: exact, fuzzy, phonetic and numeric_range."""
import pytest

from api.services.match_engine import (
    SCORERS, _exact_scorer, _fuzzy_scorer, _numeric_range_scorer, _phonetic_scorer,
)


def test_dispatch_covers_the_four_kinds() -> None:
    assert set(SCORERS) == {"exact", "fuzzy", "phonetic", "numeric_range"}


@pytest.mark.parametrize("a,b,want", [
    ("ACME", "acme", 1.0), ("  ACME ", "acme", 1.0), ("ACME", "ACME Ltd", 0.0),
    ("", "", 1.0), ("0010", "10", 0.0), (10, "10", 1.0),
])
def test_exact(a, b, want) -> None:
    assert _exact_scorer(a, b) == want


@pytest.mark.parametrize("a,b", [("Johannesburg", "Johannesburg"), ("", "")])
def test_fuzzy_identical_is_one(a, b) -> None:
    assert _fuzzy_scorer(a, b) == 1.0


def test_fuzzy_ordering_and_bounds() -> None:
    near, far = _fuzzy_scorer("Johannesburg", "Johanesburg"), _fuzzy_scorer("Johannesburg", "Durban")
    assert 0.9 < near < 1.0 and 0.0 <= far < 0.5
    assert _fuzzy_scorer("abc", "") == 0.0
    assert _fuzzy_scorer("abc", "xyz") == 0.0
    assert _fuzzy_scorer("Smith", "Smyth") == _fuzzy_scorer("Smyth", "Smith")  # symmetric


def test_phonetic_full_half_none() -> None:
    assert _phonetic_scorer("Smith", "Smyth") == 1.0
    assert _phonetic_scorer("Robert", "Rupert") in (0.5, 1.0)  # soundex agrees, metaphone may not
    assert _phonetic_scorer("Smith", "Jones") == 0.0


def test_phonetic_blank_and_unmatchable_input() -> None:
    assert _phonetic_scorer("", "Smith") == 0.0
    assert _phonetic_scorer("   ", "   ") == 0.0
    assert _phonetic_scorer("1234", "1234") in (0.0, 0.5, 1.0)  # no letters: never raises


@pytest.mark.parametrize("a,b,want", [
    ("100", "100", 1.0), ("100", "90", 0.9), ("0", "0", 1.0), ("5", "-5", 0.0),
    ("0.5", "0.25", 0.75), ("abc", "1", 0.0), (None, "1", 0.0), ("", "", 0.0),
])
def test_numeric_range(a, b, want) -> None:
    assert _numeric_range_scorer(a, b) == pytest.approx(want)


def test_numeric_range_stays_in_unit_interval() -> None:
    for a, b in [("1e12", "-1e12"), ("-3", "7"), ("inf", "1")]:
        assert 0.0 <= _numeric_range_scorer(a, b) <= 1.0
