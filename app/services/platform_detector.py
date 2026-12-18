"""The supported platforms and every host this server may contact for each of them."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Platform:
    name: str
    label: str
    hosts: frozenset[str]  # accepted in submitted URLs, and contacted to read public pages
    media_suffixes: tuple[str, ...]  # where the platform serves its video files and thumbnails
    api_hosts: frozenset[str] = frozenset()  # official API hosts
    # Undocumented endpoints that yt-dlp would call besides the public page. They are never contacted.
    internal_paths: tuple[str, ...] = ()


FACEBOOK = Platform(
    "facebook", "Facebook",
    frozenset({"facebook.com", "www.facebook.com", "m.facebook.com", "web.facebook.com", "mbasic.facebook.com",
               "fb.com", "www.fb.com", "fb.watch", "www.fb.watch"}),
    (".fbcdn.net",), internal_paths=("/api/", "/video/tahoe/"))
INSTAGRAM = Platform(
    "instagram", "Instagram", frozenset({"instagram.com", "www.instagram.com", "m.instagram.com"}),
    (".cdninstagram.com", ".fbcdn.net"), internal_paths=("/api/", "/graphql/"))
TIKTOK = Platform(
    "tiktok", "TikTok",
    frozenset({"tiktok.com", "www.tiktok.com", "m.tiktok.com", "vm.tiktok.com", "vt.tiktok.com"}),
    (".tiktokcdn.com", ".tiktokcdn-us.com", ".tiktokcdn-eu.com", ".tiktokv.com", "-webapp-prime.tiktok.com"),
    internal_paths=("/api/",))
THREADS = Platform(
    "threads", "Threads", frozenset({"threads.net", "www.threads.net", "threads.com", "www.threads.com"}),
    (".cdninstagram.com", ".fbcdn.net"), api_hosts=frozenset({"graph.threads.net"}))

_BY_HOST = {host: platform for platform in (FACEBOOK, INSTAGRAM, TIKTOK, THREADS) for host in platform.hosts}


def detect(host: str) -> Platform | None:
    """Find the platform by exact host name, so look-alike domains never match."""
    return _BY_HOST.get(host)
