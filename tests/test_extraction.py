"""How yt-dlp's results and failures become this API's replies. Platform pages are simulated here, so these
tests do not prove that a platform works. See test_live.py for that."""

import json
import socket
import threading

import pytest
from yt_dlp.extractor.instagram import InstagramIE
from yt_dlp.extractor.tiktok import TikTokIE
from yt_dlp.networking.exceptions import TransportError
from yt_dlp.utils import ExtractorError, GeoRestrictedError

from app.services import extractor, format_selector
from app.services.public_pages import MAX_PIN_PAGE_LOADS
from conftest import media
from test_api import assert_failure, post

FB_URL = "https://www.facebook.com/reel/1234567890"
IG_URL = "https://www.instagram.com/reel/DAbc123/"
TT_URL = "https://www.tiktok.com/@scout2015/video/6718335390845095173"
LI_URL = "https://www.linkedin.com/posts/a_b-activity-7151241570371948544-4Gu7"
PIN_URL = "https://www.pinterest.com/pin/664281013778109217/"
CDN = "https://video.xx.fbcdn.net"


def stream(name, **extra):
    return {"format_id": name, "url": f"{CDN}/{name}.mp4", "ext": "mp4"} | extra


def video(*formats, **extra):
    return {"id": "1", "title": "Clip", "formats": list(formats), **extra}


def names(body):
    return [f["url"].rpartition("/")[2] for f in body["available_formats"]]


SIZES = {"/sd.mp4": (360, 640), "/hd.mp4": (720, 1280), "/hd2.mp4": (720, 1280), "/v1080.mp4": (1080, 1920)}


def serve_media(req):
    path = req.selector.partition("?")[0]
    if path == "/audio.mp4":
        return media(0, 0)
    return media(*SIZES[path], total=9000 if path == "/hd2.mp4" else 5000, sound=path != "/v1080.mp4")


def test_best_complete_format_comes_first_and_split_streams_stay_out(api, ytdlp):
    api.stub(serve_media)
    ytdlp(video(stream("audio", ext="m4a", vcodec="none", acodec="mp4a"), stream("sd"), stream("hd"), stream("hd2"),
                stream("v1080", vcodec="av01", acodec="none", height=1920, width=1080)))
    body = post(api, FB_URL).json()
    assert names(body) == ["hd2.mp4", "sd.mp4"]  # the larger of two equal sizes, and nothing without sound
    assert body["download_url"] == body["available_formats"][0]["url"]


def test_details_add_split_streams_and_duration(api, ytdlp):
    api.stub(serve_media)
    ytdlp(video(stream("audio", ext="m4a", vcodec="none", acodec="mp4a"), stream("hd"),
                stream("v1080", vcodec="av01", acodec="none"), duration=12.5))
    body = post(api, FB_URL, details=True).json()
    assert body["duration"] == 12.5
    assert [(f["format_id"], f["format"], f["has_video"], f["has_audio"]) for f in body["available_formats"]] == [
        ("hd", "mp4", True, True), ("v1080", "mp4", True, False), ("audio", "m4a", False, True)]
    assert body["download_url"].endswith("/hd.mp4")


def test_silent_video_is_complete(api, ytdlp):
    api.stub(serve_media)
    ytdlp(video(stream("v1080", vcodec="avc1", acodec="none")))
    assert names(post(api, IG_URL).json()) == ["v1080.mp4"]


def test_only_split_streams_is_an_error_not_a_silent_file(api, ytdlp):
    api.stub(serve_media)
    ytdlp(video(stream("v1080", vcodec="av01", acodec="none"), stream("audio", ext="m4a", vcodec="none")))
    response = post(api, FB_URL)
    assert_failure(response, 422, "download_unavailable", "facebook")
    assert response.json()["video_title"] == "Clip"


def test_streaming_playlists_are_not_offered(api, ytdlp):
    ytdlp(video({"format_id": "hls", "url": f"{CDN}/x.m3u8", "ext": "mp4", "protocol": "m3u8_native"}))
    assert_failure(post(api, FB_URL), 422, "download_unavailable", "facebook")


