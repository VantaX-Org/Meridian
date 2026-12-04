"""Validator coverage is crossed with the countries in the data, so a country without a check-digit validator is
listed as uncovered instead of silently passing."""
from checks.types.format_check import ID_TYPES, VALIDATORS, validator_coverage


def test_komatsu_countries_each_appear_covered_or_listed():
    rows = validator_coverage(["ZAF", "BWA", "NAM", "MOZ", "", None])
    for iso2 in ("ZA", "BW", "NA", "MZ"):
        mine = [r for r in rows if r["iso2"] == iso2]
        assert {r["id_type"] for r in mine} == set(ID_TYPES)
        for r in mine:
            assert r["covered"] or r["reason"], r


def test_covered_rows_name_real_validators_and_codes_dedupe():
    rows = validator_coverage(["DEU", "DE", "fr"])
    assert len(rows) == 2 * len(ID_TYPES)
    de = {r["id_type"]: r for r in rows if r["iso2"] == "DE"}
    assert de["bank"]["validators"] == ["iban"] and de["tax_id"]["validators"] == ["de_ustid"]
    assert not de["national_id"]["covered"] and de["national_id"]["reason"]
    assert all(v in VALIDATORS for r in rows for v in r["validators"])
