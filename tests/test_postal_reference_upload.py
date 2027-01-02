"""The postal code reference upload (api/routes/system_objects.py): permission, header, size and per-country replace.

No database: the store is replaced by a recorder. The stored rows, the merge and the audit row are proven against
Postgres in tests/test_postal_reference_pg.py."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.deps import Tenant, get_db, get_tenant


@pytest.fixture
def client(monkeypatch):
    from api.routes import system_objects

    calls: list[dict[str, Any]] = []

    async def _store(_db: Any, _tenant: Any, _sid: Any, table: str, records: list[dict], **kw: Any) -> Any:
        calls.append({"table": table, "records": records, **kw})
        return {"kind": "postal-codes", "records": len(records), "countries": sorted({r["COUNTRY"] for r in records})}

    monkeypatch.setattr(system_objects, "_store_reference", _store)
    monkeypatch.setenv("MERIDIAN_DEV_ROLE_HEADER", "1")
    app = FastAPI()
    app.include_router(system_objects.router)
    app.dependency_overrides[get_db] = lambda: object()
    app.dependency_overrides[get_tenant] = lambda: Tenant(uuid.uuid4(), "T", [])
    c = TestClient(app)

    def post(body: str, role: str = "admin"):
        return c.post(f"/api/v1/systems/{uuid.uuid4()}/reference/postal-codes", content=body.encode(),
                      headers={"X-User-Role": role})
    post.calls = calls  # type: ignore[attr-defined]
    return post


def test_only_a_system_manager_may_upload(client):
    assert client("ZA,2196\n", role="viewer").status_code == 403
    assert client("ZA,2196\n", role="analyst").status_code == 403
    assert client("ZA,2196\n").status_code == 200


@pytest.mark.parametrize("header", ["country,postcode", "Country,Postcode,City,Region", "LAND1,PSTLZ,ORT01,REGIO",
                                    "country,post_code1,locality", "country,postcode,city,state"])
def test_a_header_naming_the_columns_in_order_is_read_and_skipped(client, header):
    r = client(f"{header}\nZA,2196,Sandton,GP\n")
    assert r.status_code == 200, r.text
    assert [x["POSTCODE"] for x in client.calls[-1]["records"]] == ["2196"]


@pytest.mark.parametrize("header", ["postcode,country", "country,postcode,region,city", "country,zip",
                                    "country,postcode,city,region,street"])
def test_a_header_in_another_layout_is_refused_before_anything_is_stored(client, header):
    r = client(f"{header}\n2196,ZA\n")
    assert r.status_code == 400 and "country,postcode[,city[,region]]" in r.json()["detail"]
    assert client.calls == []


def test_no_header_is_still_accepted(client):
    assert client("ZA,2196,Sandton,GP\nGB,SW1A 1AA,London,\n").status_code == 200
    assert client.calls[-1]["replace_countries"] == ["GB", "ZA"]


def test_an_upload_replaces_only_the_countries_it_contains(client):
    client("country,postcode\nDE,10115\nde,10117\n")
    call = client.calls[-1]
    assert call["table"] == "REF_POSTAL" and call["replace_countries"] == ["DE"]
    assert call["records"] == [{"COUNTRY": "DE", "POSTCODE": "10115", "CITY": "", "REGION": ""},
                               {"COUNTRY": "DE", "POSTCODE": "10117", "CITY": "", "REGION": ""}]


def test_a_file_over_the_limit_is_refused_whole_not_cut(client, monkeypatch):
    from api.routes import system_objects

    monkeypatch.setattr(system_objects, "_REF_MAX_BYTES", 32)
    r = client("country,postcode\n" + "ZA,2196\n" * 10)
    assert r.status_code == 413 and client.calls == []


def test_mostly_bad_rows_are_refused(client):
    r = client("ZA,2196\nnot a country,x\nalso bad,y\n")
    assert r.status_code == 400 and client.calls == []
