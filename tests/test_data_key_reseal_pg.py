"""reseal_all moves tenants' stored LLM key and SSO client secret onto MERIDIAN_DATA_KEY (api/services/crypto.py).

Runs with MERIDIAN_TEST_DB_URL (see tests/test_rls_integration.py); skipped otherwise."""
from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import Engine, text

from api.services import crypto
from tests.test_rbac_escalation_pg import owner, pytestmark  # noqa: F401  (owner is a module-scoped fixture)


def test_reseal_all_moves_legacy_values_and_survives_jwt_rotation(owner: Engine, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.delenv(crypto.DATA_KEY_ENV, raising=False)
    monkeypatch.delenv(crypto.PREVIOUS_DATA_KEY_ENV, raising=False)
    tid = str(uuid.uuid4())
    llm = {"provider": "anthropic", "api_key_encrypted": crypto.encrypt_api_key("sk-llm", "jwt-a")}
    sso = {"issuer": "https://idp.example.com", "client_secret_encrypted": crypto.encrypt_api_key("cs-1", "jwt-a")}
    with owner.begin() as c:
        c.execute(text("INSERT INTO tenants (id, name, jwt_secret, llm_config, sso_config) "
                       "VALUES (CAST(:t AS uuid), 'Reseal', 'jwt-a', CAST(:l AS jsonb), CAST(:s AS jsonb))"),
                  {"t": tid, "l": json.dumps(llm), "s": json.dumps(sso)})
    try:
        assert crypto.reseal_all(owner) == 0  # no data key: nothing moves
        monkeypatch.setenv(crypto.DATA_KEY_ENV, "data-key-one")
        assert crypto.reseal_all(owner) >= 2
        assert crypto.reseal_all(owner) == 0  # idempotent
        with owner.begin() as c:
            c.execute(text("UPDATE tenants SET jwt_secret = 'jwt-rotated' WHERE id = CAST(:t AS uuid)"), {"t": tid})
            row = c.execute(text("SELECT llm_config, sso_config FROM tenants WHERE id = CAST(:t AS uuid)"),
                            {"t": tid}).one()
        assert row[0]["provider"] == "anthropic"
        assert crypto.decrypt_api_key(row[0]["api_key_encrypted"], "jwt-rotated") == "sk-llm"
        assert crypto.decrypt_api_key(row[1]["client_secret_encrypted"], "jwt-rotated") == "cs-1"
    finally:
        with owner.begin() as c:
            c.execute(text("DELETE FROM tenants WHERE id = CAST(:t AS uuid)"), {"t": tid})
