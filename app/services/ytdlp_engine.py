"""Reads a public post with yt-dlp and turns the result, or the failure, into this service's own terms."""

import logging
import re
from dataclasses import dataclass, field

from yt_dlp.extractor.facebook import FacebookIE, FacebookReelIE
from yt_dlp.extractor.instagram import InstagramIE
from yt_dlp.networking.exceptions import HTTPError, TransportError
from yt_dlp.utils import DownloadError, ExtractorError, GeoRestrictedError, YoutubeDLError

from ..core.network import BlockedDestination, DeadlineExceeded, GuardedSession, redact
from ..errors import ApiError
from .platform_detector import Platform
from .public_pages import BotCheck, LinkedInPostIE, PinPageIE, PlainTikTokIE
from .url_validator import VideoUrl

log = logging.getLogger("vd_saver")


@dataclass(frozen=True)
class Stream:
    """One media file of a video. Video-only and audio-only files are separate streams."""

    format_id: str
    url: str
    ext: str = "mp4"
    has_video: bool = True
    has_audio: bool = True
    width: int | None = None
    height: int | None = None


@dataclass(frozen=True)
class VideoInfo:
    title: str | None
    thumbnail: str | None
    duration: float | None = None
    streams: list[Stream] = field(default_factory=list)


EXTRACTORS = (FacebookIE, FacebookReelIE, InstagramIE, PlainTikTokIE, LinkedInPostIE, PinPageIE)


def lookup(session: GuardedSession, video: VideoUrl) -> VideoInfo:
    """Extract metadata and streams. Nothing is downloaded."""
    for extractor in EXTRACTORS:
        session.add_info_extractor(extractor())
    try:
        post = session.extract_info(video.url, download=False)
    except YoutubeDLError:
        raise
    except Exception as exc:  # an extractor bug, usually because the platform changed its page
        raise ExtractorError(f"yt-dlp failed with {exc!r}") from exc
    found = _pick_video(post or {}, video.item)
    if not found:
        raise ApiError(422, "not_a_video", "This post does not contain a video.", platform=video.platform.name)

    thumbnail = found.get("thumbnail")
    return VideoInfo(
        title=_title(found, video.platform),
        thumbnail=thumbnail if thumbnail and session.guard.is_media_url(thumbnail) else None,
        duration=found.get("duration"),
        streams=[
            Stream(format_id=str(f["format_id"]), url=f["url"], ext=f["ext"], width=f.get("width"),
                   height=f.get("height"), has_video=f.get("vcodec") != "none", has_audio=f.get("acodec") != "none")
            for f in found["formats"]
            # Playlists such as HLS are not files that a client can save.
            if f.get("url") and f.get("protocol") == "https" and f.get("ext") in ("mp4", "m4a")
        ])


def _pick_video(post: dict, item: int | None) -> dict | None:
    """The video itself. For a post with several items: the linked one, otherwise the first video."""
    if post.get("_type") != "playlist":
        return post if post.get("formats") else None
    entries = list(post.get("entries") or [])
    linked = entries[item - 1:item] if item else []
    return next((e for e in [*linked, *entries] if e and e.get("formats")), None)


def _title(found: dict, platform: Platform) -> str | None:
    title = (found.get("title") or "").strip()
    description = (found.get("description") or "").strip()
    if platform.name == "instagram":  # yt-dlp's title is only "Video by <user>"
        title = description or title
    elif platform.name == "facebook" and re.match(r"[\d.,]+[KMB]? (?:views|reactions|shares|comments)\b.* \| ", title):
        title = description or title.split(" | ", 1)[1]  # drop "9.9K views · 339 reactions | "
    elif platform.name == "linkedin":
        title = re.sub(r" \| [\d,]+ comments?$", "", title)
    return title or None


# Parts of yt-dlp's messages, checked in this order. yt-dlp has no error codes for these cases.
_MESSAGES = (
    (("no video in this post", "no video formats found"),
     (422, "not_a_video", "This post does not contain a video.")),
    (("hosted on another site",),
     (422, "download_unavailable", "This post only embeds a video from another site.")),
    (("permission to view this post", "registered users who follow this account"),
     (403, "private_video", "This video is private.")),
    (("no video found", "empty media response", "not available"),
     (404, "video_not_found",
      "No public video was found at this link. It may be deleted, private, or only visible after logging in.")),
    (("rate-limit",),
     (503, "upstream_rate_limited", "The platform is limiting requests from this server. Try again later.")),
    (("log in", "login", "requires authentication", "registered users", "restricted video"),
     (403, "login_required", "The platform only shows this video to logged-in users.")),
    (("ip address is blocked",),
     (422, "platform_blocked", "The platform does not let this server read the video.")),
    (("drm",),
     (422, "download_unavailable", "This video is protected and cannot be downloaded.")),
)


def to_api_error(exc: YoutubeDLError, platform: Platform) -> ApiError:
    """Translate any yt-dlp failure. Its own text never reaches the client."""
    if isinstance(exc, DownloadError):  # a wrapper; the extractor's exception is the context
        exc = exc.__context__ or exc
    cause = getattr(exc, "cause", None)
    cause = cause if isinstance(cause, (HTTPError, TransportError)) else exc
    message = str(getattr(exc, "orig_msg", None) or exc)
    status, code, text = _classify(exc, cause, message.lower())
    log.warning("extraction failed platform=%s code=%s detail=%s: %s",
                platform.name, code, type(exc).__name__, redact(message)[:300])
    return ApiError(status, code, text, platform=platform.name)


def _classify(exc: Exception, cause: Exception, message: str) -> tuple[int, str, str]:
    if isinstance(exc, DeadlineExceeded):
        return 504, "upstream_timeout", "The platform took too long to respond."
    if isinstance(exc, BotCheck):
        return (422, "platform_blocked",
                "The platform asked for a bot check, which this service does not bypass. Open the video in its app.")
    if isinstance(exc, BlockedDestination):
        return 502, "upstream_error", "The platform sent this server to an address that is not allowed."
    if isinstance(exc, GeoRestrictedError):
        return 403, "access_denied", "The platform does not offer this video in the server's region."
    if isinstance(cause, HTTPError):
        if cause.status in (404, 410):
            return 404, "video_not_found", "The video does not exist or was deleted."
        if cause.status == 429:
            return 503, "upstream_rate_limited", "The platform is limiting requests from this server. Try again later."
        if cause.status == 999:  # LinkedIn's own code for refused automated requests
            return 422, "platform_blocked", "The platform does not let this server read the video."
        if cause.status in (401, 403):
            return 403, "access_denied", "The platform refused access to this video."
        return 502, "upstream_error", "The platform returned an error. Try again later."
    if isinstance(cause, TransportError):
        if "timed out" in str(cause).lower():
            return 504, "upstream_timeout", "The platform took too long to respond."
        return 502, "upstream_error", "The platform could not be reached."
    for parts, result in _MESSAGES:
        if any(part in message for part in parts):
            return result
    return 502, "upstream_error", "The platform's page could not be read. Try again later."