@pytest.mark.parametrize("url,reply", [
    ("http://video.xx.fbcdn.net/a.mp4", None),
    ("https://evil.example/a.mp4", None),
    ("https://127.0.0.1/a.mp4", None),
    ("https://video.xx.fbcdn.net:8443/a.mp4", None),
    ("https://video.xx.fbcdn.net.evil.example/a.mp4", None),
    (f"{CDN}/expired.mp4", (403, {}, b"")),
    (f"{CDN}/html.mp4", (200, {}, b"<html>login</html>")),
    (f"{CDN}/empty.mp4", (200, {}, b"")),
    (f"{CDN}/moved.mp4", (302, {"Location": f"{CDN}/gone.mp4"}, b"")),
])
def test_never_returns_an_unverified_media_url(api, ytdlp, url, reply):
    if reply:
        api.stub(lambda req: reply if "gone" not in req.selector else (404, {}, b""))
    ytdlp(video({"format_id": "hd", "url": url, "ext": "mp4"}, thumbnail="https://evil.example/t.jpg"))
    response = post(api, FB_URL)
    assert_failure(response, 422, "download_unavailable", "facebook")
    assert response.json()["thumbnail"] is None


def test_media_redirect_to_another_host_is_blocked(api, ytdlp):
    api.stub(lambda req: (302, {"Location": "http://169.254.169.254/"}, b""))
    ytdlp(video(stream("hd")))
    assert_failure(post(api, FB_URL), 502, "upstream_error", "facebook")
    assert len(api.calls) == 1


def test_media_is_probed_without_special_headers_and_not_downloaded(api, ytdlp):
    api.stub(serve_media)
    ytdlp(video(stream("hd", http_headers={"Referer": "https://x.y/", "Cookie": "a=b"})))
    assert post(api, FB_URL).status_code == 200
    (request,) = api.calls
    assert request.get_header("Range") == f"bytes=0-{format_selector.PROBE_BYTES - 1}"
    assert not request.has_header("Referer") and not request.has_header("Cookie")


@pytest.mark.parametrize("query,expected", [("", "sd.mp4"), ("?img_index=3", "hd.mp4"), ("?img_index=1", "sd.mp4"),
                                            ("?img_index=9", "sd.mp4")])
def test_carousel_returns_the_linked_or_first_video(api, ytdlp, query, expected):
    api.stub(serve_media)
    ytdlp({"_type": "playlist", "id": "1", "title": "Post", "entries": [
        {"id": "a", "title": "photo", "formats": []}, video(stream("sd")), video(stream("hd"))]})
    assert names(post(api, f"https://www.instagram.com/p/DAbc123/{query}").json()) == [expected]


@pytest.mark.parametrize("url,info,title", [
    (IG_URL, {"title": "Video by nasa", "description": "Launch day"}, "Launch day"),
    (IG_URL, {"title": "Video by nasa"}, "Video by nasa"),
    (FB_URL, {"title": "9.9K views · 339 reactions | Nice | Page", "description": "Nice clip"}, "Nice clip"),
    (FB_URL, {"title": "119 reactions · 1.4K shares | Page on Reels"}, "Page on Reels"),
    (FB_URL, {"title": "Cats | Dogs", "description": "long text"}, "Cats | Dogs"),
    (LI_URL, {"title": "#news | Jo Doe | 1,082 comments", "description": "long text"}, "#news | Jo Doe"),
    (LI_URL, {"title": "Cloud Center? | MathWorks"}, "Cloud Center? | MathWorks"),
])
def test_titles(api, ytdlp, url, info, title):
    api.stub(serve_media)
    ytdlp({**video(stream("hd", url="https://dms.licdn.com/hd.mp4" if url == LI_URL else f"{CDN}/hd.mp4")), **info})
    assert post(api, url).json()["video_title"] == title


def http_error(status):
    """Fail the way yt-dlp does: a real request, inside an extractor."""
    return lambda ie: ie._download_webpage("https://www.facebook.com/x", "1"), lambda req: (status, {}, b"")


