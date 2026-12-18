"""The HTTP contract that the Android app depends on. Platform replies are stubbed; test_live.py uses real ones."""

import json
from urllib.parse import parse_qs, urlsplit

import pytest

from app.core import security
from conftest import KEY, media

FIELDS = {"success", "platform", "video_title", "thumbnail", "available_formats", "download_url", "error"}
MEDIA = "https://video.xx.fbcdn.net/v/clip.mp4"
THUMBNAIL = "https://x.fbcdn.net/t.jpg"
THREADS_URL = "https://www.threads.com/@meta/post/DDzbnVKx57R"


def post(api, url, **extra):
    return api.post("/api/v1/extract", json={"url": url, **extra}, headers=KEY)


def assert_failure(response, status, code, platform=None):
    body = response.json()
    assert (response.status_code, body["error"]["code"]) == (status, code), body
    assert set(body) == FIELDS
    assert body["success"] is False and body["download_url"] is None and body["available_formats"] == []
    assert body["platform"] == platform


def assert_success(response, platform, title, url=MEDIA, thumbnail=THUMBNAIL):
    """The exact reply of the first version of this API. Do not loosen it: the app may parse strictly."""
    body = response.json()
    assert response.status_code == 200, body
    assert body == {
        "success": True, "platform": platform, "video_title": title, "thumbnail": thumbnail,
        "available_formats": [{"quality": "1080p", "width": 1080, "height": 1920, "format": "mp4",
                               "size_bytes": 5000, "url": url}],
        "download_url": url, "error": None,
    }


def test_health_needs_no_key(api):
    for path in ("/", "/health"):
        response = api.get(path)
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
    monkeypatch.setattr(security.time, "time", lambda: 1_000_000.0)
    assert [post(api, "https://x.example/").status_code for _ in range(2)] == [422, 422]
    limited = post(api, "https://x.example/")
    assert_failure(limited, 429, "rate_limited")
    assert 0 < int(limited.headers["retry-after"]) <= 60
    other = api.post("/api/v1/extract", json={"url": "https://x.example/"}, headers={"X-API-Key": "other-key"})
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


@pytest.mark.parametrize("platform,url,cdn", [
    ("facebook", "https://www.facebook.com/reel/1234567890", MEDIA),
    ("facebook", "https://www.facebook.com/watch/?v=1234567890", MEDIA),
    ("instagram", "https://www.instagram.com/nasa/reel/DAbc123/", MEDIA),
    ("tiktok", "https://www.tiktok.com/@a/video/6718335390845095173", "https://v16.tiktokcdn.com/v/clip.mp4"),
    ("linkedin", "https://www.linkedin.com/feed/update/urn:li:activity:7016901149999955968",
     "https://dms.licdn.com/v/clip.mp4"),
    ("pinterest", "https://www.pinterest.com/pin/664281013778109217/", "https://v1.pinimg.com/v/clip.mp4"),
])
def test_success_reply_is_unchanged(api, ytdlp, platform, url, cdn):
    api.stub(lambda req: media())
    thumbnail = cdn.replace("clip.mp4", "t.jpg")
    ytdlp({"id": "1", "title": "Clip", "thumbnail": thumbnail, "duration": 9,
           "formats": [{"format_id": "hd", "url": cdn, "ext": "mp4"}]})
    assert_success(post(api, url), platform, "Clip", cdn, thumbnail)


def test_unexpected_errors_stay_structured(api, monkeypatch):
    def broken(*_):
        raise RuntimeError("secret detail")
    monkeypatch.setattr("app.services.extractor.select_formats", broken)
    monkeypatch.setattr("app.services.ytdlp_engine.lookup", lambda *_: type("Info", (), {"streams": []}))
    response = post(api, "https://www.facebook.com/reel/1234567890")
    assert_failure(response, 500, "internal_error")
    assert "secret detail" not in response.text


def test_threads_without_a_token(api):
    for url in (THREADS_URL, "https://www.threads.com/share/NTMbbBtgS"):
        assert_failure(post(api, url), 503, "platform_not_configured", "threads")
    assert api.calls == []


def threads_api(reply):
    """Stub: serve an MP4 from the media host and `reply(path, params)` from the official Threads API."""
    def handler(req):
        if req.host == "video.xx.fbcdn.net":
            assert not req.has_header("Authorization")  # the token must never reach the media host
            return media()
        assert req.host == "graph.threads.net" and req.get_header("Authorization") == "Bearer secret-token"
        assert "secret-token" not in req.full_url
        parts = urlsplit(req.full_url)
        status, data = reply(parts.path, {k: v[0] for k, v in parse_qs(parts.query).items()})
        return status, {}, json.dumps(data).encode()
    return handler


@pytest.mark.parametrize("username,path", [("me_user", "/v1.0/me/threads"), ("meta", "/v1.0/profile_posts")])
def test_threads_with_a_token_follows_pages(api, monkeypatch, username, path):
    monkeypatch.setenv("THREADS_ACCESS_TOKEN", "secret-token")

    def reply(requested, params):
        if requested == "/v1.0/me":
            return 200, {"username": "me_user"}
        assert requested == path
        if params.get("after") != "NEXT":
            return 200, {"data": [{"shortcode": "other"}], "paging": {"cursors": {"after": "NEXT"}}}
        return 200, {"data": [{"shortcode": "DDzbnVKx57R", "media_type": "VIDEO", "media_url": MEDIA,
                               "thumbnail_url": THUMBNAIL, "text": "Hi"}]}

    api.stub(threads_api(reply))
    assert_success(post(api, f"https://www.threads.com/@{username}/post/DDzbnVKx57R"), "threads", "Hi")


@pytest.mark.parametrize("graph_code,http,status,code", [
    (190, 400, 503, "platform_not_configured"), (10, 403, 403, "access_denied"),
    (200, 403, 403, "access_denied"), (100, 400, 404, "video_not_found"),
    (4, 403, 503, "upstream_rate_limited"), (1, 500, 502, "upstream_error"),
])
def test_threads_api_errors_are_mapped(api, monkeypatch, graph_code, http, status, code):
    monkeypatch.setenv("THREADS_ACCESS_TOKEN", "secret-token")
    api.stub(threads_api(lambda *_: (http, {"error": {"code": graph_code, "message": "secret detail"}})))
    response = post(api, THREADS_URL)
    assert_failure(response, status, code, "threads")
    assert "secret detail" not in response.text
