"""Submitted URLs: which are accepted, what they become, and how share links are resolved."""

import pytest

from app.errors import ApiError
from app.services.url_validator import parse
from test_api import assert_failure, post

FB, IG, TT, TH = "https://www.facebook.com", "https://www.instagram.com", "https://www.tiktok.com", "https://www.threads.com"


@pytest.mark.parametrize("url,status,code,platform", [
    ("not a url", 400, "invalid_url", None),
    ("notaurl", 400, "invalid_url", None),
    ("ftp://www.facebook.com/reel/1234567890", 400, "invalid_url", None),
    ("file:///etc/passwd", 400, "invalid_url", None),
    ("https://[::1", 400, "invalid_url", None),
    ("https://www.facebook.com:99999/reel/1234567890", 400, "invalid_url", None),
    ("https://www.facebook.com:8443/reel/1234567890", 400, "invalid_url", None),
    ("https://user:pw@www.facebook.com/reel/1234567890", 400, "invalid_url", None),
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
    ("https://www.facebook.com/l.php?u=https://evil.example/#!/x/posts/123456", 400, "invalid_url", "facebook"),
    ("https://www.instagram.com/someone/", 400, "invalid_url", "instagram"),
    ("https://www.instagram.com/reels/audio/123456789/", 400, "invalid_url", "instagram"),
    ("https://www.instagram.com/stories/someone/123456789/", 400, "invalid_url", "instagram"),
    ("https://www.tiktok.com/@someone", 400, "invalid_url", "tiktok"),
    ("https://www.tiktok.com/@a/photo/6718335390845095173", 400, "invalid_url", "tiktok"),
    ("https://www.threads.com/@meta", 400, "invalid_url", "threads"),
])
def test_rejects_invalid_urls_without_outbound_requests(api, url, status, code, platform):
    assert_failure(post(api, url), status, code, platform)
    assert api.calls == []


@pytest.mark.parametrize("url,platform,canonical", [
    ("https://www.facebook.com/watch/?v=10153231379946729&ref=sharing", "facebook", f"{FB}/watch/?v=10153231379946729"),
    ("https://m.facebook.com/facebook/videos/10153231379946729/", "facebook", f"{FB}/facebook/videos/10153231379946729/"),
    ("https://www.facebook.com/p/videos/a-title/10153231379946729", "facebook",
     f"{FB}/p/videos/a-title/10153231379946729"),
    ("http://www.facebook.com/reel/1234567890?s=1#x", "facebook", f"{FB}/reel/1234567890"),
    ("https://fb.com/reels/1234567890", "facebook", f"{FB}/reel/1234567890"),
    ("https://www.facebook.com/cnn/posts/pfbid0abc123", "facebook", f"{FB}/cnn/posts/pfbid0abc123"),
    ("https://www.facebook.com/groups/123/permalink/4567890/", "facebook", f"{FB}/groups/123/permalink/4567890/"),
    ("https://www.facebook.com/story.php?story_fbid=pfbid0abc&id=100", "facebook",
     f"{FB}/story.php?story_fbid=pfbid0abc&id=100"),
    ("https://www.instagram.com/reel/DAbc_12-x/?igsh=1", "instagram", f"{IG}/p/DAbc_12-x/"),
    ("https://www.instagram.com/reels/DAbc123/", "instagram", f"{IG}/p/DAbc123/"),
    ("https://instagram.com/nasa/reel/DAbc123/", "instagram", f"{IG}/p/DAbc123/"),
    ("https://www.instagram.com/p/DAbc123/embed/", "instagram", f"{IG}/p/DAbc123/"),
    ("https://www.tiktok.com/@a.b/video/6718335390845095173?lang=en", "tiktok", f"{TT}/@/video/6718335390845095173"),
    ("https://m.tiktok.com/v/6718335390845095173.html", "tiktok", f"{TT}/@/video/6718335390845095173"),
    ("https://www.tiktok.com/embed/v2/6718335390845095173", "tiktok", f"{TT}/@/video/6718335390845095173"),
    ("https://www.threads.net/@meta/post/DDzbnVKx57R?x=1", "threads", f"{TH}/@meta/post/DDzbnVKx57R"),
    ("https://www.threads.com/t/DDzbnVKx57R/", "threads", f"{TH}/t/DDzbnVKx57R"),
])
def test_accepts_video_urls(url, platform, canonical):
    video = parse(url)
    assert (video.platform.name, video.url, video.is_share_link) == (platform, canonical, False)


