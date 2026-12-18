"""The only way this server makes outbound requests.

yt-dlp normally opens any URL that an extractor, a redirect or a page hands to it. `GuardedSession` is a
`YoutubeDL` whose whole network stack is replaced, so every request, including each redirect hop, must:

* use HTTPS on port 443 and go to a host on the platform's allowlist,
* connect to an IP address that was checked right before connecting. The name is resolved once and that
  same address is dialled, so a DNS answer that changes in between (DNS rebinding) has no effect,
* finish before the extraction deadline, and stay below a size limit.
"""

import functools
import http.client
import io
import ipaddress
import logging
import re
import socket
import threading
import time
import urllib.request
import urllib.response
import zlib
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import yt_dlp.globals
from yt_dlp import YoutubeDL
from yt_dlp.cookies import YoutubeDLCookieJar
from yt_dlp.networking import Request, Response
from yt_dlp.networking._helper import add_accept_encoding_header
from yt_dlp.networking._urllib import HTTPHandler, RedirectHandler, UrllibRH
from yt_dlp.networking.common import RequestDirector
from yt_dlp.networking.exceptions import HTTPError, RequestError, UnsupportedRequest
from yt_dlp.utils import DownloadCancelled

from ..services.platform_detector import Platform

SOCKET_TIMEOUT_SECONDS = 10
MAX_REDIRECTS = 5
MAX_PAGE_BYTES = 10 * 1024 * 1024
_CHUNK = 64 * 1024
_NAT64 = ipaddress.ip_network("64:ff9b::/96")

log = logging.getLogger("vd_saver")
yt_dlp.globals.plugin_dirs.value = []  # never load third-party yt-dlp plugins


class NetworkStop(DownloadCancelled):
    """Ends an extraction at once. yt-dlp passes this type through, but swallows many others."""


class BlockedDestination(NetworkStop):
    """The request would have left the allowlist or reached a non-public address."""


class DeadlineExceeded(NetworkStop):
    """The extraction ran out of time or was cancelled."""


def redact(text: object) -> str:
    """Drop URL queries, which can hold signatures or tokens, before text is logged."""
    return re.sub(r"(https?://[^\s?#\"']+)[?#][^\s\"']*", r"\1?...", str(text))


def is_public_address(address: str) -> bool:
    ip = ipaddress.ip_address(address.partition("%")[0])
    if isinstance(ip, ipaddress.IPv6Address):  # judge IPv4 addresses that are wrapped in IPv6 by the inner one
        inner = ip.ipv4_mapped or ip.sixtofour or (ip.teredo and ip.teredo[1])
        if ip in _NAT64:
            inner = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        if inner:
            return is_public_address(str(inner))
    return ip.is_global and not ip.is_multicast and not ip.is_reserved


def connect_public(host: str, port: int, timeout: float) -> socket.socket:
    """Resolve once, refuse the host if any address is not public, and connect to a checked address."""
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if not infos or not all(is_public_address(info[4][0]) for info in infos):
        raise BlockedDestination(f"{host} resolved to a blocked address")
    error: OSError | None = None
    for family, kind, proto, _, address in infos:
        sock = socket.socket(family, kind, proto)
        try:
            sock.settimeout(timeout)
            sock.connect(address)
            return sock
        except OSError as exc:
            sock.close()
            error = exc
    raise error


@dataclass
class Guard:
    """The limits of one extraction job."""

    platform: Platform
    deadline: float  # on the time.monotonic() clock
    cancelled: threading.Event = field(default_factory=threading.Event)
    follow_redirects: bool = True

    def remaining(self) -> float:
        left = self.deadline - time.monotonic()
        if self.cancelled.is_set() or left <= 0:
            raise DeadlineExceeded("The extraction deadline passed")
        return left

    def is_media_url(self, url: str) -> bool:
        return self._host(url).endswith(self.platform.media_suffixes)

    def check(self, url: str) -> None:
        host = self._host(url)
        if not (self.platform.has_host(host) or host in self.platform.api_hosts or self.is_media_url(url)):
            raise BlockedDestination(f"Blocked a request to {redact(url)}")

    @staticmethod
    def _host(url: str) -> str:
        """The host of a plain https URL, or an empty string for anything else."""
        try:
            parts = urlsplit(url)
            plain = parts.scheme == "https" and "@" not in parts.netloc and parts.port in (None, 443)
            return (parts.hostname or "") if plain else ""
        except ValueError:
            return ""


