"""API tests. Upstream platform replies are stubbed here, so these tests prove this service's own
behaviour, not that a platform works. See test_live.py for checks against the real platforms."""

import httpx
import pytest
from fastapi.testclient import TestClient

from app import main, platforms, urls
from app.errors import ApiError

KEY = {"X-API-Key": "test-key"}
FIELDS = {"success", "platform", "video_title", "thumbnail", "available_formats", "download_url", "error"}
MEDIA = "https://video.xx.fbcdn.net/v/clip.mp4"
CREDENTIALS = ("FACEBOOK_ACCESS_TOKEN", "INSTAGRAM_ACCESS_TOKEN", "INSTAGRAM_USER_ID", "THREADS_ACCESS_TOKEN")


def mp4(width, height):
    tkhd = b"tkhd" + bytes(76) + (width << 16).to_bytes(4, "big") + (height << 16).to_bytes(4, "big")
    return b"\x00\x00\x00\x18ftypisom" + bytes(12) + tkhd


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setenv("API_KEYS", "other-key, test-key")
    monkeypatch.delenv("RATE_LIMIT_PER_MINUTE", raising=False)
    for name in CREDENTIALS:
        monkeypatch.delenv(name, raising=False)
    main._windows.clear()

    async def public(_):
        return None

    monkeypatch.setattr(urls, "check_public_host", public)
    monkeypatch.setattr(platforms, "check_public_host", public)
    with TestClient(main.app, raise_server_exceptions=False) as client:
        client.calls = []

        def stub(handler):
            def record(request):
                client.calls.append(request)
                return handler(request)
            main.app.state.client = httpx.AsyncClient(transport=httpx.MockTransport(record))

        client.stub = stub
        stub(lambda request: pytest.fail(f"unexpected outbound request to {request.url}"))
        yield client


def post(api, url, **kwargs):
    return api.post("/api/v1/extract", json={"url": url}, headers=KEY, **kwargs)


def assert_failure(response, status, code, platform=None):
    body = response.json()
    assert (response.status_code, body["error"]["code"]) == (status, code), body
    assert set(body) == FIELDS
    assert body["success"] is False and body["download_url"] is None and body["available_formats"] == []
    assert body["platform"] == platform


def test_health_needs_no_key(api):
    response = api.get("/health")
    assert (response.status_code, response.json()) == (200, {"status": "ok"})


@pytest.mark.parametrize("headers", [{}, {"X-API-Key": ""}, {"X-API-Key": "wrong"}, {"X-API-Key": "\xff"}])
def test_rejects_bad_api_key(api, headers):
    headers = {k: v.encode("latin-1") for k, v in headers.items()}
    assert_failure(api.post("/api/v1/extract", json={"url": "x"}, headers=headers), 401, "unauthorized")


def test_fails_closed_without_configured_keys(api, monkeypatch):
    monkeypatch.setenv("API_KEYS", " , ")
    assert_failure(api.post("/api/v1/extract", json={"url": "x"}, headers={"X-API-Key": ""}),
                   503, "server_misconfigured")


def test_rate_limit_is_per_key(api, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "2")
    monkeypatch.setattr(main.time, "time", lambda: 1_000_000.0)
    url = "https://www.tiktok.com/@a/video/6718335390845095173"
    assert [post(api, url).status_code for _ in range(2)] == [422, 422]
    limited = post(api, url)
    assert_failure(limited, 429, "rate_limited")
    assert 0 < int(limited.headers["retry-after"]) <= 60
    other = api.post("/api/v1/extract", json={"url": url}, headers={"X-API-Key": "other-key"})
    assert other.status_code == 422


@pytest.mark.parametrize("kwargs", [
    {"content": b"not json"}, {"json": {}}, {"json": {"url": 5}}, {"json": {"url": ""}},
    {"json": {"url": "https://www.tiktok.com/" + "a" * 2048}},
])
def test_rejects_bad_body(api, kwargs):
    assert_failure(api.post("/api/v1/extract", headers=KEY, **kwargs), 422, "invalid_request")


