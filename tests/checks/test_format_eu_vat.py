"""eu_vat: VIES prefix + national check digit. Good values are the published examples from the
python-stdnum documentation (or synthetic numbers already used in test_format_validators_r2.py);
each bad value changes the check digit."""

import pandas as pd
import pytest

from checks.types.format_check import EU_VAT_CHECKSUM_COUNTRIES, VALIDATORS, FormatCheck

v = VALIDATORS["eu_vat"]


@pytest.mark.parametrize("good, bad", [
    ("ATU13585627", "ATU13585628"),
    ("BE0403019261", "BE0403019262"), ("BE403019261", "BE403019262"),   # old 9-digit form
    ("DK13585628", "DK13585629"),
    ("FI20774740", "FI20774741"),
    ("EL094259216", "EL094259217"), ("GR094259216", "GR094259217"),     # GR accepted for EL
    ("FR40303265045", "FR41303265045"),                                   # key wrong
    ("IT00743110157", "IT00743110158"),
    ("LU15027442", "LU15027443"),
    ("NL004495445B01", "NL004495446B01"),
    ("PT501964843", "PT501964844"),
    ("SE123456789701", "SE123456789801"),
    ("SI50223054", "SI50223055"),
    ("DE123456788", "DE123456789"),
    ("PL1234563218", "PL1234563217"),
    ("HR69435151530", "HR69435151531"),
    ("at u 135 856 27", "U13585627"),                                     # separators ok; prefix required
])
def test_eu_vat(good, bad):
    assert v(good), good
    assert not v(bad), bad


def test_fr_siren_must_pass_luhn():
    assert not v("FR40303265046")          # SIREN fails Luhn even before the key


def test_unlisted_prefix_is_shape_only():
    assert "ES" not in EU_VAT_CHECKSUM_COUNTRIES
    assert v("ESX1234567X") and not v("ES") and not v("ES#123")
    assert not v("1234567890")             # no country prefix


def test_format_check_rule_counts_bad_vat_only():
    df = pd.DataFrame({"KNA1.STCEG": ["ATU13585627", None, "ATU13585628", "FR40303265045"]})
    res = FormatCheck({"id": "VAT", "field": "KNA1.STCEG", "format": "eu_vat"}).run(df)
    assert res.affected_count == 1 and res.total_count == 3
