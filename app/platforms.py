"""Video lookup through the platforms' official APIs only.

No page scraping, cookies, logins or private endpoints. If the official API does not return
a video file, the caller gets an explicit error instead of a download URL.
"""

import os
from urllib.parse import urlsplit

import httpx

from .errors import ApiError
from .urls import VideoRef, check_public_host, parse, resolve

FACEBOOK_API = "https://graph.facebook.com/v27.0"
THREADS_API = "https://graph.threads.net/v1.0"
MEDIA_HOSTS = (".fbcdn.net", ".cdninstagram.com")
MEDIA_FIELDS = "shortcode,media_type,media_url,thumbnail_url"
MAX_PAGES = 5
PROBE_BYTES = 256 * 1024


def _token(platform: str, *names: str) -> list[str]:
    values = [os.getenv(name, "").strip() for name in names]
    if not all(values):
        raise ApiError(503, "platform_not_configured",
                       f"Official {platform.title()} API access is not configured on this server.", platform=platform)
    return values


async def _graph(client: httpx.AsyncClient, platform: str, url: str, token: str, **params) -> dict:
    response = await client.get(url, params=params, headers={"Authorization": f"Bearer {token}"})
    try:
        data = response.json()
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise ApiError(502, "upstream_error", "The platform returned an unexpected response.", platform=platform)
    error = data.get("error")
    if response.is_success and not error:
        return data

    code = error.get("code") if isinstance(error, dict) else None
    if code in (102, 104, 190):
        raise ApiError(503, "platform_not_configured",
                       "The server's platform access token is invalid or expired.", platform=platform)
    if code in (4, 17, 32, 613):
        raise ApiError(503, "upstream_rate_limited",
                       "The platform's API limit was reached. Try again later.", platform=platform)
    if code == 10 or (isinstance(code, int) and 200 <= code <= 299):
        raise ApiError(403, "access_denied",
                       "The platform does not authorize this server to read this video.", platform=platform)
    if code in (24, 100, 110, 803) or response.status_code == 404:
        raise ApiError(404, "video_not_found",
                       "The video does not exist, is private, or is not available through the official API.",
                       platform=platform)
    raise ApiError(502, "upstream_error", "The platform's API returned an error.", platform=platform)


def _dimensions(data: bytes) -> tuple[int, int] | None:
    """Read the video size from the MP4 track header, if it is within the probed bytes."""
    pos = data.find(b"tkhd")
    while pos != -1:
        start = pos + (92 if data[pos + 4:pos + 5] == b"\x01" else 80)
        size = data[start:start + 8]
        if len(size) == 8:
            width, height = int.from_bytes(size[:2], "big"), int.from_bytes(size[4:6], "big")
            if width and height:
                return width, height
        pos = data.find(b"tkhd", pos + 4)
    return None