def test_rejects_oversized_body_and_unknown_routes(api):
    assert_failure(api.post("/api/v1/extract", headers=KEY, content=b"x" * 9000), 413, "invalid_request")
    assert_failure(api.post("/api/v1/extract", headers=KEY, content=iter([b"{}"])), 411, "invalid_request")
    assert_failure(api.get("/nope"), 404, "http_error")
    assert_failure(api.get("/api/v1/extract", headers=KEY), 405, "http_error")


@pytest.mark.parametrize("url,status,code,platform", [
    ("not a url", 400, "invalid_url", None),
    ("notaurl", 400, "invalid_url", None),
    ("ftp://www.facebook.com/reel/1234567890", 400, "invalid_url", None),
    ("file:///etc/passwd", 400, "invalid_url", None),
    ("https://[::1", 400, "invalid_url", None),
    ("https://www.facebook.com:99999/reel/1234567890", 400, "invalid_url", None),
    ("https://www.facebook.com:8443/reel/1234567890", 400, "invalid_url", None),
    ("https://www.facebook.com@127.0.0.1/reel/1234567890", 400, "invalid_url", None),
    ("https://www.facebook.com\\@127.0.0.1/", 400, "invalid_url", None),
    ("http://127.0.0.1/reel/1234567890", 422, "unsupported_platform", None),
    ("http://169.254.169.254/latest/meta-data/", 422, "unsupported_platform", None),
    ("http://2130706433/", 422, "unsupported_platform", None),
    ("http://localhost/health", 422, "unsupported_platform", None),
    ("https://facebook.com.evil.example/reel/1234567890", 422, "unsupported_platform", None),
    ("https://evilfacebook.com/reel/1234567890", 422, "unsupported_platform", None),
    ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", 422, "unsupported_platform", None),
    ("https://www.facebook.com/somepage", 400, "invalid_url", "facebook"),
    ("https://www.facebook.com/watch/?v=abc", 400, "invalid_url", "facebook"),
    ("https://www.instagram.com/someone/", 400, "invalid_url", "instagram"),
    ("https://www.tiktok.com/@someone", 400, "invalid_url", "tiktok"),
    ("https://www.tiktok.com/@a/photo/6718335390845095173", 400, "invalid_url", "tiktok"),
    ("https://www.threads.com/@meta", 400, "invalid_url", "threads"),
])
def test_rejects_invalid_urls_without_outbound_requests(api, url, status, code, platform):
    assert_failure(post(api, url), status, code, platform)
    assert api.calls == []


@pytest.mark.parametrize("url,expected", [
    ("https://www.facebook.com/watch/?v=10153231379946729", ("facebook", "10153231379946729", None)),
    ("https://m.facebook.com/facebook/videos/10153231379946729/", ("facebook", "10153231379946729", None)),
    ("https://www.facebook.com/p/videos/a-title/10153231379946729", ("facebook", "10153231379946729", None)),
    ("https://www.facebook.com/reel/1234567890?s=1", ("facebook", "1234567890", None)),
    ("https://fb.watch/abc_123/", ("facebook", None, None)),
    ("https://www.facebook.com/share/v/1AbC/", ("facebook", None, None)),
    ("https://www.instagram.com/reel/DAbc_12-x/?igsh=1", ("instagram", "DAbc_12-x", None)),
    ("https://instagram.com/nasa/reel/DAbc123/", ("instagram", "DAbc123", "nasa")),
    ("https://www.instagram.com/share/reel/BAbc123", ("instagram", None, None)),
    ("https://www.tiktok.com/@a.b/video/6718335390845095173", ("tiktok", "6718335390845095173", None)),
    ("https://vm.tiktok.com/ZMabc/", ("tiktok", None, None)),
    ("https://www.tiktok.com/t/ZTabc/", ("tiktok", None, None)),
    ("https://www.threads.net/@meta/post/DDzbnVKx57R", ("threads", "DDzbnVKx57R", "meta")),
    ("https://www.threads.com/t/DDzbnVKx57R", ("threads", "DDzbnVKx57R", None)),
    ("https://www.threads.com/share/NTMbbBtgS", ("threads", None, None)),
])
def test_recognizes_platform_urls(url, expected):
    ref = urls.parse(url)
    assert (ref.platform, ref.id, ref.username) == expected


def test_tiktok_reports_unavailable_without_contacting_tiktok(api):
    for url in ("https://www.tiktok.com/@scout2015/video/6718335390845095173", "https://vm.tiktok.com/ZMabc/"):
        assert_failure(post(api, url), 422, "download_unavailable", "tiktok")
    assert api.calls == []


