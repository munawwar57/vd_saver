"""Checks against a running server and the real platforms. Nothing is stubbed.

Set BASE_URL and API_KEY, plus LIVE_FACEBOOK_URL, LIVE_INSTAGRAM_URL or LIVE_THREADS_URL for each
platform whose credentials the server has. A platform counts as working only when its test passes.
"""

import os

import httpx
import pytest

BASE_URL = os.getenv("BASE_URL", "").rstrip("/")
pytestmark = pytest.mark.skipif(not BASE_URL, reason="BASE_URL is not set")


def call(url):
    return httpx.post(f"{BASE_URL}/api/v1/extract", json={"url": url},
                      headers={"X-API-Key": os.environ["API_KEY"]}, timeout=40)


def test_health():
    response = httpx.get(f"{BASE_URL}/health", timeout=40)
    assert (response.status_code, response.json()) == (200, {"status": "ok"})


def test_requires_key():
    assert httpx.post(f"{BASE_URL}/api/v1/extract", json={"url": "x"}, timeout=40).status_code == 401


@pytest.mark.parametrize("platform", ["facebook", "instagram", "threads"])
def test_real_extraction_and_download(platform):
    url = os.getenv(f"LIVE_{platform.upper()}_URL")
    if not url:
        pytest.skip(f"LIVE_{platform.upper()}_URL is not set")
    body = call(url).json()
    assert body["success"] is True and body["platform"] == platform, body
    with httpx.stream("GET", body["download_url"], timeout=40) as video:
        assert video.status_code == 200
        assert next(video.iter_bytes())[4:8] == b"ftyp"
