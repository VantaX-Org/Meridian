"""Auto-fix end to end on the licensed objects, with the shipped rules: the rule fails, the high-confidence fix is
applied, the re-check passes for the fixed record, the record no rule can fix is listed, and the S/4 load file holds
the cleaned value. The /export load files also carry approved remediation values (they carried the raw source
value before)."""

from types import SimpleNamespace

import pandas as pd
import pytest

from api.services.migration import export
from api.services.migration import instance_move as im
from api.services.migration.engine import seed_mappings
from checks.frames import TableFrames
from checks.runner import module_rules, run_rule
from sap.ddic import get_dictionary

SRC, TGT = get_dictionary("ecc6"), get_dictionary("s4hana")


def _rule(module: str, rule_id: str) -> dict:
    return {r["id"]: r for r in module_rules(module)}[rule_id]


def _check(rule):
    return lambda frames: [run_rule(rule, frames)[1]]


def _load_file(frames: TableFrames, module: str, table: str) -> pd.DataFrame:
    cols = {table: list(frames.frames[table].columns)}
    tables = export.build_load_tables(frames, {module: [table]}, {module: seed_mappings(cols, SRC, TGT)}, {}, {},
                                      target_dict=TGT)
    return tables[table].set_index("SOURCE_RECORD")


CASES = [
    # MM016: weight unit KGM maps to KG; QQ has no mapping and stays as it is.
    ("material_master", "MM016", "MARA",
     {"MARA.MATNR": ["M1", "M2", "M3"], "MARA.GEWEI": ["KG", "KGM", "QQ"]},
     "MARA.GEWEI", "MATNR=M2", "KG", "MATNR=M3"),
    # SDCM015: incoterm 'fob ' strips and upper-cases to FOB; ZZZ is no Incoterm and stays.
    ("sd_customer_master", "SDCM015", "KNVV",
     {"KNVV.KUNNR": ["C1", "C2", "C3"], "KNVV.VKORG": ["1000"] * 3, "KNVV.VTWEG": ["10"] * 3,
      "KNVV.SPART": ["00"] * 3, "KNVV.INCO1": ["FOB", "fob ", "ZZZ"]},
     "KNVV.INCO1", "KUNNR=C2|VKORG=1000|VTWEG=10|SPART=00", "FOB", "KUNNR=C3|VKORG=1000|VTWEG=10|SPART=00"),
]


@pytest.mark.parametrize("module,rule_id,table,data,field,fixed_key,clean,unfixable_key", CASES)
def test_rule_fails_fix_applies_recheck_passes_and_load_file_is_clean(module, rule_id, table, data, field,
                                                                      fixed_key, clean, unfixable_key):
    rule = _rule(module, rule_id)
    frames = TableFrames({table: pd.DataFrame(data)})
    before = run_rule(rule, frames)[1]
    assert not before.passed and set(before.failing_record_keys) == {fixed_key, unfixable_key}

    out = im.cleanse(frames, {rule_id: rule}, _check(rule))
    assert [(c["record_key"], c["new"], c["source"]) for c in out["log"]] == [(fixed_key, clean, "rule")]
    assert out["after_results"][0].failing_record_keys == [unfixable_key]  # re-check: the fixed record passes
    assert [u["record_key"] for u in out["unfixable"]] == [unfixable_key]
    assert len(out["frames"].frames[table]) == len(data[field])  # no record dropped

    load = _load_file(out["frames"], module, table)
    target_field = field.split(".", 1)[1]
    assert load.loc[fixed_key, target_field] == clean
    assert load.loc[unfixable_key, target_field] == data[field][-1]  # loaded as it is, and listed above
    # the raw extract still holds the dirty value: the cleaned value came from the fix, not from the load builder
    assert _load_file(frames, module, table).loc[fixed_key, target_field] != clean


class _Rows:
    def __init__(self, rows=(), scalar=None):
        self.rows, self.value = list(rows), scalar

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def scalar(self):
        return self.value


class _Session:
    def execute(self, stmt, params=None):
        sql = str(stmt)
        if "FROM analysis_versions" in sql:
            return _Rows([({"dataset_path": "unused"},)])
        return _Rows()  # no blocking gap findings


def test_export_load_files_carry_approved_remediation_values(monkeypatch):
    import api.services.source_design as sd
    import checks.field_status_rules as fsr
    import workers.dataset as ds
    import workers.tasks.run_migration as rm

    frames = TableFrames({"KNA1": pd.DataFrame({"KNA1.KUNNR": ["C1", "C2"], "KNA1.ORT01": ["joburg", "Cape Town"]})})
    cols = {"KNA1": list(frames.frames["KNA1"].columns)}
    monkeypatch.setattr(ds, "load_dataset", lambda *a, **k: (frames, None, None, None))
    monkeypatch.setattr(sd, "dictionary_for", lambda *a, **k: SRC)
    monkeypatch.setattr(fsr, "conversions_for", lambda *a, **k: {})
    monkeypatch.setattr(rm, "module_source_tables", lambda m, f: ["KNA1"])
    monkeypatch.setattr(rm, "load_mappings", lambda *a, **k: seed_mappings(cols, SRC, TGT))
    monkeypatch.setattr(rm, "load_value_maps", lambda *a, **k: {})
    monkeypatch.setattr(export, "target_dictionary", lambda s, r: TGT)
    asked = []
    monkeypatch.setattr(export, "approved_fixes", lambda s, mods, sid: asked.append((mods, sid)) or [
        {"field": "KNA1.ORT01", "record_key": "KUNNR=C1", "new_value": "Johannesburg", "expected": "joburg"}])

    run = SimpleNamespace(id="r1", source_version_id="v1", source_system_id="sys-a", dest_system_id=None,
                          target_release="s4hana", modules=["sd_customer_master"])
    tables, _ = export.load_run_tables(_Session(), run)
    kna1 = tables["KNA1"].set_index("SOURCE_RECORD")
    assert asked == [(["sd_customer_master"], "sys-a")]
    assert kna1.loc["KUNNR=C1", "ORT01"] == "Johannesburg"
    assert kna1.loc["KUNNR=C2", "ORT01"] == "Cape Town"
