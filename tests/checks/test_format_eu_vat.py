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
    ("ESB64717838", "ESB64717839"),                                       # CIF
    ("ES54362315K", "ES54362315Z"), ("ESX5253868R", "ESX2482300A"),       # DNI, NIE
    ("ESM1234567L", "ESM1234567K"), ("ESJ99216582", "ESJ99216583"),       # K/L/M, CIF
    ("IE6433435F", "IE6433435E"), ("IE6433435OA", "IE6433435OB"),        # pre-2013, 2013 format
    ("IE8D79739I", "IE8D79739J"),                                         # old style
    ("CZ25123891", "CZ25123890"), ("CZ640903926", "CZ640903927"),         # legal entity, special
    ("CZ7103192745", "CZ7103192746"),                                     # birth number
    ("SK2022749619", "SK2022749618"),
    ("HU12892312", "HU12892313"),
    ("LT119511515", "LT119511516"), ("LT100001919017", "LT100001919018"),
    ("LT100004801610", "LT100004801611"),                                 # second weighting pass
    ("LV40003521600", "LV40003521601"), ("LV32867300679", "LV32867300677"),
    ("EE100594102", "EE100594103"),
    ("CY10259033P", "CY10259033Z"),
    ("MT11679112", "MT11679113"),
    ("RO18547290", "RO18547291"), ("RO1630615123457", "RO1630615123458"),  # CIF, CNP
    ("BG175074752", "BG175074751"),
])
def test_eu_vat(good, bad):
    assert v(good), good
    assert not v(bad), bad


def test_fr_siren_must_pass_luhn():
    assert not v("FR40303265046")          # SIREN fails Luhn even before the key


def test_all_member_states_checksummed():
    assert len(EU_VAT_CHECKSUM_COUNTRIES) == 27


def test_unlisted_prefix_is_shape_only():
    assert "XI" not in EU_VAT_CHECKSUM_COUNTRIES
    assert v("XI123456789") and not v("XI") and not v("XI#123")
    assert not v("1234567890")             # no country prefix


def test_format_check_rule_counts_bad_vat_only():
    df = pd.DataFrame({"KNA1.STCEG": ["ATU13585627", None, "ATU13585628", "FR40303265045"]})
    res = FormatCheck({"id": "VAT", "field": "KNA1.STCEG", "format": "eu_vat"}).run(df)
    assert res.affected_count == 1 and res.total_count == 3