@pytest.mark.parametrize("platform,url", [
    ("facebook", "https://www.facebook.com/reel/1234567890"),
    ("instagram", "https://www.instagram.com/reel/DAbc123/"),
    ("threads", "https://www.threads.com/@meta/post/DDzbnVKx57R"),
])
def test_missing_platform_credentials(api, platform, url):
    assert_failure(post(api, url), 503, "platform_not_configured", platform)
    assert api.calls == []


def media_or(reply):
    """Stub: serve an MP4 from the media host and `reply` from the platform API."""
    def handler(request):
        if request.url.host == "video.xx.fbcdn.net":
            assert "authorization" not in request.headers  # the token must never reach the media host
            body = mp4(1080, 1920)
            return httpx.Response(206, content=body, headers={"Content-Range": f"bytes 0-{len(body) - 1}/5000"})
        assert request.headers["authorization"] == "Bearer secret-token"
        assert "secret-token" not in str(request.url)
        return reply(request)
    return handler


def assert_success(response, platform, title):
    body = response.json()
    assert response.status_code == 200, body
    assert body == {
        "success": True, "platform": platform, "video_title": title, "thumbnail": "https://x.fbcdn.net/t.jpg",
        "available_formats": [{"quality": "1080p", "width": 1080, "height": 1920, "format": "mp4",
                               "size_bytes": 5000, "url": MEDIA}],
        "download_url": MEDIA, "error": None,
    }


def test_facebook_mapping(api, monkeypatch):
    monkeypatch.setenv("FACEBOOK_ACCESS_TOKEN", "secret-token")
    api.stub(media_or(lambda r: httpx.Response(200, json={
        "id": "1234567890", "name": "Clip", "picture": "https://x.fbcdn.net/t.jpg", "source": MEDIA})))
    assert_success(post(api, "https://www.facebook.com/reel/1234567890"), "facebook", "Clip")
    assert api.calls[0].url.path == "/v27.0/1234567890"


def test_instagram_mapping_follows_pages(api, monkeypatch):
    monkeypatch.setenv("INSTAGRAM_ACCESS_TOKEN", "secret-token")
    monkeypatch.setenv("INSTAGRAM_USER_ID", "178414")

    def reply(request):
        fields = request.url.params["fields"]
        assert "business_discovery.username(nasa){media.limit(50)" in fields
        post_ = {"shortcode": "DAbc123", "media_type": "VIDEO", "media_url": MEDIA,
                 "thumbnail_url": "https://x.fbcdn.net/t.jpg", "caption": "Launch"}
        page = ({"data": [post_]} if ".after(NEXT)" in fields else
                {"data": [{"shortcode": "other"}], "paging": {"cursors": {"after": "NEXT"}}})
        return httpx.Response(200, json={"business_discovery": {"media": page}})

    api.stub(media_or(reply))
    assert_success(post(api, "https://www.instagram.com/nasa/reel/DAbc123/"), "instagram", "Launch")


@pytest.mark.parametrize("username,path", [("me_user", "/v1.0/me/threads"), ("meta", "/v1.0/profile_posts")])
def test_threads_mapping(api, monkeypatch, username, path):
    monkeypatch.setenv("THREADS_ACCESS_TOKEN", "secret-token")

    def reply(request):
        if request.url.path == "/v1.0/me":
            return httpx.Response(200, json={"username": "me_user"})
        assert request.url.path == path
        return httpx.Response(200, json={"data": [{
            "shortcode": "DDzbnVKx57R", "media_type": "VIDEO", "media_url": MEDIA,
            "thumbnail_url": "https://x.fbcdn.net/t.jpg", "text": "Hi"}]})

    api.stub(media_or(reply))
    assert_success(post(api, f"https://www.threads.com/@{username}/post/DDzbnVKx57R"), "threads", "Hi")


