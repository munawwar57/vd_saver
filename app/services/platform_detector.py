"""The supported platforms and every host this server may contact for each of them."""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Platform:
    name: str
    label: str
    hosts: frozenset[str]  # accepted in submitted URLs, and contacted to read public pages
    media_suffixes: tuple[str, ...]  # where the platform serves its video files and thumbnails
    country_domain: str = ""  # also allows its two-letter subdomains, such as "uk.pinterest.com"
    api_hosts: frozenset[str] = frozenset()  # official API hosts
    # Undocumented endpoints that yt-dlp would call besides the public page. They are never contacted.
    internal_paths: tuple[str, ...] = ()

    def has_host(self, host: str) -> bool:
        if host in self.hosts:
            return True
        country, _, domain = host.partition(".")
        return bool(self.country_domain) and domain == self.country_domain and bool(re.fullmatch("[a-z]{2}", country))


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
LINKEDIN = Platform(
    "linkedin", "LinkedIn", frozenset({"linkedin.com", "www.linkedin.com", "lnkd.in"}),
    (".licdn.com",), country_domain="linkedin.com", internal_paths=("/voyager/",))
# Each of these country sites was seen redirecting to pinterest.com on 2026-12-18.
_PINTEREST_SITES = ("com", "at", "ca", "ch", "cl", "co", "co.at", "co.in", "co.kr", "co.nz", "co.uk", "com.au", "com.mx",
                    "de", "dk", "es", "fr", "hu", "id", "ie", "in", "it", "jp", "kr", "mx", "nl", "nz", "ph", "pt", "ru",
                    "se", "uk")
PINTEREST = Platform(
    "pinterest", "Pinterest",
    frozenset({f"{www}pinterest.{site}" for site in _PINTEREST_SITES for www in ("", "www.")}
              | {"pin.it", "api.pinterest.com"}),
    (".pinimg.com",), country_domain="pinterest.com", internal_paths=("/resource/", "/_/"))

PLATFORMS = (FACEBOOK, INSTAGRAM, TIKTOK, THREADS, LINKEDIN, PINTEREST)


def detect(host: str) -> Platform | None:
    """Find the platform by exact host name, so look-alike domains never match."""
    return next((platform for platform in PLATFORMS if platform.has_host(host)), None)
