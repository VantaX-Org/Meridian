"""The interface never shows the seeded "Dev Tenant" label outside development (api.deps.display_tenant_name)."""
import pytest

from api import deps
from api.middleware import licence


@pytest.fixture
def manifest(monkeypatch):
    cache: dict = {}
    monkeypatch.setattr(licence, "get_cached_manifest", lambda: cache)
    return cache


def test_production_placeholder_uses_licence_company(monkeypatch, manifest):
    monkeypatch.setattr("api.config.settings.env", "production")
    manifest["company_name"] = "Komatsu Africa"
    assert deps.display_tenant_name("Dev Tenant") == "Komatsu Africa"
    assert deps.display_tenant_name("Tenant") == "Komatsu Africa"
    assert deps.display_tenant_name(None) == "Komatsu Africa"


def test_production_placeholder_without_licence_is_empty(monkeypatch, manifest):
    monkeypatch.setattr("api.config.settings.env", "production")
    assert deps.display_tenant_name("Dev Tenant") == ""


def test_real_name_kept_everywhere(monkeypatch, manifest):
    manifest["company_name"] = "Other"
    for env in ("production", "development"):
        monkeypatch.setattr("api.config.settings.env", env)
        assert deps.display_tenant_name("Komatsu Mining") == "Komatsu Mining"


def test_development_keeps_dev_label(monkeypatch, manifest):
    monkeypatch.setattr("api.config.settings.env", "development")
    manifest["company_name"] = "Komatsu Africa"
    assert deps.display_tenant_name("Dev Tenant") == "Dev Tenant"