@pytest.mark.parametrize("url,platform", [
    ("https://fb.watch/abc_123/", "facebook"), ("https://www.facebook.com/share/v/1AbC/", "facebook"),
    ("https://www.facebook.com/share/1AbC/", "facebook"), ("https://www.instagram.com/share/reel/BAbc123", "instagram"),
    ("https://vm.tiktok.com/ZMabc/", "tiktok"), ("https://vt.tiktok.com/ZSabc", "tiktok"),
    ("https://www.tiktok.com/t/ZTabc/", "tiktok"), ("https://www.threads.com/share/NTMbbBtgS", "threads"),
])
def test_recognizes_share_links(url, platform):
    video = parse(url)
    assert (video.platform.name, video.is_share_link) == (platform, True)


def test_carousel_position_is_kept():
    assert parse("https://www.instagram.com/p/DAbc123/?img_index=3").item == 3
    assert parse("https://www.instagram.com/p/DAbc123/?img_index=-1").item is None


def test_invalid_ports_and_hosts_never_raise_other_errors():
    for url in ("https://", "https://:443/", "https://www.facebook.com:/reel/x", "http://[fe80::1%25eth0]/", "//x/y"):
        with pytest.raises(ApiError):
            parse(url)


@pytest.mark.parametrize("location", [
    "http://169.254.169.254/", "https://evil.example/reel/1234567890", "file:///etc/passwd",
    "https://www.tiktok.com/@a/video/6718335390845095173", "/login/", "https://fb.watch/loop/", None])
def test_share_links_cannot_leave_the_platform(api, location):
    api.stub(lambda req: (302 if location else 200, {"Location": location} if location else {}, b""))
    assert_failure(post(api, "https://fb.watch/abc/"), 422, "unresolved_link", "facebook")
    assert {req.host for req in api.calls} == {"fb.watch"}
    assert len(api.calls) <= 4


@pytest.mark.parametrize("url,hops,expected", [
    ("https://fb.watch/abc/", ["https://www.facebook.com/watch/?v=1234567890&extid=x"], f"{FB}/watch/?v=1234567890"),
    ("https://www.facebook.com/share/r/1AbC/", ["/reel/1234567890/?rdid=x"], f"{FB}/reel/1234567890"),
    ("https://vm.tiktok.com/ZMabc/", ["https://www.tiktok.com/t/ZTabc/", "/@a/video/6718335390845095173?_r=1"],
     f"{TT}/@/video/6718335390845095173"),
])
def test_share_links_resolve_to_the_video(api, ytdlp, url, hops, expected):
    replies = iter(hops)
    api.stub(lambda req: (302, {"Location": next(replies)}, b""))
    ytdlp({"id": "1", "title": "x", "formats": []})
    assert post(api, url).json()["error"]["code"] == "not_a_video"  # reached the extractor
    assert ytdlp.urls == [expected]


def test_malformed_redirect(api):
    api.stub(lambda req: (302, {"Location": "http://[::1"}, b""))
    assert_failure(post(api, "https://fb.watch/abc/"), 502, "upstream_error", "facebook")


def test_dead_share_link(api):
    api.stub(lambda req: (404, {}, b""))
    assert_failure(post(api, "https://fb.watch/abc/"), 404, "video_not_found", "facebook")