@pytest.mark.parametrize("failure,status,code", [
    (ExtractorError("You do not have permission to view this post. Log into an account", expected=True),
     403, "private_video"),
    (ExtractorError("This content is only available for registered users who follow this account", expected=True),
     403, "private_video"),
    (ExtractorError("This video is age-restricted and requires authentication", expected=True), 403, "login_required"),
    (ExtractorError("Restricted Video: You must be 18 years old", expected=True), 403, "login_required"),
    (ExtractorError("The webpage request was redirected to the login page. You have exceeded the rate-limit",
                    expected=True), 503, "upstream_rate_limited"),
    (ExtractorError("No video found. Check if this post is accessible without being logged-in", expected=True),
     404, "video_not_found"),
    (ExtractorError("Video not available, status code 10204"), 404, "video_not_found"),
    (ExtractorError("Your IP address is blocked from accessing this post", expected=True), 422, "platform_blocked"),
    (ExtractorError("There is no video in this post", expected=True), 422, "not_a_video"),
    (GeoRestrictedError("Not in your country", countries=["US"]), 403, "access_denied"),
    (ExtractorError("Unable to extract secret-detail"), 502, "upstream_error"),
    (TypeError("secret-detail"), 502, "upstream_error"),
    (ExtractorError("x", cause=TransportError("secret-detail: timed out")), 504, "upstream_timeout"),
    (ExtractorError("x", cause=TransportError("secret-detail: reset")), 502, "upstream_error"),
])
def test_failures_are_mapped_and_never_leak(api, ytdlp, failure, status, code):
    ytdlp(failure)
    response = post(api, FB_URL)
    assert_failure(response, status, code, "facebook")
    for internal in ("secret-detail", "yt-dlp", "cookies", "Traceback"):
        assert internal not in response.text


@pytest.mark.parametrize("http,status,code", [
    (404, 404, "video_not_found"), (410, 404, "video_not_found"), (429, 503, "upstream_rate_limited"),
    (403, 403, "access_denied"), (500, 502, "upstream_error")])
def test_platform_http_errors(api, ytdlp, http, status, code):
    fail, reply = http_error(http)
    api.stub(reply)
    ytdlp(fail)
    assert_failure(post(api, FB_URL), status, code, "facebook")


@pytest.mark.parametrize("failure,status,code", [
    (socket.timeout("timed out"), 504, "upstream_timeout"), (ConnectionResetError("reset"), 502, "upstream_error")])
def test_network_failures(api, failure, status, code):
    def broken(_):
        raise failure
    api.stub(broken)
    assert_failure(post(api, FB_URL), status, code, "facebook")
    assert_failure(post(api, "https://fb.watch/abc/"), status, code, "facebook")


def test_tiktok_bot_check_is_reported_not_solved(api):
    """Runs yt-dlp's real TikTok extractor against a page like the challenge TikTok served on 2026-12-18."""
    api.stub(lambda req: (200, {}, b'<html>Please wait...<p id="cs" class="eyJ2Ijp7fX0"></p><p id="wci"></p></html>'))
    assert_failure(post(api, TT_URL), 422, "platform_blocked", "tiktok")
    assert len(api.calls) == 1


def test_ytdlp_still_has_the_method_that_is_switched_off():
    """If an update renames it, yt-dlp would start solving the challenge again. Then change PlainTikTokIE."""
    assert callable(TikTokIE._solve_challenge_and_set_cookies)


def test_instagram_reads_only_public_pages(api, monkeypatch):
    """Runs yt-dlp's real Instagram extractor. It must work without its undocumented API calls."""
    monkeypatch.setattr(InstagramIE, "_lsd_token", "x")
    api.stub(lambda req: (200, {}, b"<html></html>"))
    assert_failure(post(api, IG_URL), 404, "video_not_found", "instagram")
    assert [req.selector for req in api.calls] == ["/p/DAbc123"]


def test_results_are_cached_briefly_and_failures_are_not(api, ytdlp, monkeypatch):
    clock = [1000.0]
    api.stub(serve_media)
    ytdlp(video(stream("hd")))
    real = extractor.time.monotonic
    monkeypatch.setattr(extractor.time, "monotonic", lambda: real() + clock[0])
    first = post(api, FB_URL).json()
    assert post(api, FB_URL + "?utm=1").json() == first
    assert len(ytdlp.urls) == 1
    post(api, FB_URL, details=True)
    assert len(ytdlp.urls) == 2
    clock[0] += 121
    post(api, FB_URL)
    assert len(ytdlp.urls) == 3
    ytdlp(ExtractorError("No video found", expected=True))
    post(api, IG_URL), post(api, IG_URL)
    assert len(ytdlp.urls) == 5


