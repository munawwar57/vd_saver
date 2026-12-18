"""URL validation, platform recognition and share-link resolution.

Only exact, allow-listed platform hosts are ever contacted, which is the main SSRF defence.
"""

import asyncio
import ipaddress
import re
import socket
from dataclasses import dataclass
from urllib.parse import parse_qs, urljoin, urlsplit

import httpx

from .errors import ApiError

HOSTS = {
    "facebook": {"facebook.com", "www.facebook.com", "m.facebook.com", "web.facebook.com",
                 "mbasic.facebook.com", "fb.com", "www.fb.com", "fb.watch", "www.fb.watch"},
    "instagram": {"instagram.com", "www.instagram.com", "m.instagram.com"},
    "tiktok": {"tiktok.com", "www.tiktok.com", "m.tiktok.com", "vm.tiktok.com", "vt.tiktok.com"},
    "threads": {"threads.net", "www.threads.net", "threads.com", "www.threads.com"},
}
PLATFORM_BY_HOST = {host: platform for platform, hosts in HOSTS.items() for host in hosts}
MAX_REDIRECTS = 4

_FB_ID = re.compile(r"^/(?:(?:[^/]+/)*videos/(?:[^/]+/)*|reels?/)(\d{5,25})/?$")
_IG_POST = re.compile(r"^/(?:([A-Za-z0-9._]{1,30})/)?(?:p|reels?|tv)/([A-Za-z0-9_-]{5,64})/?$")
_TT_VIDEO = re.compile(r"^/(?:@[^/]*/video|v|embed(?:/v2)?|player/v1)/(\d{5,25})(?:\.html)?/?$")
_TH_POST = re.compile(r"^/(?:@([A-Za-z0-9._]{1,30})/post|t)/([A-Za-z0-9_-]{5,64})/?$")
_SHARE = re.compile(r"^/share/(?:[a-z]+/)?[A-Za-z0-9_-]+/?$")
_SHORT = re.compile(r"^/[A-Za-z0-9_-]+/?$")
_TT_SHORT = re.compile(r"^/t/[A-Za-z0-9_-]+/?$")


@dataclass(frozen=True)
class VideoRef:
    platform: str
    id: str | None  # None means a share link that has to be resolved first
    username: str | None = None


def parse(url: str) -> VideoRef:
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

    platform = PLATFORM_BY_HOST.get(host)
    if not platform:
        raise ApiError(422, "unsupported_platform",
                       "Only Facebook, Instagram, TikTok and Threads URLs are supported.")

    path, ref = parts.path, None
    if platform == "facebook":
        if host.endswith("fb.watch"):
            ref = VideoRef(platform, None) if _SHORT.match(path) else None
        elif _SHARE.match(path):
            ref = VideoRef(platform, None)
        elif match := _FB_ID.match(path):
            ref = VideoRef(platform, match[1])
        elif path.rstrip("/") in ("/watch", "/video.php", "/watch/live"):
            video_id = parse_qs(parts.query).get("v", [""])[0]
            ref = VideoRef(platform, video_id) if re.fullmatch(r"[0-9]{5,25}", video_id) else None
    elif platform == "instagram":
        if _SHARE.match(path):
            ref = VideoRef(platform, None)
        elif match := _IG_POST.match(path):
            ref = VideoRef(platform, match[2], match[1])
    elif platform == "tiktok":
        if match := _TT_VIDEO.match(path):
            ref = VideoRef(platform, match[1])
        elif _TT_SHORT.match(path) or (host[:3] in ("vm.", "vt.") and _SHORT.match(path)):
            ref = VideoRef(platform, None)
    elif _SHARE.match(path):
        ref = VideoRef(platform, None)
    elif match := _TH_POST.match(path):
        ref = VideoRef(platform, match[2], match[1])

    if not ref:
        raise ApiError(400, "invalid_url", "This link does not point to a single video post.", platform=platform)
    return ref


async def check_public_host(host: str) -> None:
    """Refuse hosts that resolve to private, loopback or otherwise non-public addresses."""
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except OSError:
        raise ApiError(502, "upstream_error", "The platform host could not be resolved.") from None
    if not infos or any(not ipaddress.ip_address(info[4][0]).is_global for info in infos):
        raise ApiError(502, "upstream_error", "The platform host resolved to a blocked address.")


async def resolve(client: httpx.AsyncClient, url: str) -> VideoRef:
    """Parse a URL, following share-link redirects within the same platform only."""
    ref = parse(url)
    platform = ref.platform
    if platform == "tiktok":  # nothing downstream needs the ID, so never contact TikTok
        return ref
    unresolved = ApiError(422, "unresolved_link",
                          "This share link could not be resolved. Use the full video URL.", platform=platform)
    for _ in range(MAX_REDIRECTS):
        if ref.id:
            return ref
        parts = urlsplit(url)
        await check_public_host(parts.hostname)
        async with client.stream("GET", parts._replace(scheme="https", netloc=parts.hostname).geturl()) as response:
            location = response.headers.get("location")
        if not response.is_redirect or not location:
            raise unresolved
        url = urljoin(url, location)
        try:
            ref = parse(url)
        except ApiError:
            raise unresolved from None
        if ref.platform != platform:
            raise unresolved
    raise unresolved
