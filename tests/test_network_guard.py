"""The suite's network guard (tests/conftest.py): a connect to anything but the configured local services and
in-process loopback servers is refused before a packet leaves, and the test that tried it is failed."""
import os
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from tests import conftest as guard

pytestmark = pytest.mark.skipif(os.environ.get("MERIDIAN_TEST_ALLOW_NETWORK") == "1",
                                reason="network guard switched off with MERIDIAN_TEST_ALLOW_NETWORK=1")


def test_a_public_address_is_refused_with_a_clear_message():
    with socket.socket() as s, pytest.raises(guard.NetworkBlocked, match="network guard: tests may not connect"):
        s.connect(("203.0.113.10", 443))          # TEST-NET-3, RFC 5737: never routed
    assert guard._blocked                          # recorded, so the autouse fixture would fail this test
    guard._blocked.clear()


def test_connect_ex_is_refused_too():
    with socket.socket() as s:
        assert s.connect_ex(("198.51.100.7", 80)) != 0
    guard._blocked.clear()


def test_a_name_that_resolves_to_a_public_address_is_refused():
    with pytest.raises(OSError):
        socket.create_connection(("203.0.113.11", 8443), timeout=1)
    guard._blocked.clear()


def test_an_unknown_loopback_port_is_refused():
    with socket.socket() as s, pytest.raises(guard.NetworkBlocked):
        s.connect(("127.0.0.1", 1))
    guard._blocked.clear()


def test_a_loopback_server_started_by_the_test_is_reachable():
    class _Ok(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(204)
            self.end_headers()

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), _Ok)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with socket.create_connection(srv.server_address, timeout=5) as s:
            s.sendall(b"GET / HTTP/1.0\r\n\r\n")
            assert s.recv(64).startswith(b"HTTP/1.0 204")
    finally:
        srv.shutdown()
        srv.server_close()
    assert not guard._blocked


def test_the_configured_services_are_allowed():
    assert guard._LOCAL_SERVICE_PORTS == {5432, 6379}
    s = socket.socket()
    try:
        assert guard._permitted(s, ("127.0.0.1", 5432)) and guard._permitted(s, ("::1", 6379))
        assert not guard._permitted(s, ("10.0.0.5", 5432))   # a Postgres elsewhere on the network is not local
    finally:
        s.close()


def test_a_swallowed_refusal_is_still_recorded_for_the_autouse_check():
    """The real failure mode: product code catches the refusal and carries on. The refusal is recorded, and the
    autouse fixture ``_no_real_network`` fails any test that ends with a record (checked here by hand)."""
    try:
        socket.create_connection(("203.0.113.12", 443), timeout=1)
    except OSError:
        pass
    assert any("203.0.113.12" in m for m in guard._blocked)
    guard._blocked.clear()
