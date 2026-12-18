"""Chooses which streams to offer, and confirms that each one really can be downloaded."""

from yt_dlp.networking.exceptions import RequestError

from ..core.network import GuardedSession, read_limited
from .ytdlp_engine import Stream

PROBE_BYTES = 256 * 1024
MAX_PROBES = 10
# No Referer, cookies or browser headers: the Android client has only the URL, so it must work alone.
PROBE_HEADERS = {"User-Agent": "vd-saver", "Accept-Encoding": "identity", "Range": f"bytes=0-{PROBE_BYTES - 1}"}


def complete_streams(streams: list[Stream]) -> list[Stream]:
    """Streams that play as they are. Video-only files are left out when the video has sound elsewhere."""
    videos = [s for s in streams if s.has_video]
    with_sound = [s for s in videos if s.has_audio]
    if with_sound:
        return with_sound
    return videos if not any(s.has_audio for s in streams) else []


def select_formats(session: GuardedSession, streams: list[Stream], include_separate: bool = False) -> list[dict]:
    """Verified formats, best first. Separate video and audio files come last, and only when asked for."""
    complete = complete_streams(streams)
    formats = _verified(session, complete)
    if include_separate and formats:
        formats += _verified(session, [s for s in streams if s not in complete])
    return formats


def _verified(session: GuardedSession, streams: list[Stream]) -> list[dict]:
    best: dict[tuple, dict] = {}
    unique = list({s.url: s for s in streams}.values())
    for stream in unique[::-1][:MAX_PROBES]:  # yt-dlp lists the best stream last
        if not (found := probe(session, stream)):
            continue
        # Platforms list the same file under several addresses, so keep the largest one per size.
        known = found["width"] or not found["has_video"]
        key = (found["width"], found["height"], found["has_video"]) if known else (stream.format_id,)
        if key not in best or (found["size_bytes"] or 0) > (best[key]["size_bytes"] or 0):
            best[key] = found
    return sorted(best.values(), key=lambda f: (f["has_video"], f["height"] or 0, f["size_bytes"] or 0), reverse=True)


def probe(session: GuardedSession, stream: Stream) -> dict | None:
    """Confirm that the URL serves an MP4 file to a plain client, and describe it. None if it does not."""
    if not session.guard.is_media_url(stream.url):
        return None
    try:
        with session.fetch(stream.url, PROBE_HEADERS) as response:
            data = read_limited(response, PROBE_BYTES, session.guard)
    except RequestError:  # expired, refused or unreachable
        return None
    if data[4:8] != b"ftyp":
        return None
    total = (response.headers.get("Content-Range", "").rpartition("/")[2] if response.status == 206
             else response.headers.get("Content-Length", ""))
    sound = _has_sound(data)
    width, height = (_dimensions(data) or (stream.width, stream.height)) if stream.has_video else (None, None)
    return {
        "quality": f"{min(width, height)}p" if width and height else None,
        "width": width,
        "height": height,
        "format": stream.ext,
        "size_bytes": int(total) if total.isdigit() else None,
        "url": stream.url,
        "format_id": stream.format_id,
        "has_video": stream.has_video,
        "has_audio": stream.has_audio if sound is None else sound,
    }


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


def _has_sound(data: bytes) -> bool | None:
    """Whether the MP4 index lists an audio track. None if the index is not completely within the probed bytes."""
    start = data.find(b"moov") - 4
    if start < 0 or start + int.from_bytes(data[start:start + 4], "big") > len(data):
        return None
    return b"soun" in data