class _Connection(http.client.HTTPSConnection):
    def connect(self) -> None:
        sock = connect_public(self.host, self.port, self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


class _HTTPSHandler(HTTPHandler):
    def __init__(self, guard: Guard, context):
        super().__init__(context=context)
        self._guard = guard

    def http_open(self, req):
        raise BlockedDestination(f"Blocked a request to {redact(req.full_url)}")

    def https_open(self, req):
        """Runs for every request and for every redirect hop."""
        self._guard.check(req.full_url)
        req.timeout = min(SOCKET_TIMEOUT_SECONDS, self._guard.remaining())
        if urlsplit(req.full_url).path.startswith(self._guard.platform.internal_paths):
            # An empty reply makes the extractor carry on with what the public page contains.
            return _reply(b"", http.client.HTTPMessage(), req.full_url, 200, "OK")
        return self._send(req)

    def _send(self, req):
        return self.do_open(_Connection, req, context=self._context)

    def http_response(self, req, resp):
        """Read pages here, with limits. Media responses stay unread, so that callers can stream them."""
        if self._guard.is_media_url(req.full_url):
            return resp
        raw = read_limited(resp, MAX_PAGE_BYTES + 1, self._guard)
        if resp.headers.get("Content-Encoding", "").lower() == "gzip" and raw:
            raw = zlib.decompressobj(zlib.MAX_WBITS | 16).decompress(raw, MAX_PAGE_BYTES + 1)
        if len(raw) > MAX_PAGE_BYTES:
            raise RequestError("The page is too large")
        resp.close()
        return _reply(raw, resp.headers, resp.url, resp.status, resp.msg)

    https_response = http_response


def _reply(body: bytes, headers, url: str, status: int, reason: str):
    reply = urllib.response.addinfourl(io.BytesIO(body), headers, url, status)
    reply.msg = reply.reason = reason
    return reply


def read_limited(stream, limit: int, guard: Guard) -> bytes:
    """Read at most `limit` bytes, checking the deadline after every chunk that arrives."""
    data = bytearray()
    read = getattr(stream, "read1", stream.read)
    while len(data) < limit and (chunk := read(min(_CHUNK, limit - len(data)))):
        data += chunk
        guard.remaining()
    return bytes(data)


class _Redirects(RedirectHandler):
    max_redirections = MAX_REDIRECTS

    def __init__(self, guard: Guard):
        self._guard = guard

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not self._guard.follow_redirects:
            return None  # surfaces as an HTTPError that carries the Location header
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class GuardedRH(UrllibRH):
    _SUPPORTED_URL_SCHEMES = ("https",)

    def __init__(self, *, guard: Guard, **kwargs):
        super().__init__(**kwargs)
        self._guard = guard

    def _create_instance(self, proxies, cookiejar, legacy_ssl_support=None):
        opener = urllib.request.OpenerDirector()
        opener.addheaders = []
        for handler in (_HTTPSHandler(self._guard, self._make_sslcontext()),
                        urllib.request.HTTPCookieProcessor(cookiejar), urllib.request.UnknownHandler(),
                        urllib.request.HTTPDefaultErrorHandler(), urllib.request.HTTPErrorProcessor(),
                        _Redirects(self._guard)):
            opener.add_handler(handler)
        return opener

    def _prepare_headers(self, _, headers):
        add_accept_encoding_header(headers, ["gzip"])


class _Director(RequestDirector):
    """Sends through the guarded handler only, and lets its exceptions out unchanged."""

    def send(self, request: Request) -> Response:
        (handler,) = self.handlers.values()
        try:
            handler.validate(request)
        except UnsupportedRequest:
            raise BlockedDestination(f"Blocked a request to {redact(request.url)}") from None
        return handler.send(request)


class _Logger:
    """yt-dlp raises its errors as exceptions too, so only its warnings add information."""

    def debug(self, message: str) -> None: ...

    info = error = debug

    def warning(self, message: str) -> None:
        log.debug("yt-dlp: %s", redact(message))


class GuardedSession(YoutubeDL):
    """One extraction job: a YoutubeDL with no extractors, no login, and only guarded network access."""

    def __init__(self, guard: Guard, **params):
        self.guard = guard
        super().__init__({
            "logger": _Logger(),
            "quiet": True,
            "cachedir": False,
            "proxy": "",
            "socket_timeout": SOCKET_TIMEOUT_SECONDS,
            "extractor_retries": 1,
            "geo_bypass": False,  # yt-dlp would otherwise fake the client's country
            "check_formats": False,  # yt-dlp would otherwise download samples to temporary files
            "ignore_no_formats_error": True,
            "format": "best/bestvideo/bestaudio",  # an explicit choice avoids a search for FFmpeg
            **params,
        }, auto_init=False)

    def build_request_director(self, handlers, preferences=None) -> RequestDirector:
        director = _Director(logger=None)
        standard = super().build_request_director([functools.partial(GuardedRH, guard=self.guard)])
        for handler in standard.handlers.values():
            director.add_handler(handler)
        return director

    def fetch(self, url: str, headers: dict[str, str] | None = None) -> Response:
        """Request a URL without the cookies that the platform set during the extraction."""
        return self.urlopen(Request(url, headers=headers or {}, extensions={"cookiejar": YoutubeDLCookieJar()}))

    def redirect_target(self, url: str) -> str | None:
        """Where the URL redirects to, without going there."""
        self.guard.follow_redirects = False
        try:
            self.fetch(url).close()
            return None
        except HTTPError as error:
            if not 300 <= error.status < 400:
                raise
            return error.response.headers.get("Location")
        finally:
            self.guard.follow_redirects = True