def test_slow_extraction_times_out_and_frees_its_place(api, ytdlp, monkeypatch):
    release, stopped = threading.Event(), threading.Event()

    def slow(ie):
        release.wait(10)
        try:
            return ie._download_webpage("https://www.facebook.com/x", "1")
        finally:
            stopped.set()

    monkeypatch.setattr(extractor, "TIMEOUT_SECONDS", 0.2)
    ytdlp(slow)
    assert_failure(post(api, FB_URL), 504, "upstream_timeout", "facebook")
    service = api.app.state.extraction
    assert len(service._jobs) == 1  # still counted while the thread runs
    release.set()
    assert stopped.wait(5)
    service._pool.shutdown(wait=True)
    assert len(service._jobs) == 0 and api.calls == []  # it stopped before making a request


def test_full_queue_is_refused(api, ytdlp, monkeypatch):
    monkeypatch.setattr(extractor, "MAX_WAITING", -3)
    response = post(api, FB_URL)
    assert_failure(response, 503, "server_busy", "facebook")
    assert response.headers["retry-after"] == "5"


def test_region_blocks_are_not_worked_around(api, ytdlp):
    """By default yt-dlp would try again and claim to be in the allowed country."""
    ytdlp(GeoRestrictedError("Not in your country", countries=["US"]))
    assert_failure(post(api, FB_URL), 403, "access_denied", "facebook")
    assert len(ytdlp.urls) == 1


def test_ytdlp_does_not_download_format_samples(api, ytdlp):
    """By default yt-dlp would write a sample of such formats to a temporary file."""
    api.stub(serve_media)
    ytdlp(video(stream("hd", __needs_testing=True)))
    assert post(api, FB_URL).status_code == 200
    assert len(api.calls) == 1


def pin_file(name, **extra):
    return {"url": f"https://v1.pinimg.com/{name}", "width": 720, "height": 1280, "duration": 57700, **extra}


def pin_page(layout, pin, pin_id="664281013778109217"):
    """A pin page in one of the two layouts that Pinterest was seen serving on 2026-12-18."""
    image = '<meta property="og:image" content="https://i.pinimg.com/t.jpg"/>'
    props, replies = {"initialReduxState": {"pins": {}}}, [{"data": {"viewer": None}}]
    if layout == "props":
        props["initialReduxState"]["pins"] = {"999": {"title": "related"}, pin_id: pin}
    else:
        for found in ({"entityId": "999", "title": "related"}, pin and {"entityId": pin_id, **pin}):
            replies.append({"data": {"v3GetPinQueryv2": {"data": found or {"__typename": "PinNotFound"}}}})
    calls = "".join(f'<script>window.__PWS_RELAY_REGISTER_COMPLETED_REQUEST__("%7B%22", {json.dumps(r)});</script>'
                    for r in replies)
    return (f'<html>{image}{calls}<script id="__PWS_INITIAL_PROPS__" type="application/json">{json.dumps(props)}'
            "</script></html>").encode()


def serve_page(page, status=200):
    """Stub: the page for the platform's own host, and an MP4 for every media host."""
    return lambda req: (status, {}, page) if req.host.startswith("www.") else media(720, 1280)


PINS = {
    "props": {"title": " Origami ", "videos": {"video_list": {
        "V_720P": pin_file("hd.mp4"), "V_HLSV4": pin_file("x.m3u8")}}},
    "relay": {"title": "Origami", "videos": {"videoUrls": ["https://v1.pinimg.com/other.mp4"], "videoList": {
        "vHLSV4": pin_file("x.m3u8"), "v720P": {**pin_file("hd.mp4"), "__typename": "VideoDetail"}}}},
}
IDEA_PINS = {
    "props": {"title": "", "grid_title": "Origami", "videos": None, "story_pin_data": {"pages": [
        {"blocks": [{"text": "hi"}, {"video": {"video_list": {"V_720P": pin_file("hd.mp4")}}}]},
        {"blocks": [{"video": {"video_list": {"V_720P": pin_file("second.mp4")}}}]}]}},
    "relay": {"title": "", "gridTitle": "Origami", "videos": None, "storyPinData": {"pages": [
        {"blocks": [{"videoDataV2": {"videoListMobile": {"vHLSV3MOBILE": pin_file("x.m3u8")},
                                     "videoList720P": {"v720P": pin_file("hd.mp4")}}}]},
        {"blocks": [{"videoDataV2": {"videoList720P": {"v720P": pin_file("second.mp4")}}}]}]}},
}


