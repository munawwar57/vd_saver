"""Shared fixtures. `api` replaces only the socket layer and, where a test asks for it, yt-dlp's page parsing.
URL checks, redirect handling, the host allowlist, probing and error mapping are the real code."""

import email.message

import pytest
from fastapi.testclient import TestClient
from yt_dlp.extractor.facebook import FacebookIE, FacebookReelIE
from yt_dlp.extractor.instagram import InstagramIE
from yt_dlp.extractor.linkedin import LinkedInIE
from yt_dlp.extractor.tiktok import TikTokIE

from app import main
from app.core import network, security
from app.services.public_pages import PinPageIE

KEY = {"X-API-Key": "test-key"}


def mp4(width, height, sound=True):
    """The start of an MP4 file, with a complete index."""
    tkhd = b"tkhd" + bytes(76) + (width << 16).to_bytes(4, "big") + (height << 16).to_bytes(4, "big")
    index = b"moov" + tkhd + (b"hdlrsoun" if sound else b"hdlrvide")
    return b"\x00\x00\x00\x18ftypisom" + bytes(12) + (len(index) + 4).to_bytes(4, "big") + index


def media(width=1080, height=1920, total=5000, sound=True):
    body = mp4(width, height, sound)
    return 206, {"Content-Range": f"bytes 0-{len(body) - 1}/{total}"}, body


@pytest.fixture
def stub(monkeypatch):
    """`stub(handler)` answers every request that passes the guard. `stub.calls` lists those requests."""
    def install(handler):
        def send(self, req):
            install.calls.append(req)
            status, headers, body = handler(req)
            message = email.message.Message()
            for name, value in headers.items():
                message[name] = value
            return network._reply(body, message, req.full_url, status, "stub")
        monkeypatch.setattr(network._HTTPSHandler, "_send", send)
    install.calls = []
    install(lambda req: pytest.fail(f"unexpected outbound request to {req.full_url}"))
    return install


@pytest.fixture
def api(monkeypatch, stub):
    monkeypatch.setenv("API_KEYS", "other-key, test-key")
    for name in ("RATE_LIMIT_PER_MINUTE", "MAX_CONCURRENT_EXTRACTIONS", "CACHE_TTL_SECONDS", "THREADS_ACCESS_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    security._windows.clear()
    with TestClient(main.app, raise_server_exceptions=False) as client:
        client.stub, client.calls = stub, stub.calls
        yield client


@pytest.fixture
def ytdlp(monkeypatch):
    """`ytdlp(result)` makes yt-dlp's extractors return a result, or raise it when it is an exception."""
    def install(result):
        def real_extract(self, url):
            install.urls.append(url)
            if isinstance(result, Exception):
                raise result
            return result(self) if callable(result) else dict(result)
        for extractor in (FacebookIE, FacebookReelIE, InstagramIE, TikTokIE, LinkedInIE, PinPageIE):
            monkeypatch.setattr(extractor, "_real_extract", real_extract)
        monkeypatch.setattr(InstagramIE, "_real_initialize", lambda self: None)
    install.urls = []
    return install
