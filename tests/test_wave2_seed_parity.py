"""The seed words of migration 213 say what the built-in normalisers say today, so behaviour is unchanged on day one."""
import importlib.util
from pathlib import Path

from api.services.standardisers import material_description, sap_uom

_p = Path(__file__).resolve().parents[1] / "db/migrations/versions/213_normalisation.py"
_s = importlib.util.spec_from_file_location("m213", _p)
m213 = importlib.util.module_from_spec(_s)
_s.loader.exec_module(m213)


def test_seed_units_match_sap_uom():
    for variant, code in m213._UNITS:
        assert sap_uom(variant) == code, variant


def test_seed_abbreviations_match_material_description():
    assert len(m213._ABBREVIATIONS) == 7
    for phrase, short in m213._ABBREVIATIONS:
        assert material_description(phrase) == short, phrase