@pytest.mark.parametrize("layout", ["props", "relay"])
@pytest.mark.parametrize("pins", [PINS, IDEA_PINS])
def test_pinterest_reads_both_page_layouts(api, pins, layout):
    api.stub(serve_page(pin_page(layout, pins[layout])))
    body = post(api, PIN_URL, details=True).json()
    assert names(body) == ["hd.mp4"], body
    assert (body["video_title"], body["duration"], body["thumbnail"]) == ("Origami", 57.7, "https://i.pinimg.com/t.jpg")
    assert body["available_formats"][0]["format_id"] == "v720p"
    # The public page and the file, but not the internal endpoint that yt-dlp uses.
    assert [req.selector for req in api.calls] == ["/pin/664281013778109217/", "/hd.mp4"]


@pytest.mark.parametrize("layout", ["props", "relay"])
@pytest.mark.parametrize("pin,status,code", [
    (None, 404, "video_not_found"),
    ({"title": "Photo", "videos": None, "embed": None}, 422, "not_a_video"),
    ({"title": "Film", "embed": {"src": "http://player.vimeo.com/video/1"}}, 422, "download_unavailable"),
    ({"title": "Live", "videos": {"videoList": {"vHLSV4": pin_file("x.m3u8")}}}, 422, "download_unavailable"),
])
def test_pinterest_failures(api, layout, pin, status, code):
    api.stub(serve_page(pin_page(layout, pin)))
    assert_failure(post(api, PIN_URL), status, code, "pinterest")
    assert len(api.calls) == (MAX_PIN_PAGE_LOADS if "videos" in (pin or {}) and pin["videos"] else 1)


def test_pinterest_loads_the_page_again_when_the_file_link_is_missing(api):
    """Seen for idea pins on 2026-12-18. The MP4 entry is there, but has no URL."""
    incomplete = {"title": "Origami", "storyPinData": {"pages": [{"blocks": [{"videoDataV2": {
        "videoList720P": {"v720P": {"duration": 14900}}, "videoList": {"vHLSV3MOBILE": pin_file("x.m3u8")}}}]}]}}
    pages = iter([pin_page("relay", incomplete), pin_page("relay", incomplete), pin_page("props", IDEA_PINS["props"])])
    api.stub(lambda req: (200, {"Set-Cookie": "_pinterest_sess=1; Path=/"}, next(pages))
             if req.host.startswith("www.") else media(720, 1280))
    assert names(post(api, PIN_URL).json()) == ["hd.mp4"]
    assert not any(req.has_header("Cookie") for req in api.calls)
    assert [req.selector for req in api.calls] == ["/pin/664281013778109217/"] * 3 + ["/hd.mp4"]


def test_linkedin_reads_the_public_post(api):
    """Runs yt-dlp's real LinkedIn extractor on a page like the ones LinkedIn served on 2026-12-18."""
    sources = json.dumps([{"src": f"https://dms.licdn.com/{n}.mp4", "type": "video/mp4", "data-bitrate": 9}
                          for n in ("sd", "hd")]).replace('"', "&quot;")
    api.stub(lambda req: (200, {}, f"""<html><meta property="og:title" content="Hello | Jo Doe">
        <meta property="og:image" content="https://media.licdn.com/t.jpg"><video data-sources="{sources}">""".encode())
             if req.host == "www.linkedin.com" else serve_media(req))
    for url in (LI_URL, "https://www.linkedin.com/feed/update/urn:li:ugcPost:6850898786781339649"):
        body = post(api, url).json()
        assert names(body) == ["hd.mp4", "sd.mp4"], body
        assert (body["video_title"], body["thumbnail"]) == ("Hello | Jo Doe", "https://media.licdn.com/t.jpg")


@pytest.mark.parametrize("reply,status,code", [
    ((200, {}, b"<html><title>Only text</title></html>"), 422, "not_a_video"),
    ((302, {"Location": "/signup/cold-join?session_redirect=x"}, b""), 404, "video_not_found"),
    ((302, {"Location": "https://www.linkedin.com/authwall?trk=x"}, b""), 404, "video_not_found"),
    ((404, {}, b""), 404, "video_not_found"),
    ((999, {}, b""), 422, "platform_blocked"),
    ((429, {}, b""), 503, "upstream_rate_limited"),
])
def test_linkedin_failures(api, reply, status, code):
    api.stub(lambda req: reply if "/feed/" in req.selector or "/posts/" in req.selector else (200, {}, b"Sign up"))
    assert_failure(post(api, LI_URL), status, code, "linkedin")
