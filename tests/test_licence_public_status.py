"""GET /api/v1/licence/status is public and carries only the status fields; GET /api/v1/licence needs a session."""
from api.middleware import local_auth
from api.routes import licence as routes


def test_status_is_public_and_minimal(monkeypatch):
    manifest = {"valid": True, "status": "active", "expiry_date": "2027-06-30", "days_remaining": 180,
                "tenant_id": "t-1", "offline_grace": None, "enabled_modules": ["*"], "features": {"x": True},
                "llm_config": {"api_key": "secret"}, "rules": ["R1"], "field_mappings": [{"a": 1}], "seats": 20}
    monkeypatch.setattr(routes, "get_cached_manifest", lambda: manifest)
    import asyncio
    out = asyncio.run(routes.get_licence_status())
    assert set(out) == {"valid", "status", "expiry_date", "days_remaining", "tenant_id", "offline_grace"}
    assert out["valid"] is True and out["tenant_id"] == "t-1"
    assert local_auth.is_public_path("/api/v1/licence/status")
    assert not local_auth.is_public_path("/api/v1/licence")
