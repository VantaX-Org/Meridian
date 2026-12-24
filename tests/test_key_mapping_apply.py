"""The agreed key mapping applied in comparison and migration (docs/phase2/W6-closeout-spec.md section 4), no Postgres.

The mapping file is a real Parquet file on a local filesystem (MERIDIAN_SNAPSHOT_FS); the two queries that find the agreed
forecast and its run are answered by a fake session."""
from __future__ import annotations

import datetime
import uuid
from types import SimpleNamespace

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from api.config import settings
from api.services import key_forecast as kf
from api.services.migration.engine import follow_map
from api.services.system_compare import compare_table
from sap.ddic import get_dictionary

S, T = str(uuid.UUID(int=1)), str(uuid.UUID(int=4))
PREFIX = "staging/t/_keymaps/run/"
KEY = "KNA1.KUNNR"
# (source key, target key, basis): an offset group, a kept group, an override beating the rule, an exclusion, a renumbered group
ROWS = [("0000001000", "0000011000", "rule:offset"), ("0000001001", "0000011001", "rule:offset"),
        ("0000001002", "0000001002", "rule:keep"), ("0000001003", "0000099999", "override:map_to_existing"),
        ("0000001004", None, "override:exclude"), ("0000001005", None, "rule:renumber_internal"),
        ("0000001006", "0000001006", "same_object")]


class _Res:
    def __init__(self, row):
        self.row = row

    def first(self):
        return self.row


class _Session:
    def __init__(self, agreed=True):
        self.agreed = agreed

    def execute(self, stmt, params=None):
        if "FROM key_merge_scenarios" in str(stmt):
            return _Res((str(uuid.UUID(int=9)), datetime.datetime(2026, 12, 1)) if self.agreed else None)
        return _Res((PREFIX,))


@pytest.fixture
def mapping(tmp_path, monkeypatch):
    monkeypatch.setenv("MERIDIAN_SNAPSHOT_FS", f"local:{tmp_path / 'fs'}")
    monkeypatch.setattr(settings, "minio_bucket_uploads", "uploads")
    monkeypatch.setattr(settings, "key_mapping_apply", True)
    monkeypatch.setattr(settings, "key_mapping_max_rows", 1000)
    d = tmp_path / "fs" / "uploads" / PREFIX
    d.mkdir(parents=True)
    pq.write_table(pa.table({KEY: [r[0] for r in ROWS], "source_system_id": [S] * len(ROWS),
                             "target_key": [r[1] for r in ROWS], "basis": [r[2] for r in ROWS]}),
                   d / "mapping.customer.parquet")


def test_agreed_maps_hold_only_changed_keys_and_count_renumbered(mapping):
    maps, rep = kf.agreed_key_maps(_Session(), "t", "sd_customer_master", S, T)
    assert maps == {KEY: {"0000001000": "0000011000", "0000001001": "0000011001", "0000001003": "0000099999"}}  # kept, excluded, same: untouched
    assert rep["objects"]["customer"] == {"mapped": 3, "applied": True, "reason": None, "awaiting_numbers": 1}
    assert rep["agreed_at"] == "2026-12-01T00:00:00"


def test_over_the_row_cap_nothing_is_applied(mapping, monkeypatch):
    monkeypatch.setattr(settings, "key_mapping_max_rows", 2)
    maps, rep = kf.agreed_key_maps(_Session(), "t", "sd_customer_master", S, T)
    assert maps == {} and rep["objects"]["customer"]["reason"] == "too_large" and rep["objects"]["customer"]["applied"] is False


def test_nothing_without_flag_agreement_systems_or_file(mapping, monkeypatch):
    assert kf.agreed_key_maps(_Session(agreed=False), "t", "sd_customer_master", S, T) == ({}, {})
    assert kf.agreed_key_maps(_Session(), "t", "sd_customer_master", None, T) == ({}, {})
    assert kf.agreed_key_maps(_Session(), "t", "config", S, T) == ({}, {})
    monkeypatch.setattr(settings, "key_mapping_apply", False)
    assert kf.agreed_key_maps(_Session(), "t", "sd_customer_master", S, T) == ({}, {})
    monkeypatch.setattr(settings, "key_mapping_apply", True)
    monkeypatch.setattr(kf, "_dataset", lambda key: (_ for _ in ()).throw(FileNotFoundError(key)))
    maps, rep = kf.agreed_key_maps(_Session(), "t", "sd_customer_master", S, T)
    assert maps == {} and rep["objects"]["customer"]["reason"] == "no_file"


def test_another_source_system_gets_nothing(mapping):
    maps, rep = kf.agreed_key_maps(_Session(), "t", "sd_customer_master", str(uuid.UUID(int=77)), T)
    assert maps == {} and rep["objects"]["customer"]["mapped"] == 0


def _cust(keys):
    return pd.DataFrame({"KNA1.KUNNR": keys, "KNA1.NAME1": [f"N{k}" for k in keys]})


def test_offset_keys_match_after_translation_and_not_before(mapping):
    d = get_dictionary("ecc6")
    src, tgt = _cust(["1000", "1001"]), _cust(["0000011000", "11001"])  # padded and unpadded forms meet
    before = compare_table("KNA1", src, tgt, d, d, {})
    assert before["matched"] == 0 and before["key_mapped"] == 0
    maps, _ = kf.agreed_key_maps(_Session(), "t", "sd_customer_master", S, T)
    after = compare_table("KNA1", src, tgt, d, d, maps)
    assert after["matched"] == 2 and after["key_mapped"] == 2 and after["missing_in_target"] == 0


def test_reference_fields_follow_the_key_map(mapping):
    d = get_dictionary("ecc6")
    maps = {KEY: {"0000001000": "0000011000"}}
    kf.follow_key_maps(maps, {KEY}, d, ["KNB1", "VBAK", "KNA1"])
    assert maps["KNB1.KUNNR"] == maps["VBAK.KUNNR"] == maps[KEY] and "KNA1.NAME1" not in maps


def test_follow_map_matches_padded_and_unpadded_keys():
    vm = {"0000001000": "0000011000"}
    out = follow_map(pd.Series(["1000", "0000001000", "55", None], dtype="string"), vm)
    assert out.tolist()[:3] == ["0000011000", "0000011000", "55"] and pd.isna(out.iloc[3])
