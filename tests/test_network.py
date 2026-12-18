"""The network guard: what the server refuses to contact, at the URL, redirect and connection level."""

import gzip
import socket
import time

import pytest
from yt_dlp.networking.exceptions import HTTPError, RequestError

from app.core import network
from app.core.network import BlockedDestination, DeadlineExceeded, Guard, GuardedSession
from app.services.platform_detector import FACEBOOK, PINTEREST, THREADS

PAGE = "https://www.facebook.com/reel/1234567890"


@pytest.fixture
def session():
    with GuardedSession(Guard(FACEBOOK, time.monotonic() + 30)) as session:
        yield session


@pytest.mark.parametrize("address,public", [
    ("157.240.1.35", True), ("2a03:2880:f12f:83:face:b00c:0:25de", True), ("64:ff9b::9df0:123", True),
    ("127.0.0.1", False), ("10.0.0.5", False), ("172.16.0.1", False), ("192.168.1.1", False), ("0.0.0.0", False),
    ("169.254.169.254", False), ("100.64.0.1", False), ("224.0.1.1", False), ("240.0.0.1", False),
    ("255.255.255.255", False), ("::1", False), ("::", False), ("fe80::1%eth0", False), ("fd00::1", False),
    ("ff02::1", False), ("::ffff:127.0.0.1", False), ("64:ff9b::7f00:1", False), ("2002:7f00:1::", False),
])
def test_public_addresses(address, public):
    assert network.is_public_address(address) is public


def fake_dns(monkeypatch, *answers):
    """Each lookup gets the next answer, as with DNS rebinding. Returns the lookups and the dialled addresses."""
    lookups, dialled = [], []

    class FakeSocket:
        def __init__(self, *_): ...
        def settimeout(self, _): ...
        def close(self): ...

        def connect(self, address):
            dialled.append(address[0])
            raise ConnectionRefusedError("stop here")

    def getaddrinfo(host, port, *_, **__):
        answer = answers[min(len(lookups), len(answers) - 1)]
        lookups.append(host)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port)) for address in answer]

    monkeypatch.setattr(network.socket, "getaddrinfo", getaddrinfo)
    monkeypatch.setattr(network.socket, "socket", FakeSocket)
    return lookups, dialled


@pytest.mark.parametrize("answer", [["127.0.0.1"], ["169.254.169.254"], ["157.240.1.35", "10.0.0.1"]])
def test_allowed_host_with_a_private_address_is_never_dialled(session, monkeypatch, answer):
    _, dialled = fake_dns(monkeypatch, answer)
    with pytest.raises(BlockedDestination):
        session.fetch(PAGE)
    assert dialled == []


def test_dns_rebinding_cannot_change_the_dialled_address(session, monkeypatch):
    lookups, dialled = fake_dns(monkeypatch, ["157.240.1.35"], ["127.0.0.1"])
    with pytest.raises(RequestError):
        session.fetch(PAGE)
    assert (lookups, dialled) == (["www.facebook.com"], ["157.240.1.35"])


@pytest.mark.parametrize("url", [
    "http://www.facebook.com/x", "https://www.facebook.com:8443/x",
    "https://evil.example/x", "https://facebook.com.evil.example/x", "https://127.0.0.1/x",
    "https://evilfbcdn.net/x", "https://ab/x", "https://www.instagram.com/x", "file:///etc/passwd", "ftp://www.facebook.com/x",
    "data:text/plain,x",
])
def test_blocked_urls(session, stub, url):
    with pytest.raises(BlockedDestination):
        session.fetch(url)
    assert stub.calls == []


@pytest.mark.parametrize("location", [
    "http://127.0.0.1/", "http://www.facebook.com/x", "https://evil.example/", "https://www.tiktok.com/",
    "https://169.254.169.254/latest/meta-data/", "//evil.example/x"])
def test_blocked_redirects(session, stub, location):
    stub(lambda req: (302, {"Location": location}, b""))
    with pytest.raises(BlockedDestination):
        session.fetch(PAGE)
    assert len(stub.calls) == 1


def test_country_sites_are_allowed_but_other_subdomains_are_not():
    guard = Guard(PINTEREST, time.monotonic() + 30)
    guard.check("https://uk.pinterest.com/pin/1/")
    for url in ("https://abc.pinterest.com/", "https://u1.pinterest.com/", "https://uk.evil.com/", "https://uk/"):
        with pytest.raises(BlockedDestination):
            guard.check(url)


def test_credentials_in_a_url_are_blocked(session):
    with pytest.raises(BlockedDestination):
        session.guard.check("https://u:p@www.facebook.com/x")
    assert not session.guard.is_media_url("https://video.xx.fbcdn.net@evil.example/a.mp4")


def test_redirects_are_limited(session, stub):
    stub(lambda req: (302, {"Location": f"{PAGE}?n={len(stub.calls)}"}, b""))
    with pytest.raises(HTTPError):
        session.fetch(PAGE)
    assert len(stub.calls) == network.MAX_REDIRECTS + 1


def test_redirect_within_the_platform_is_followed(session, stub):
    stub(lambda req: (200, {}, b"ok") if req.host == "m.facebook.com"
         else (302, {"Location": "https://m.facebook.com/x"}, b""))
    assert session.fetch(PAGE).read() == b"ok"


def test_page_size_limit_covers_compressed_pages(session, stub, monkeypatch):
    monkeypatch.setattr(network, "MAX_PAGE_BYTES", 1000)
    stub(lambda req: (200, {"Content-Encoding": "gzip"}, gzip.compress(b"a" * 900)))
    assert session.fetch(PAGE).read() == b"a" * 900
    for reply in ((200, {}, b"a" * 1001), (200, {"Content-Encoding": "gzip"}, gzip.compress(b"a" * 1_000_000))):
        stub(lambda req: reply)
        with pytest.raises(RequestError, match="too large"):
            session.fetch(PAGE)


def test_deadline_and_cancellation_stop_the_next_request(session, stub):
    session.guard.cancelled.set()
    with pytest.raises(DeadlineExceeded):
        session.fetch(PAGE)
    with GuardedSession(Guard(FACEBOOK, time.monotonic() - 1)) as late, pytest.raises(DeadlineExceeded):
        late.fetch(PAGE)
    assert stub.calls == []


def test_undocumented_endpoints_are_answered_locally(session, stub):
    assert session.fetch("https://www.facebook.com/video/tahoe/async/1/").read() == b""
    assert session.fetch("https://www.facebook.com/api/graphql/").read() == b""
    assert stub.calls == []


def test_proxy_settings_of_the_host_are_ignored(monkeypatch, stub):
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
    stub(lambda req: (200, {}, b"direct"))
    with GuardedSession(Guard(FACEBOOK, time.monotonic() + 30)) as session:
        assert session.fetch(PAGE).read() == b"direct"


def test_token_is_not_forwarded_to_another_host(stub):
    stub(lambda req: (200, {}, b"") if req.host == "www.threads.com"
         else (302, {"Location": "https://www.threads.com/x"}, b""))
    with GuardedSession(Guard(THREADS, time.monotonic() + 30)) as session:
        session.fetch("https://graph.threads.net/v1.0/me", {"Authorization": "Bearer secret"})
    assert [req.get_header("Authorization") for req in stub.calls] == ["Bearer secret", None]


def test_redact_removes_signatures():
    text = network.redact("failed: https://video.xx.fbcdn.net/v/a.mp4?oh=SIGN&oe=1 and https://x.y/z#tok")
    assert text == "failed: https://video.xx.fbcdn.net/v/a.mp4?... and https://x.y/z?..."
