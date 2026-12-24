"""GET and PUT /api/v1/attributes/extract-settings (W6 spec 7.3). Needs MERIDIAN_TEST_DB_URL."""
import pytest
from sqlalchemy import text

from api.config import settings
from tests import workflow_seed as seed
from tests.cutover_pg_support import PG
from tests.m2_client import make_client

pytestmark = PG
URL = "/api/v1/attributes/extract-settings"
H = {"X-User-Role": "admin", "Authorization": "Bearer test-token"}
V = {"X-User-Role": "viewer", "Authorization": "Bearer test-token"}


@pytest.mark.anyio
async def test_routes_permissions_audit_and_isolation(monkeypatch):
    eng = seed.engine()
    w, other = seed.seed_tenant(eng), seed.seed_tenant(eng)
    monkeypatch.setattr(settings, "attr_extract", False)  # reachable with attribute extraction off
    deps, client = make_client(monkeypatch, w["tid"], w["admin"])
    await deps.engine.dispose()
    async with client:
        got = (await client.get(URL, headers=V)).json()
        assert got == {"text_languages": ["EN"], "class_types": ["001"],
                       "defaults": {"text_languages": ["EN"], "class_types": ["001"]}}
        assert (await client.put(URL, headers=V, json={"class_types": ["023"]})).status_code == 403
        assert (await client.put(URL, headers=H, json={"text_languages": ["ENG"]})).status_code == 422
        assert (await client.put(URL, headers=H, json={"class_types": ["0'1"]})).status_code == 422
        ok = await client.put(URL, headers=H, json={"text_languages": ["e", "d"], "class_types": ["001", "023"]})
        assert ok.status_code == 200 and ok.json()["text_languages"] == ["E", "D"] and ok.json()["class_types"] == ["001", "023"]
        assert (await client.get(URL, headers=V)).json()["class_types"] == ["001", "023"]
        keep = await client.put(URL, headers=H, json={"text_languages": ["E", "D"]})  # a PUT sets both: None is the default
        assert keep.json()["class_types"] == ["001"] and keep.json()["text_languages"] == ["E", "D"]
    with seed.tenant_conn(eng, w["tid"]) as c:
        assert c.execute(text("SELECT count(*) FROM audit_log WHERE tenant_id = :t AND action = 'attributes.extract_settings'"),
                         {"t": w["tid"]}).scalar() == 2
    with seed.tenant_conn(eng, other["tid"]) as c:
        assert c.execute(text("SELECT count(*) FROM tenant_settings WHERE tenant_id = :t AND key LIKE 'extract.%'"),
                         {"t": other["tid"]}).scalar() == 0
