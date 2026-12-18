"""Adjusted yt-dlp extractors, for platforms where yt-dlp would do more than read the public page."""

import json
import re
from urllib.parse import urlsplit

from yt_dlp.extractor.linkedin import LinkedInIE
from yt_dlp.extractor.pinterest import PinterestIE
from yt_dlp.extractor.tiktok import TikTokIE
from yt_dlp.utils import ExtractorError, float_or_none, int_or_none, traverse_obj

from ..core.network import NetworkStop

MAX_PIN_PAGE_LOADS = 6


class BotCheck(NetworkStop):
    """The platform answered with an anti-bot challenge."""


class PlainTikTokIE(TikTokIE):
    """yt-dlp solves TikTok's anti-bot challenge by itself. This service must not bypass protections."""

    def _solve_challenge_and_set_cookies(self, webpage):
        raise BotCheck("TikTok asked for a bot check")


class LinkedInPostIE(LinkedInIE):
    """Also takes ugcPost and share links, and says why a page has no video."""

    _VALID_URL = r"https://www\.linkedin\.com/(?:posts/[^/?#]+-|feed/update/urn:li:(?:activity|ugcPost|share):)(?P<id>\d+)"

    def _download_webpage(self, url, video_id, *args, **kwargs):
        webpage, response = self._download_webpage_handle(url, video_id, *args, **kwargs)
        if re.match(r"/(?:signup|authwall|login|uas|checkpoint)\b", urlsplit(response.url).path):
            raise ExtractorError("No video found: LinkedIn asked for a login", expected=True)  # also for deleted posts
        if "<video" not in webpage:
            raise ExtractorError("There is no video in this post", expected=True)
        return webpage


class PinPageIE(PinterestIE):
    """yt-dlp calls an internal Pinterest endpoint. This reads the same data from the public page of the pin."""

    def _real_extract(self, url):
        pin_id = self._match_id(url)
        # For idea pins, some page loads list only a playlist and leave out the link to the MP4 file. Each load is a
        # new visit, because Pinterest's cookies make it repeat the same version.
        for _ in range(MAX_PIN_PAGE_LOADS):
            self._downloader.cookiejar.clear()
            webpage = self._download_webpage(url, pin_id)
            pin = self._find_pin(webpage, pin_id)
            if not pin:
                raise ExtractorError("This pin is not available", expected=True)

            # Only the first video. An idea pin can have one on each page. The names depend on the page layout.
            video = traverse_obj(
                pin, ("videos", {dict}),
                ("story_pin_data", "pages", ..., "blocks", ..., "video", {dict}),
                ("storyPinData", "pages", ..., "blocks", ..., "videoDataV2", {dict}), get_all=False)
            files = list(self._files(video))
            if not files or not all(self._is_playlist(f) for _, f in files):
                break
        if not files and traverse_obj(pin, ("embed", "src", {str})):
            raise ExtractorError("The video is hosted on another site", expected=True)
        return {
            "id": pin_id,
            "title": traverse_obj(pin, "title", "grid_title", "gridTitle", expected_type=lambda t: t.strip() or None),
            "thumbnail": self._og_search_thumbnail(webpage, default=None),
            "duration": next((float_or_none(f["duration"], 1000) for _, f in files if f.get("duration")), None),
            "formats": [{
                "format_id": name.replace("_", "").lower(),
                "url": f["url"],
                "width": int_or_none(f.get("width")),
                "height": int_or_none(f.get("height")),
                **({"ext": "mp4", "protocol": "m3u8_native"} if self._is_playlist(f) else {}),
            } for name, f in files],
        }

    def _find_pin(self, webpage: str, pin_id: str) -> dict | None:
        """Pinterest serves one of two page layouts at random, and each keeps the pin in a different place."""
        props = self._search_json(
            r'<script[^>]+id="__PWS_INITIAL_PROPS__"[^>]*>', webpage, "page data", pin_id, default={})
        if pin := traverse_obj(props, ("initialReduxState", "pins", pin_id, {dict})):
            return pin
        for match in re.finditer(r'__PWS_RELAY_REGISTER_COMPLETED_REQUEST__\("[^"]*",\s*(?={)', webpage):
            try:
                reply, _ = json.JSONDecoder().raw_decode(webpage, match.end())
            except ValueError:
                continue
            # The page can also describe related pins, so the ID has to match.
            pins = traverse_obj(reply, ("data", lambda key, _: key.startswith("v3GetPinQuery"), "data", {dict}))
            if pin := next((p for p in pins if p.get("entityId") == pin_id), None):
                return pin
        return None

    @staticmethod
    def _is_playlist(file: dict) -> bool:
        return urlsplit(file["url"]).path.endswith(".m3u8")

    @classmethod
    def _files(cls, node):
        """Every (name, file) below a video node."""
        for name, value in (node or {}).items():
            if isinstance(value, dict):
                if isinstance(value.get("url"), str):
                    yield name, value
                else:
                    yield from cls._files(value)
