"""Runs extraction jobs: limits how many run, how long they take, and caches results for a short time."""

import asyncio
import time
from concurrent.futures import ThreadPoolExecutor

from yt_dlp.utils import YoutubeDLError

from ..core.config import get_settings
from ..core.network import Guard, GuardedSession
from ..errors import ApiError
from . import threads_api, ytdlp_engine
from .format_selector import select_formats
from .platform_detector import THREADS
from .url_validator import VideoUrl, parse, resolve

TIMEOUT_SECONDS = 25
MAX_WAITING = 10
MAX_CACHED = 256


class ExtractionService:
    """yt-dlp is blocking code, so each job runs in a small thread pool.

    A thread cannot be killed. Instead, a job that times out or is cancelled stops at its next network step, and
    keeps its place in the limits until it really has stopped.
    """

    def __init__(self) -> None:
        self._workers = get_settings().max_concurrent_extractions
        self._pool = ThreadPoolExecutor(self._workers, thread_name_prefix="extract")
        self._jobs = set()
        self._cache: dict[tuple[VideoUrl, bool], tuple[float, dict]] = {}

    def close(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)

    async def extract(self, url: str, details: bool = False) -> dict:
        """Look up a submitted URL. Raises ApiError for every expected failure."""
        video = parse(url)
        if video.platform == THREADS and not get_settings().threads_access_token:
            raise ApiError(503, "platform_not_configured",
                           "Threads videos are not supported by this server.", platform=THREADS.name)

        expires, result = self._cache.get((video, details), (0, {}))
        if time.monotonic() < expires:
            return result
        if len(self._jobs) >= self._workers + MAX_WAITING:
            raise ApiError(503, "server_busy", "The server is busy. Try again shortly.",
                           platform=video.platform.name, headers={"Retry-After": "5"})

        guard = Guard(video.platform, deadline=time.monotonic() + TIMEOUT_SECONDS)
        job = self._pool.submit(_run, guard, video, details)
        self._jobs.add(job)
        job.add_done_callback(self._jobs.discard)
        try:
            async with asyncio.timeout(TIMEOUT_SECONDS):
                result = await asyncio.wrap_future(job)
        except TimeoutError:
            raise ApiError(504, "upstream_timeout", "The platform took too long to respond.",
                           platform=video.platform.name) from None
        finally:
            guard.cancelled.set()
        self._remember((video, details), result)
        return result

    def _remember(self, key: tuple[VideoUrl, bool], result: dict) -> None:
        """Media URLs expire, so results are kept only briefly. Failures are never kept."""
        now = time.monotonic()
        self._cache = {k: v for k, v in self._cache.items() if v[0] > now}
        while len(self._cache) >= MAX_CACHED:
            del self._cache[next(iter(self._cache))]
        self._cache[key] = (now + get_settings().cache_ttl_seconds, result)


def _run(guard: Guard, video: VideoUrl, details: bool) -> dict:
    """One job, in a worker thread."""
    platform = guard.platform
    try:
        with GuardedSession(guard) as session:
            if video.is_share_link:
                video = resolve(session, video)
            if platform == THREADS:
                info = threads_api.lookup(session, video, get_settings().threads_access_token)
            else:
                info = ytdlp_engine.lookup(session, video)
            formats = select_formats(session, info.streams, include_separate=details)
    except YoutubeDLError as exc:
        raise ytdlp_engine.to_api_error(exc, platform) from exc
    if not formats:
        raise ApiError(422, "download_unavailable", "The platform does not provide a downloadable file for this video.",
                       platform=platform.name, title=info.title, thumbnail=info.thumbnail)
    return {"platform": platform.name, "video_title": info.title, "thumbnail": info.thumbnail,
            "duration": info.duration, "available_formats": formats, "download_url": formats[0]["url"]}
