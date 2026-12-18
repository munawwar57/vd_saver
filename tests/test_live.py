"""Checks against a running server and the real platforms. Nothing is stubbed.

Set BASE_URL and API_KEY. The sample posts are public ones from yt-dlp's own test list. Replace them with
LIVE_<PLATFORM>_URL, for example LIVE_LINKEDIN_URL, and set LIVE_SHARE_URL or LIVE_THREADS_URL to test those too.
A platform counts as working only when its test passes here.
"""

import os

import httpx
import pytest

BASE_URL = os.getenv("BASE_URL", "").rstrip("/")
pytestmark = pytest.mark.skipif(not BASE_URL, reason="BASE_URL is not set")

SAMPLES = {
    "facebook": ["https://www.facebook.com/reel/1195289147628387",
                 "https://www.facebook.com/cnn/videos/10155529876156509/",
                 "https://www.facebook.com/video.php?v=274175099429670"],
    "instagram": ["https://www.instagram.com/reel/Chunk8-jurw/",
                  "https://instagram.com/p/aye83DjauH/",
                  "https://www.instagram.com/p/BQ0eAlwhDrw/?img_index=2"],
    "linkedin": ["https://www.linkedin.com/posts/the-mathworks_2_what-is-mathworks-cloud-center-activity-7151241570371948544-4Gu7",
                 "https://www.linkedin.com/feed/update/urn:li:activity:7016901149999955968/",
                 "https://www.linkedin.com/embed/feed/update/urn:li:ugcPost:6850898786781339649"],
    "pinterest": ["https://www.pinterest.com/pin/664281013778109217/",
                  "https://co.pinterest.com/pin/1084663891475263837/",
                  "https://www.pinterest.co.uk/pin/a-slug--2885187256207927/"],
}
for name in SAMPLES:
    if own := os.getenv(f"LIVE_{name.upper()}_URL"):
        SAMPLES[name] = [own]
CASES = [(name, url) for name, urls in SAMPLES.items() for url in urls]


def call(url):
    return httpx.post(f"{BASE_URL}/api/v1/extract", json={"url": url},
                      headers={"X-API-Key": os.environ["API_KEY"]}, timeout=40)


def check_download(url, platform=None):
    body = call(url).json()
    assert body["success"] is True and platform in (None, body["platform"]), body
    assert body["download_url"] == body["available_formats"][0]["url"]
    # A plain client, like the Android app: no cookies and no special headers.
    video = httpx.get(body["download_url"], timeout=60)
    assert video.status_code == 200 and video.content[4:8] == b"ftyp"
    assert len(video.content) == body["available_formats"][0]["size_bytes"]


def test_health():
    response = httpx.get(f"{BASE_URL}/health", timeout=40)
    assert (response.status_code, response.json()) == (200, {"status": "ok"})


def test_requires_key():
    assert httpx.post(f"{BASE_URL}/api/v1/extract", json={"url": "x"}, timeout=40).status_code == 401


@pytest.mark.parametrize("platform,url", CASES)
def test_real_extraction_and_download(platform, url):
    check_download(url, platform)


@pytest.mark.parametrize("name", ["LIVE_SHARE_URL", "LIVE_THREADS_URL"])
def test_optional_links(name):
    if not (url := os.getenv(name)):
        pytest.skip(f"{name} is not set")
    check_download(url)


def test_tiktok_works_or_says_why():
    """On 2026-12-18 TikTok answered every request with a bot check. If this test is skipped, it still does."""
    body = call("https://www.tiktok.com/@scout2015/video/6718335390845095173").json()
    if not body["success"]:
        assert body["error"]["code"] == "platform_blocked", body
        pytest.skip("TikTok asks for a bot check, so TikTok is not working")


@pytest.mark.parametrize("url,code", [
    ("https://www.facebook.com/reel/1388064706077874", "login_required"),  # age-restricted
    ("https://www.facebook.com/reel/1", "invalid_url"),
    ("https://www.facebook.com/reel/99999999999999999", "video_not_found"),
    ("https://www.instagram.com/reel/AAAAAAAAAAA/", "video_not_found"),
    ("https://www.linkedin.com/posts/x_y-activity-7151241570371948999-abcd", "video_not_found"),
    ("https://www.pinterest.com/pin/99999999999999999/", "video_not_found"),
    ("https://www.pinterest.com/pin/441282463481903715/", "download_unavailable"),  # embeds a Vimeo video
])
def test_real_failures(url, code):
    body = call(url).json()
    assert body["success"] is False and body["error"]["code"] == code, body
