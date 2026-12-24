"""Language and class type filters of the text extract (W6 spec 7.3): defaults are today's WHERE text, settings are checked."""
import pytest

from sap import extraction_registry as reg


def _filters(module: str = "material_master") -> dict[str, str]:
    return {t.source: t.filter for t in reg.get_extraction_targets("ecc", module) if t.filter}


def test_defaults_give_the_filters_of_today_character_for_character():
    f = reg.text_filters()
    assert f == {"MAKT": "SPRAS = 'EN'", "AUSP": "KLART = '001'", "KSSK": "KLART = '001'", "KLAH": "KLART = '001'",
                 "INOB": "KLART = '001' AND OBTAB = 'MARA'"}
    assert reg.text_filters({"text_languages": None, "class_types": None}) == f
    live = _filters()
    assert all(live[k] == v for k, v in f.items())  # the registry's own targets carry them


def test_several_values_give_in_lists():
    f = reg.text_filters({"text_languages": ["e", "D"], "class_types": ["001", "023"]})
    assert f["MAKT"] == "SPRAS IN ('E', 'D')" and f["AUSP"] == "KLART IN ('001', '023')"
    assert f["INOB"] == "KLART IN ('001', '023') AND OBTAB = 'MARA'"
    assert reg.text_filters({"text_languages": ["E", "e"]})["MAKT"] == "SPRAS = 'E'"


@pytest.mark.parametrize("bad", [["E'; DROP"], ["ENG"], [""], [" "], ["E-"], [1], "E", [], ["A"] * 0 + [f"{i:02d}" for i in range(11)]])
def test_a_bad_language_is_refused(bad):
    with pytest.raises(ValueError):
        reg.text_filters({"text_languages": bad})


@pytest.mark.parametrize("bad", [["01"], ["0011"], ["00'"], ["0 1"], [], [f"{i:03d}" for i in range(11)]])
def test_a_bad_class_type_is_refused(bad):
    with pytest.raises(ValueError):
        reg.text_filters({"class_types": bad})


class _Conn:
    def __init__(self):
        self.where = None

    def read_table(self, table, fields, where=None, max_rows=0):
        self.where = where
        return None


class _Sess:
    def __init__(self, rows):
        self.rows, self.key = rows, None

    def execute(self, _stmt, params=None):
        self.key = params["k"]
        return self

    def fetchone(self):
        v = self.rows.get(self.key)
        return None if v is None else (v,)


def _where(rows: dict, source: str) -> str:
    from api.services.connectivity_manager import ConnectivityManager

    m = object.__new__(ConnectivityManager)
    m.session, m.tenant_id = _Sess(rows), "t"
    target = next(t for t in reg.get_extraction_targets("ecc", "material_master") if t.source == source)
    c = _Conn()
    m._extract_target(c, "ecc", target, 0)
    return c.where


def test_the_extract_reads_the_tenants_values_and_an_untouched_tenant_reads_today_s():
    assert _where({}, "MAKT") == "SPRAS = 'EN'" and _where({}, "INOB") == "KLART = '001' AND OBTAB = 'MARA'"
    mine = {"extract.text_languages": ["E", "D"], "extract.class_types": ["023"]}
    assert _where(mine, "MAKT") == "SPRAS IN ('E', 'D')" and _where(mine, "KSSK") == "KLART = '023'"
    assert _where({"extract.text_languages": ["E'x"]}, "MAKT") == "SPRAS = 'EN'"  # a stored bad value is ignored
