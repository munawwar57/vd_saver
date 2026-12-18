"""Checks submitted URLs, turns them into one canonical form, and resolves share links.

The host must be on the exact allowlist. For the path, yt-dlp's own patterns decide what is supported, so a
URL form that yt-dlp understands is not turned away here.
"""

import re
from dataclasses import dataclass
from urllib.parse import parse_qs, unquote, urlencode, urljoin, urlsplit

from yt_dlp.extractor.facebook import FacebookIE

from ..core.network import GuardedSession
from ..errors import ApiError
from .platform_detector import PLATFORMS, Platform, detect

MAX_SHARE_HOPS = 4

_SHARE = re.compile(r"^/share/(?:[a-z]+/)?[A-Za-z0-9_-]+/?$")
_SHORT = re.compile(r"^/[A-Za-z0-9_-]+/?$")
_FB_REEL = re.compile(r"^/reels?/(\d{5,25})/?$")
_IG_POST = re.compile(r"^/(?:[^/]+/)?(?:p|reels?(?!/audio/)|tv)/([A-Za-z0-9_-]{5,64})(?:/|$)")
_TT_SHORT = re.compile(r"^/t/[A-Za-z0-9_-]+/?$")
_TT_VIDEO = re.compile(r"^/(?:(?:@[^/]*|share)/video|v|embed(?:/v\d+)?|player/v1)/(\d{5,25})(?:\.html)?/?$")
_TH_POST = re.compile(r"^/(?:@[A-Za-z0-9._]{1,30}/post|t)/[A-Za-z0-9_-]{5,64}(?=/|$)")
_LI_POST = re.compile(r"^/posts/[^/]+-\d{10,25}-\w{4}/?$")
_LI_URN = re.compile(r"^/(?:embed/)?feed/update/(urn:li:(?:activity|ugcPost|share):\d{10,25})/?$")
_LI_SHORT = re.compile(r"^/(?:p/)?[A-Za-z0-9_-]+/?$")
_PIN = re.compile(r"^/pin/(?:[^/]+--)?(\d{5,25})(?:/|$)")
_PIN_SHORT = re.compile(r"^/url_shortener/[A-Za-z0-9_-]+/redirect/?$")


@dataclass(frozen=True)
class VideoUrl:
    platform: Platform
    url: str  # canonical https URL without tracking parameters
    is_share_link: bool = False  # has to be resolved before it names a video
    item: int | None = None  # 1-based position inside an Instagram carousel


def parse(url: str) -> VideoUrl:
    """Validate a submitted URL without any network access."""
    if re.search(r"[\s\x00-\x1f\x7f\\]", url):
        raise ApiError(400, "invalid_url", "The URL contains invalid characters.")
    try:
        parts = urlsplit(url)
        host, port = (parts.hostname or "").rstrip("."), parts.port
    except ValueError:
        raise ApiError(400, "invalid_url", "The URL is malformed.") from None
    if parts.scheme not in ("http", "https") or not host:
        raise ApiError(400, "invalid_url", "Provide a full http(s) video URL.")
    if "@" in parts.netloc or port not in (None, 80, 443):
        raise ApiError(400, "invalid_url", "URLs with credentials or custom ports are not accepted.")

    platform = detect(host)
    if not platform:
        names = [platform.label for platform in PLATFORMS]
        raise ApiError(422, "unsupported_platform",
                       f"Only {', '.join(names[:-1])} and {names[-1]} URLs are supported.")
    video = _CANONICAL[platform.name](platform, host, parts.path, parse_qs(parts.query))
    if not video:
        raise ApiError(400, "invalid_url", "This link does not point to a single video post.", platform=platform.name)
    return video


def _facebook(platform: Platform, host: str, path: str, query: dict[str, list[str]]) -> VideoUrl | None:
    if host.endswith("fb.watch"):
        return VideoUrl(platform, f"https://fb.watch{path}", is_share_link=True) if _SHORT.match(path) else None
    if _SHARE.match(path):
        return VideoUrl(platform, f"https://www.facebook.com{path}", is_share_link=True)
    if match := _FB_REEL.match(path):
        return VideoUrl(platform, f"https://www.facebook.com/reel/{match[1]}")
    kept = {name: query[name][0] for name in ("v", "video_id", "story_fbid", "id") if name in query}
    url = f"https://www.facebook.com{path}" + (f"?{urlencode(kept)}" if kept else "")
    return VideoUrl(platform, url) if FacebookIE.suitable(url) else None


def _instagram(platform: Platform, host: str, path: str, query: dict[str, list[str]]) -> VideoUrl | None:
    if _SHARE.match(path):
        return VideoUrl(platform, f"https://www.instagram.com{path}", is_share_link=True)
    if match := _IG_POST.match(path):
        item = query.get("img_index", [""])[0]
        return VideoUrl(platform, f"https://www.instagram.com/p/{match[1]}/",
                        item=int(item) if re.fullmatch(r"[1-9][0-9]?", item) else None)
    return None


def _tiktok(platform: Platform, host: str, path: str, query: dict[str, list[str]]) -> VideoUrl | None:
    if _TT_SHORT.match(path) or (host.startswith(("vm.", "vt.")) and _SHORT.match(path)):
        return VideoUrl(platform, f"https://{host}{path}", is_share_link=True)
    if match := _TT_VIDEO.match(path):
        return VideoUrl(platform, f"https://www.tiktok.com/@/video/{match[1]}")
    return None


def _threads(platform: Platform, host: str, path: str, query: dict[str, list[str]]) -> VideoUrl | None:
    if _SHARE.match(path):
        return VideoUrl(platform, f"https://www.threads.com{path}", is_share_link=True)
    if match := _TH_POST.match(path):
        return VideoUrl(platform, f"https://www.threads.com{match[0]}")
    return None


def _linkedin(platform: Platform, host: str, path: str, query: dict[str, list[str]]) -> VideoUrl | None:
    if host == "lnkd.in":
        return VideoUrl(platform, f"https://lnkd.in{path}", is_share_link=True) if _LI_SHORT.match(path) else None
    if match := _LI_URN.match(unquote(path)):
        return VideoUrl(platform, f"https://www.linkedin.com/feed/update/{match[1]}")
    return VideoUrl(platform, f"https://www.linkedin.com{path}") if _LI_POST.match(path) else None


def _pinterest(platform: Platform, host: str, path: str, query: dict[str, list[str]]) -> VideoUrl | None:
    if short := {"pin.it": _SHORT, "api.pinterest.com": _PIN_SHORT}.get(host):
        return VideoUrl(platform, f"https://{host}{path}", is_share_link=True) if short.match(path) else None
    match = _PIN.match(path)
    return VideoUrl(platform, f"https://www.pinterest.com/pin/{match[1]}/") if match else None


_CANONICAL = {"facebook": _facebook, "instagram": _instagram, "tiktok": _tiktok, "threads": _threads,
              "linkedin": _linkedin, "pinterest": _pinterest}


def resolve(session: GuardedSession, video: VideoUrl) -> VideoUrl:
    """Follow a share link to its video. Every hop must be a valid link of the same platform."""
    for _ in range(MAX_SHARE_HOPS):
        location = session.redirect_target(video.url)
        if not location:
            break
        try:
            target = parse(urljoin(video.url, location))
        except (ApiError, ValueError):
            break
        if target.platform != video.platform:
            break
        if not target.is_share_link:
            return target
        video = target
    raise ApiError(422, "unresolved_link", "This share link could not be resolved. Use the full video URL.",
                   platform=video.platform.name)
