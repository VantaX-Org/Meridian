"""NAME_FILE secrets (api/secret_files.py): Docker and Kubernetes secret files feed the same variables as the plain
environment, fail closed on a bad file, and never log a value."""
from __future__ import annotations

import logging

import pytest

from api.secret_files import SECRET_ENV_NAMES, load_secret_files


def _file(tmp_path, content: str):
    p = tmp_path / "secret"
    p.write_text(content)
    return str(p)


def test_loads_and_strips_trailing_newline(tmp_path):
    env = {"MERIDIAN_DATA_KEY_FILE": _file(tmp_path, "abc123\n")}
    assert load_secret_files(env) == ["MERIDIAN_DATA_KEY"]
    assert env["MERIDIAN_DATA_KEY"] == "abc123"
    assert load_secret_files(env) == ["MERIDIAN_DATA_KEY"] and env["MERIDIAN_DATA_KEY"] == "abc123"  # idempotent


def test_file_wins_over_env_and_the_warning_carries_no_value(tmp_path, caplog):
    env = {"CREDENTIAL_MASTER_KEY": "from-env-value", "CREDENTIAL_MASTER_KEY_FILE": _file(tmp_path, "from-file-value")}
    with caplog.at_level(logging.WARNING, logger="meridian.secret_files"):
        load_secret_files(env)
    assert env["CREDENTIAL_MASTER_KEY"] == "from-file-value"
    assert "CREDENTIAL_MASTER_KEY" in caplog.text
    assert "from-env-value" not in caplog.text and "from-file-value" not in caplog.text


def test_same_value_in_both_is_quiet(tmp_path, caplog):
    env = {"REDIS_URL": "redis://:p@redis:6379/0", "REDIS_URL_FILE": _file(tmp_path, "redis://:p@redis:6379/0")}
    with caplog.at_level(logging.WARNING, logger="meridian.secret_files"):
        load_secret_files(env)
    assert caplog.text == ""


def test_missing_file_fails_closed(tmp_path):
    env = {"DATABASE_URL_FILE": str(tmp_path / "nope"), "DATABASE_URL": "postgresql://fallback"}
    with pytest.raises(RuntimeError, match="DATABASE_URL_FILE"):
        load_secret_files(env)
    assert env["DATABASE_URL"] == "postgresql://fallback"


def test_empty_file_fails_closed(tmp_path):
    with pytest.raises(RuntimeError, match="empty"):
        load_secret_files({"MERIDIAN_DATA_KEY_FILE": _file(tmp_path, " \n")})


def test_names_outside_the_allowlist_are_ignored(tmp_path):
    env = {"LICENCE_FILE": _file(tmp_path, "licence json"), "EWM_FLASH_PROFILE_FILE": "/nowhere"}
    assert load_secret_files(env) == []
    assert "LICENCE" not in env and "EWM_FLASH_PROFILE" not in env
    assert "LICENCE" not in SECRET_ENV_NAMES


def test_settings_sees_a_value_given_only_as_a_file(tmp_path, monkeypatch):
    from api.config import Settings

    monkeypatch.setenv("CREDENTIAL_MASTER_KEY", "")  # restored after the test; the loader overwrites it
    monkeypatch.setenv("CREDENTIAL_MASTER_KEY_FILE", _file(tmp_path, "k" * 64 + "\n"))
    load_secret_files()
    assert Settings().credential_master_key == "k" * 64
