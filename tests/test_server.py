"""Whose forwarding headers the shipped server believes, and the address it listens on."""

import http.client
import threading

import pytest
from django.core.exceptions import ImproperlyConfigured
from waitress.server import create_server

from health_info import server as S
from health_info.settings.base import trusted_proxy
from tools import healthcheck


def test_the_server_and_the_healthcheck_read_the_same_port(monkeypatch):
    """Setting HEALTH_INFO_PORT used to move the server only, leaving the probe dead."""
    monkeypatch.setenv("HEALTH_INFO_PORT", "8020")

    assert S.server_options()["listen"] == "0.0.0.0:8020"
    assert healthcheck.target_url() == "http://127.0.0.1:8020/api/v1/healthz"


def test_the_port_defaults_to_8000_and_a_bad_one_refuses_to_start(monkeypatch):
    monkeypatch.delenv("HEALTH_INFO_PORT", raising=False)
    assert S.server_options()["listen"] == "0.0.0.0:8000"

    monkeypatch.setenv("HEALTH_INFO_PORT", "8000; rm -rf /")
    with pytest.raises(ImproperlyConfigured, match="HEALTH_INFO_PORT"):
        S.server_options()


def test_proxying_without_an_address_refuses_to_start(monkeypatch):
    monkeypatch.setenv("HEALTH_INFO_TRUST_PROXY", "true")
    monkeypatch.delenv("HEALTH_INFO_TRUSTED_PROXY", raising=False)

    with pytest.raises(ImproperlyConfigured, match="HEALTH_INFO_TRUSTED_PROXY"):
        trusted_proxy()


def test_a_range_is_refused_because_waitress_matches_one_address(monkeypatch):
    monkeypatch.setenv("HEALTH_INFO_TRUST_PROXY", "true")
    monkeypatch.setenv("HEALTH_INFO_TRUSTED_PROXY", "172.18.0.0/16")

    with pytest.raises(ImproperlyConfigured, match="must be one IP address"):
        trusted_proxy()


def test_the_named_proxy_is_the_one_the_server_trusts(monkeypatch):
    monkeypatch.setenv("HEALTH_INFO_TRUST_PROXY", "true")
    monkeypatch.setenv("HEALTH_INFO_TRUSTED_PROXY", "172.18.0.2")

    options = S.server_options()

    assert options["trusted_proxy"] == "172.18.0.2"
    assert options["trusted_proxy_count"] == 1
    assert options["trusted_proxy_headers"] == {"x-forwarded-proto", "x-forwarded-for"}


def test_without_proxying_no_peer_is_trusted(monkeypatch):
    monkeypatch.setenv("HEALTH_INFO_TRUST_PROXY", "false")
    monkeypatch.setenv("HEALTH_INFO_TRUSTED_PROXY", "172.18.0.2")

    options = S.server_options()

    assert "trusted_proxy" not in options
    # Everyone's forwarding headers are deleted, so REMOTE_ADDR is the peer itself.
    assert options["clear_untrusted_proxy_headers"] is True


class Probe:
    """A server on a throwaway loopback port, reporting what the app was handed."""

    def __init__(self, monkeypatch, trusted):
        self.seen = []
        monkeypatch.setenv("HEALTH_INFO_TRUST_PROXY", "true")
        monkeypatch.setenv("HEALTH_INFO_TRUSTED_PROXY", trusted)
        options = dict(S.server_options())
        options["listen"] = "127.0.0.1:0"
        self.server = create_server(self.app, **options)
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()

    def app(self, environ, start_response):
        self.seen.append((environ["REMOTE_ADDR"], environ.get("HTTP_X_FORWARDED_FOR")))
        start_response("200 OK", [("Content-Type", "text/plain")])
        return [b"ok"]

    def get(self, headers):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.effective_port, timeout=20)
        try:
            connection.request("GET", "/", headers={"Host": "records.example.test", **headers})
            response = connection.getresponse()
            response.read()
            assert response.status == 200
        finally:
            connection.close()
        return self.seen[-1]

    def close(self):
        self.server.close()
        self.thread.join(timeout=20)


@pytest.fixture
def trusted_peer(monkeypatch):
    probe = Probe(monkeypatch, "127.0.0.1")
    try:
        yield probe
    finally:
        probe.close()


@pytest.fixture
def other_peer(monkeypatch):
    probe = Probe(monkeypatch, "10.0.0.9")
    try:
        yield probe
    finally:
        probe.close()


def test_only_the_hop_the_trusted_proxy_appended_is_used(trusted_peer):
    """A client's own X-Forwarded-For is not the address it is counted against."""
    address, forwarded = trusted_peer.get(
        {"X-Forwarded-For": "203.0.113.9, 198.51.100.7", "X-Forwarded-Proto": "https"}
    )

    # One trusted proxy: waitress keeps the last hop, the one that proxy appended.
    assert address == "198.51.100.7"
    assert forwarded == "198.51.100.7"
    assert "203.0.113.9" not in forwarded


def test_a_peer_that_is_not_the_named_proxy_cannot_set_the_address(other_peer):
    address, forwarded = other_peer.get({"X-Forwarded-For": "203.0.113.9"})

    assert address == "127.0.0.1"
    assert forwarded is None