@pytest.mark.parametrize("graph_code,http,status,code", [
    (190, 400, 503, "platform_not_configured"), (10, 403, 403, "access_denied"),
    (200, 403, 403, "access_denied"), (100, 400, 404, "video_not_found"),
    (4, 403, 503, "upstream_rate_limited"), (1, 500, 502, "upstream_error"),
])
def test_platform_errors_are_mapped(api, monkeypatch, graph_code, http, status, code):
    monkeypatch.setenv("FACEBOOK_ACCESS_TOKEN", "secret-token")
    api.stub(lambda r: httpx.Response(http, json={"error": {"code": graph_code, "message": "secret detail"}}))
    response = post(api, "https://www.facebook.com/reel/1234567890")
    assert_failure(response, status, code, "facebook")
    assert "secret detail" not in response.text


@pytest.mark.parametrize("source,media_response", [
    (None, None),  # the platform withheld the file
    ("http://video.xx.fbcdn.net/a.mp4", None),  # not HTTPS
    ("https://evil.example/a.mp4", None),  # not a platform media host
    (MEDIA, httpx.Response(403)),
    (MEDIA, httpx.Response(200, content=b"<html>login</html>")),
])
def test_never_returns_an_unverified_download_url(api, monkeypatch, source, media_response):
    monkeypatch.setenv("FACEBOOK_ACCESS_TOKEN", "secret-token")
    api.stub(lambda r: httpx.Response(200, json={"name": "Clip", "source": source})
             if r.url.host == "graph.facebook.com" else media_response)
    response = post(api, "https://www.facebook.com/reel/1234567890")
    assert_failure(response, 422, "download_unavailable", "facebook")
    assert response.json()["video_title"] == "Clip"


@pytest.mark.parametrize("failure,status,code", [
    (httpx.ReadTimeout("slow"), 504, "upstream_timeout"), (httpx.ConnectError("down"), 502, "upstream_error")])
def test_network_failures(api, monkeypatch, failure, status, code):
    monkeypatch.setenv("FACEBOOK_ACCESS_TOKEN", "secret-token")

    def handler(_):
        raise failure
    api.stub(handler)
    assert_failure(post(api, "https://www.facebook.com/reel/1234567890"), status, code, "facebook")
    assert_failure(post(api, "https://fb.watch/abc/"), status, code, "facebook")


def test_unexpected_errors_stay_structured(api, monkeypatch):
    monkeypatch.setenv("FACEBOOK_ACCESS_TOKEN", "secret-token")

    def handler(_):
        raise RuntimeError("secret-token leaked?")
    api.stub(handler)
    response = post(api, "https://www.facebook.com/reel/1234567890")
    assert_failure(response, 500, "internal_error")
    assert "secret-token" not in response.text


@pytest.mark.parametrize("location", [
    "http://169.254.169.254/", "https://evil.example/reel/1234567890", "file:///etc/passwd",
    "https://www.tiktok.com/@a/video/6718335390845095173", "/login/", "https://fb.watch/loop/", None])
def test_share_links_cannot_leave_the_platform(api, location):
    api.stub(lambda r: httpx.Response(302 if location else 200, headers={"location": location} if location else {}))
    assert_failure(post(api, "https://fb.watch/abc/"), 422, "unresolved_link", "facebook")
    assert {r.url.host for r in api.calls} == {"fb.watch"}


def test_share_link_resolves_to_video(api, monkeypatch):
    monkeypatch.setenv("FACEBOOK_ACCESS_TOKEN", "secret-token")

    def handler(request):
        if request.url.host == "fb.watch":
            return httpx.Response(302, headers={"location": "https://www.facebook.com/watch/?v=1234567890"})
        return media_or(lambda r: httpx.Response(200, json={
            "name": "Clip", "picture": "https://x.fbcdn.net/t.jpg", "source": MEDIA}))(request)
    api.stub(handler)
    assert_success(post(api, "https://fb.watch/abc/"), "facebook", "Clip")


@pytest.mark.parametrize("address,allowed", [
    ("127.0.0.1", False), ("10.0.0.5", False), ("169.254.169.254", False), ("::1", False),
    ("::ffff:127.0.0.1", False), ("157.240.1.35", True)])
def test_private_addresses_are_blocked(monkeypatch, address, allowed):
    import asyncio
    import socket
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", (address, 443))])
    if allowed:
        asyncio.run(urls.check_public_host("www.facebook.com"))
    else:
        with pytest.raises(ApiError):
            asyncio.run(urls.check_public_host("www.facebook.com"))
