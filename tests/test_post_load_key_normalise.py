"""post_load.normalise_key: reconciliation keys compared after ALPHA, case and number format are removed."""
from api.services.migration.post_load import normalise_key
from sap.ddic import Field


def _f(type_: str, conv: str | None = None, lowercase: bool = False, decimals: int = 0) -> Field:
    return Field(table="T", name="F", key=True, type=type_, length=18, decimals=decimals,
                 conversion_exit=conv, lowercase=lowercase)


def test_alpha_leading_zeros_removed():
    f = _f("CHAR", "ALPHA")
    assert normalise_key("0000012345", f) == normalise_key("12345", f) == "12345"
    assert normalise_key("0000", f) == "0"


def test_matn1_and_numc_strip_zeros():
    assert normalise_key("000000000000000042", _f("CHAR", "MATN1")) == "42"
    assert normalise_key("0042", _f("NUMC")) == "42"


def test_alphanumeric_alpha_value_kept():
    assert normalise_key(" ab-01 ", _f("CHAR", "ALPHA")) == "AB-01"


def test_case_folded_unless_lowercase_field():
    assert normalise_key("abc", _f("CHAR")) == "ABC"
    assert normalise_key("abc", _f("CHAR", lowercase=True)) == "abc"


def test_plain_char_keeps_zeros():
    assert normalise_key("007", _f("CHAR")) == "007"


def test_number_format():
    f = _f("DEC", decimals=2)
    assert normalise_key("1.5", f) == normalise_key("1.50", f) == "1.50"


def test_unknown_field_treated_as_alpha():
    assert normalise_key("00100", None) == "100"
    assert normalise_key("x1", None) == "X1"
