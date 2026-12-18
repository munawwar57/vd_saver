"""Optional Threads lookup through Meta's official API.

yt-dlp cannot read Threads, and Threads' robots.txt forbids automated collection without written permission,
so this service has no Threads page scraper. A server that has its own Threads token can still look up the posts
that Meta lets the token read. Without a token, Threads links get a clear error.
"""

import json
import re
from urllib.parse import urlencode

from yt_dlp.networking.exceptions import HTTPError

from ..core.network import GuardedSession
from ..errors import ApiError
from .url_validator import VideoUrl
from .ytdlp_engine import Stream, VideoInfo

THREADS_API = "https://graph.threads.net/v1.0"
MAX_PAGES = 5


def lookup(session: GuardedSession, video: VideoUrl, token: str) -> VideoInfo:
    """Find a post by its shortcode in the official, paginated post list of its author."""
    username, shortcode = re.search(r"/(?:@([^/]+)/post|t)/([^/]+)$", video.url).groups()
    me = _get(session, token, "me", fields="username").get("username", "")
    own = not username or username.lower() == str(me).lower()
    edge, target = ("me/threads", {}) if own else ("profile_posts", {"username": username})

    cursor = {}
    for _ in range(MAX_PAGES):
        page = _get(session, token, edge, fields="shortcode,media_type,media_url,thumbnail_url,text", limit=100,
                    **target, **cursor)
        for post in page.get("data", []):
            if post.get("shortcode") != shortcode:
                continue
            if post.get("media_type") != "VIDEO":
                raise ApiError(422, "not_a_video", "This post is not a single video.", platform="threads")
            streams = [Stream("official", post["media_url"])] if post.get("media_url") else []
            return VideoInfo((post.get("text") or "").strip() or None, post.get("thumbnail_url"), streams=streams)
        after = page.get("paging", {}).get("cursors", {}).get("after")
        if not after:
            break
        cursor = {"after": after}
    raise ApiError(404, "video_not_found",
                   "The post was not found among the posts the official API lets this server read.", platform="threads")


def _get(session: GuardedSession, token: str, edge: str, **params) -> dict:
    try:
        with session.fetch(f"{THREADS_API}/{edge}?{urlencode(params)}",
                           {"Authorization": f"Bearer {token}"}) as response:
            data = _json(response.read())
    except HTTPError as error:
        data = _json(error.response.read())
        if "error" not in data:
            raise
    if not data.get("error"):
        return data

    code = data["error"].get("code") if isinstance(data["error"], dict) else None
    if code in (102, 104, 190):
        raise ApiError(503, "platform_not_configured",
                       "The server's platform access token is invalid or expired.", platform="threads")
    if code in (4, 17, 32, 613):
        raise ApiError(503, "upstream_rate_limited",
                       "The platform's API limit was reached. Try again later.", platform="threads")
    if code == 10 or (isinstance(code, int) and 200 <= code <= 299):
        raise ApiError(403, "access_denied",
                       "The platform does not authorize this server to read this video.", platform="threads")
    if code in (24, 100, 110, 803):
        raise ApiError(404, "video_not_found",
                       "The video does not exist, is private, or is not available through the official API.",
                       platform="threads")
    raise ApiError(502, "upstream_error", "The platform's API returned an error.", platform="threads")


def _json(body: bytes) -> dict:
    try:
        data = json.loads(body)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise ApiError(502, "upstream_error", "The platform returned an unexpected response.", platform="threads")
    return data
