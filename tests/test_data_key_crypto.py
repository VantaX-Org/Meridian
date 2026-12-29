"""Stored secrets move from the jwt_secret-derived key to MERIDIAN_DATA_KEY without breaking (api/services/crypto.py)."""
from __future__ import annotations

import pytest

from api.services import crypto


@pytest.fixture(autouse=True)
def _no_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(crypto.DATA_KEY_ENV, raising=False)
    monkeypatch.delenv(crypto.PREVIOUS_DATA_KEY_ENV, raising=False)


def test_without_data_key_legacy_round_trip_and_warning(caplog: pytest.LogCaptureFixture) -> None:
    sealed = crypto.encrypt_api_key("sk-1", "jwt-a")
    assert crypto.decrypt_api_key(sealed, "jwt-a") == "sk-1"
    assert any(crypto.DATA_KEY_ENV in r.message for r in caplog.records)
    assert crypto.reseal(sealed, "jwt-a") is None  # nothing to move to


def test_legacy_value_still_opens_once_the_data_key_is_set(monkeypatch: pytest.MonkeyPatch) -> None:
    legacy = crypto.encrypt_api_key("sk-1", "jwt-a")
    monkeypatch.setenv(crypto.DATA_KEY_ENV, "data-key-one")
    assert crypto.decrypt_api_key(legacy, "jwt-a") == "sk-1"


def test_after_reseal_rotating_jwt_secret_keeps_the_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    legacy = crypto.encrypt_api_key("sk-1", "jwt-a")
    monkeypatch.setenv(crypto.DATA_KEY_ENV, "data-key-one")
    resealed = crypto.reseal(legacy, "jwt-a")
    assert resealed and resealed != legacy
    assert crypto.reseal(resealed, "jwt-a") is None  # already current
    assert crypto.decrypt_api_key(resealed, "jwt-rotated") == "sk-1"
    assert crypto.decrypt_api_key(legacy, "jwt-rotated") == ""  # the legacy copy is what rotation used to break


def test_new_writes_use_the_data_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(crypto.DATA_KEY_ENV, "data-key-one")
    sealed = crypto.encrypt_api_key("sk-2", "jwt-a")
    assert crypto.decrypt_api_key(sealed, "") == "sk-2"  # no jwt_secret needed


def test_rotating_the_data_key_with_previous(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(crypto.DATA_KEY_ENV, "data-key-one")
    old = crypto.encrypt_api_key("sk-3", "jwt-a")
    monkeypatch.setenv(crypto.DATA_KEY_ENV, "data-key-two")
    assert crypto.decrypt_api_key(old, "") == ""
    monkeypatch.setenv(crypto.PREVIOUS_DATA_KEY_ENV, "data-key-one")
    assert crypto.decrypt_api_key(old, "") == "sk-3"
    new = crypto.reseal(old, "")
    monkeypatch.delenv(crypto.PREVIOUS_DATA_KEY_ENV)
    assert new and crypto.decrypt_api_key(new, "") == "sk-3"
