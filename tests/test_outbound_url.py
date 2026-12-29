"""Webhook and alert URLs: https only, no internal addresses, no redirects (api/services/outbound_url.py)."""
from __future__ import annotations

from typing import Any

import pytest

from api.services import outbound_url
from api.services.outbound_url import UnsafeUrl, check


@pytest.fixture
def dns(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[str]]:
    table: dict[str, list[str]] = {"hooks.example.com": ["93.184.216.34"]}

    def resolve(host: str, port: int) -> list[str]:
        if host not in table:
            import socket
            raise socket.gaierror(host)
        return table[host]

    monkeypatch.setattr(outbound_url, "_resolve", resolve)
    monkeypatch.delenv(outbound_url.ALLOW_HTTP_ENV, raising=False)
    monkeypatch.delenv(outbound_url.ALLOWED_HOSTS_ENV, raising=False)
    return table


def test_public_https_passes(dns: dict) -> None:
    assert check(" https://hooks.example.com/x ") == "https://hooks.example.com/x"


@pytest.mark.parametrize("url", [
    "http://hooks.example.com/x", "ftp://hooks.example.com", "https://", "https://user:pw@hooks.example.com/",
    "https://127.0.0.1/", "https://10.0.0.5/", "https://192.168.1.1/", "https://172.16.0.1/",
    "https://169.254.169.254/latest/meta-data", "https://[::1]/", "https://[::ffff:10.0.0.1]/",
    "https://[fe80::1]/", "https://224.0.0.1/", "https://0.0.0.0/", "https://100.64.0.1/",
    "https://localhost/", "https://metadata.google.internal/",
])
def test_refused(dns: dict, url: str) -> None:
    with pytest.raises(UnsafeUrl):
        check(url)


def test_name_resolving_inward_is_refused(dns: dict) -> None:
    dns["evil.example.com"] = ["93.184.216.34", "10.1.2.3"]  # any internal answer refuses
    with pytest.raises(UnsafeUrl, match="private"):
        check("https://evil.example.com/hook")


def test_unresolvable_name_accepted_at_save_retryable_at_send(dns: dict) -> None:
    """No DNS answer is transient (HostNotResolved, a ConnectionError), not a blocked address (UnsafeUrl)."""
    assert check("https://later.example.com/", strict=False)
    with pytest.raises(outbound_url.HostNotResolved, match="no DNS answer") as e:
        check("https://later.example.com/")
    assert not isinstance(e.value, UnsafeUrl) and isinstance(e.value, ConnectionError)


def test_http_needs_the_setting(dns: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(outbound_url.ALLOW_HTTP_ENV, "1")
    assert check("http://hooks.example.com/x")


def test_allowlisted_internal_host(dns: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    dns["hooks.corp.lan"] = ["10.0.0.9"]
    with pytest.raises(UnsafeUrl):
        check("https://hooks.corp.lan/")
    monkeypatch.setenv(outbound_url.ALLOWED_HOSTS_ENV, "other.lan, HOOKS.corp.lan")
    assert check("https://hooks.corp.lan/")


def test_post_never_follows_redirects_and_sets_a_timeout(dns: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    import requests

    seen: dict[str, Any] = {}
    monkeypatch.setattr(requests, "post", lambda url, **kw: seen.update(url=url, **kw) or "resp")
    assert outbound_url.post("https://hooks.example.com/x", json={}, allow_redirects=True) == "resp"
    assert seen["allow_redirects"] is False and seen["timeout"] == outbound_url.TIMEOUT_SECONDS
    seen.clear()
    with pytest.raises(UnsafeUrl):
        outbound_url.post("https://169.254.169.254/")
    assert seen == {}


def test_webhook_route_refuses_an_internal_url_at_save(dns: dict) -> None:
    from pydantic import ValidationError

    from api.routes.webhooks import OpenLineageIn, WebhookCreate

    with pytest.raises(ValidationError):
        WebhookCreate(url="https://10.0.0.1/hook", events=["run.finished"])
    with pytest.raises(ValidationError):
        OpenLineageIn(url="http://hooks.example.com/api/v1/lineage")
    assert WebhookCreate(url="https://hooks.example.com/h", events=["run.finished"]).url
    assert OpenLineageIn(url="").url == ""


def test_webhook_delivery_refused_at_send_without_retry(dns: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    """A stored URL that now resolves inward fails for good, never posted (default sender)."""
    import requests

    from api.services import webhooks

    dns["flip.example.com"] = ["127.0.0.1"]
    posted: list = []
    monkeypatch.setattr(requests, "post", lambda *a, **k: posted.append(a))
    row = {"id": "d1", "event": "run.finished", "payload": {}, "attempts": 0, "url": "https://flip.example.com/h",
           "secret": "s", "active": True}
    updates: list = []

    class _S:
        def execute(self, stmt: Any, params: dict | None = None) -> Any:
            if str(stmt).lstrip().startswith("SELECT"):
                return type("R", (), {"mappings": lambda s: type("M", (), {"first": lambda s: row})()})()
            updates.append(params)

    out = webhooks.deliver_one(_S(), "t1", "d1")
    assert out is not None and out["status"] == "failed" and "internal address" in out["error"]
    assert posted == []

    # no DNS answer: retried, not failed for good
    row.update(url="https://gone.example.com/h", attempts=0)
    out = webhooks.deliver_one(_S(), "t1", "d1")
    assert out is not None and out["status"] == "retrying" and "DNS" in out["error"] and out["attempts"] == 1
    assert posted == []
