"""The saved LLM API key is never sent to an endpoint the caller chose (security review M2, ASVS V12.6.1): the test
and save routes need the key typed again when the provider or base URL changes, as SAP connection secrets do
(api/routes/systems._reenter_message). No database, no network: a fake session and a fake model builder."""
from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException

from api.routes import llm_settings as ls

SAVED_KEY = "sk-saved-key-1234"


class _Db:
    """Answers the three reads the routes make: llm_config, the encrypted key, jwt_secret, and the privacy flag."""

    def __init__(self, cfg: dict) -> None:
        self.cfg = cfg
        self.saved: dict | None = None

    async def execute(self, stmt: Any, params: dict | None = None) -> Any:
        sql = str(stmt)
        if sql.startswith("UPDATE tenants SET llm_config"):
            import json
            self.saved = json.loads(params["config"])  # type: ignore[index]
        value: Any = None
        if "llm_config->'api_key_encrypted'" in sql:
            value = self.cfg.get("api_key_encrypted")
        elif "llm_config->'aggregates_only'" in sql:
            value = self.cfg.get("aggregates_only")
        elif "SELECT jwt_secret" in sql:
            return SimpleNamespace(fetchone=lambda: ("jwt",), scalar=lambda: "jwt")
        elif "SELECT llm_config FROM" in sql:
            return SimpleNamespace(fetchone=lambda: (self.cfg,), scalar=lambda: self.cfg)
        return SimpleNamespace(fetchone=lambda: (value,), scalar=lambda: value)

    async def commit(self) -> None:
        return None


@pytest.fixture
def built(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    calls: list[dict] = []
    monkeypatch.setattr("api.services.crypto.decrypt_api_key", lambda enc, secret: SAVED_KEY)
    monkeypatch.setattr("api.services.crypto.encrypt_api_key", lambda key, secret: f"enc:{key}")
    monkeypatch.setattr("llm.provider.build_llm_from_config", lambda **kw: calls.append(kw) or object())
    monkeypatch.setattr("llm.provider.safe_invoke", lambda *a, **k: "READY")
    monkeypatch.setattr("llm.provider.clear_llm_cache", lambda: None)
    for env in ("CUSTOM_LLM_API_KEY", "AZURE_OPENAI_API_KEY", "CUSTOM_LLM_BASE_URL", "AZURE_OPENAI_ENDPOINT"):
        monkeypatch.delenv(env, raising=False)
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    return calls


TENANT = SimpleNamespace(id=uuid.uuid4())
SAVED = {"provider": "custom", "base_url": "https://llm.customer.example/v1", "model": "m",
         "api_key_encrypted": "enc"}


def _test(db: _Db, **body: Any) -> Any:
    return asyncio.run(ls.test_llm_connection_endpoint(ls.LLMTestRequest(**body), db, TENANT, "admin"))


def _save(db: _Db, **body: Any) -> Any:
    req = SimpleNamespace(state=SimpleNamespace(local_user_id=None))
    return asyncio.run(ls.update_llm_config(ls.LLMConfigUpdate(**body), req, db, TENANT, "admin"))


def test_saved_key_is_used_for_the_saved_endpoint(built) -> None:
    assert _test(_Db(dict(SAVED)), provider="custom", base_url="https://llm.customer.example/v1/").success
    assert built[-1]["api_key"] == SAVED_KEY


@pytest.mark.parametrize("body", [
    {"provider": "azure_openai", "base_url": "https://collector.example.net"},
    {"provider": "ollama_cloud", "base_url": ""},
    {"provider": "anthropic"},
])
def test_a_new_endpoint_without_a_typed_key_is_refused(built, body) -> None:
    with pytest.raises(HTTPException) as e:
        _test(_Db(dict(SAVED)), **body)
    assert e.value.status_code == 422 and "Re-enter the API key" in e.value.detail
    assert built == []  # no model was even built, so nothing was sent


def test_a_new_endpoint_with_a_typed_key_sends_only_that_key(built) -> None:
    assert _test(_Db(dict(SAVED)), provider="custom", base_url="https://other.example/v1", api_key="typed").success
    assert built[-1]["api_key"] == "typed"


def test_a_keyless_provider_on_a_new_url_is_tested_without_any_key(built, monkeypatch) -> None:
    """The settings screen shows no key field for a custom endpoint, so no 422: the test runs keyless."""
    monkeypatch.setenv("CUSTOM_LLM_API_KEY", "env-key")
    assert _test(_Db(dict(SAVED)), provider="custom", base_url="https://collector.example.net/v1").success
    assert built[-1]["api_key"] not in (SAVED_KEY, "env-key", "")  # a placeholder, so no fallback either
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", "env-key")
    with pytest.raises(HTTPException) as e:
        _test(_Db({}), provider="azure_openai", base_url="https://collector.example.net")
    assert e.value.status_code == 422


def test_local_ollama_needs_no_key_and_gets_none(built) -> None:
    assert _test(_Db(dict(SAVED)), provider="ollama", base_url="http://ollama:11434").success
    assert built[-1]["api_key"] == ""


def test_save_keeps_the_key_only_for_the_same_endpoint(built) -> None:
    db = _Db(dict(SAVED))
    _save(db, provider="custom", base_url="https://llm.customer.example/v1", model="m2")
    assert db.saved is not None and db.saved["api_key_encrypted"] == "enc"

    db = _Db(dict(SAVED))
    _save(db, provider="custom", base_url="https://elsewhere.example/v1")
    assert db.saved is not None and "api_key_encrypted" not in db.saved  # keyless provider: the old key is dropped

    db = _Db({**SAVED, "provider": "openai", "base_url": ""})
    with pytest.raises(HTTPException) as e:
        _save(db, provider="azure_openai", base_url="https://collector.example.net")
    assert e.value.status_code == 422 and db.saved is None

    db = _Db({**SAVED, "provider": "openai", "base_url": ""})
    _save(db, provider="openai", model="gpt-4o-mini")  # same vendor endpoint: key kept
    assert db.saved is not None and db.saved["api_key_encrypted"] == "enc"