async def probe_mp4(client: httpx.AsyncClient, url: str) -> dict | None:
    """Confirm that the URL really serves an MP4 and describe it. None if it does not."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    if parts.scheme != "https" or not host.endswith(MEDIA_HOSTS):
        return None
    await check_public_host(host)
    data = b""
    async with client.stream("GET", url, headers={"Range": f"bytes=0-{PROBE_BYTES - 1}"}) as response:
        if response.status_code not in (200, 206):
            return None
        async for chunk in response.aiter_bytes():
            data += chunk
            if len(data) >= PROBE_BYTES:
                break
    if data[4:8] != b"ftyp":
        return None
    total = (response.headers.get("content-range", "").rpartition("/")[2] if response.status_code == 206
             else response.headers.get("content-length", ""))
    width, height = _dimensions(data) or (None, None)
    return {
        "quality": f"{min(width, height)}p" if width else None,
        "width": width,
        "height": height,
        "format": "mp4",
        "size_bytes": int(total) if total.isdigit() else None,
        "url": url,
    }


async def _result(client, platform, title, thumbnail, sources: list[str | None]) -> dict:
    title = (title or "").strip() or None
    formats = [found for url in sources if url and (found := await probe_mp4(client, url))]
    if not formats:
        raise ApiError(422, "download_unavailable",
                       "The platform's official API does not provide a downloadable file for this video.",
                       platform=platform, title=title, thumbnail=thumbnail)
    formats.sort(key=lambda f: f["height"] or 0, reverse=True)
    return {"platform": platform, "video_title": title, "thumbnail": thumbnail,
            "available_formats": formats, "download_url": formats[0]["url"]}


async def _facebook(client: httpx.AsyncClient, ref: VideoRef) -> dict:
    (token,) = _token("facebook", "FACEBOOK_ACCESS_TOKEN")
    video = await _graph(client, "facebook", f"{FACEBOOK_API}/{ref.id}", token,
                         fields="name,description,picture,source")
    return await _result(client, "facebook", video.get("name") or video.get("description"),
                         video.get("picture"), [video.get("source")])


async def _post_result(client, platform: str, ref: VideoRef, text_field: str, fetch_page) -> dict:
    """Find a post by shortcode in an official, paginated media list."""
    cursor = None
    for _ in range(MAX_PAGES):
        page = await fetch_page(cursor)
        for post in page.get("data", []):
            if post.get("shortcode") != ref.id:
                continue
            if post.get("media_type") != "VIDEO":
                raise ApiError(422, "not_a_video", "This post is not a single video.", platform=platform)
            return await _result(client, platform, post.get(text_field), post.get("thumbnail_url"),
                                 [post.get("media_url")])
        cursor = page.get("paging", {}).get("cursors", {}).get("after")
        if not cursor:
            break
    raise ApiError(404, "video_not_found",
                   "The post was not found among the posts the official API lets this server read.", platform=platform)


async def _instagram(client: httpx.AsyncClient, ref: VideoRef) -> dict:
    token, user_id = _token("instagram", "INSTAGRAM_ACCESS_TOKEN", "INSTAGRAM_USER_ID")
    fields = f"{MEDIA_FIELDS},caption"

    async def fetch_page(cursor):
        if not ref.username:  # the URL names no account, so only the connected account can be searched
            return await _graph(client, "instagram", f"{FACEBOOK_API}/{user_id}/media", token,
                                fields=fields, limit=50, **({"after": cursor} if cursor else {}))
        after = f".after({cursor})" if cursor else ""
        data = await _graph(
            client, "instagram", f"{FACEBOOK_API}/{user_id}", token,
            fields=f"business_discovery.username({ref.username}){{media.limit(50){after}{{{fields}}}}}")
        return data.get("business_discovery", {}).get("media", {})

    return await _post_result(client, "instagram", ref, "caption", fetch_page)


async def _threads(client: httpx.AsyncClient, ref: VideoRef) -> dict:
    (token,) = _token("threads", "THREADS_ACCESS_TOKEN")
    me = await _graph(client, "threads", f"{THREADS_API}/me", token, fields="username")
    own = not ref.username or ref.username.lower() == str(me.get("username", "")).lower()
    url = f"{THREADS_API}/me/threads" if own else f"{THREADS_API}/profile_posts"
    target = {} if own else {"username": ref.username}

    async def fetch_page(cursor):
        return await _graph(client, "threads", url, token, fields=f"{MEDIA_FIELDS},text", limit=100,
                            **target, **({"after": cursor} if cursor else {}))

    return await _post_result(client, "threads", ref, "text", fetch_page)


async def _tiktok(client: httpx.AsyncClient, ref: VideoRef) -> dict:
    raise ApiError(422, "download_unavailable",
                   "TikTok's official APIs do not provide downloadable video files.", platform="tiktok")


EXTRACTORS = {"facebook": _facebook, "instagram": _instagram, "threads": _threads, "tiktok": _tiktok}


async def extract(client: httpx.AsyncClient, url: str) -> dict:
    platform = parse(url).platform
    try:
        return await EXTRACTORS[platform](client, await resolve(client, url))
    except httpx.TimeoutException:
        raise ApiError(504, "upstream_timeout", "The platform took too long to respond.",
                       platform=platform) from None
    except (httpx.HTTPError, httpx.InvalidURL):
        raise ApiError(502, "upstream_error", "The platform could not be reached.", platform=platform) from None
