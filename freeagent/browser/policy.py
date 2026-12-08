"""Which URLs the agent's browser may open.

The policy is deliberately deny-by-default for anything that is not a public
web address: the browser runs inside the cloud sandbox, so a prompt-injected
page that reaches ``127.0.0.1``, a private network or a metadata endpoint could
read the sandbox's own credentials.

The module is stdlib-only because the same file is uploaded into the sandbox
and imported by ``daemon.py`` there.
"""

from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass
from typing import Callable, Iterable
from urllib.parse import urlsplit

ALLOWED_SCHEMES = frozenset({"http", "https"})
MAX_URL_LENGTH = 4096

BLOCKED_HOSTS = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "ip6-localhost",
        "ip6-loopback",
        "metadata",
        "metadata.google.internal",
        "metadata.goog",
        "instance-data",
        "kubernetes",
        "kubernetes.default",
        "kubernetes.default.svc",
    }
)
BLOCKED_SUFFIXES = (
    ".localhost",
    ".localdomain",
    ".local",
    ".internal",
    ".cluster.local",
    ".svc",
)

# Instance-metadata addresses that some providers place outside the ranges the
# standard library already classifies as non-global.
METADATA_ADDRESSES = frozenset(
    {
        "169.254.169.254",
        "169.254.170.2",
        "100.100.100.200",
        "192.0.0.192",
        "fd00:ec2::254",
    }
)

Resolver = Callable[[str], Iterable[str]]


class BrowserBlocked(RuntimeError):
    """Raised when a URL is not allowed. ``reason`` is safe to show to the model."""

    def __init__(self, reason: str, url: str = "") -> None:
        super().__init__(reason if not url else f"{reason}: {url}")
        self.reason = reason
        self.url = url


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reason: str
    url: str


def _default_resolver(host: str) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except (OSError, UnicodeError):
        return []
    addresses = []
    for info in infos:
        sockaddr = info[4]
        if sockaddr and isinstance(sockaddr[0], str):
            addresses.append(sockaddr[0].split("%", 1)[0])
    return addresses


def _parse_number(part: str) -> int:
    if part.startswith(("0x", "0X")):
        return int(part, 16)
    if len(part) > 1 and part.startswith("0"):
        return int(part, 8)
    return int(part, 10)


def legacy_ipv4(host: str) -> ipaddress.IPv4Address | None:
    """Decode the numeric forms browsers accept (``2130706433``, ``0x7f.1``)."""
    parts = host.split(".")
    if not 1 <= len(parts) <= 4:
        return None
    values = []
    for part in parts:
        if not part:
            return None
        try:
            values.append(_parse_number(part))
        except ValueError:
            return None
    if any(value < 0 or value > 255 for value in values[:-1]):
        return None
    last = values[-1]
    if last >= 256 ** (5 - len(values)):
        return None
    number = 0
    for value in values[:-1]:
        number = number * 256 + value
    number = number * 256 ** (5 - len(values)) + last
    return ipaddress.IPv4Address(number)


def blocked_address(address: str) -> str | None:
    """Return a reason when ``address`` is not a public unicast address."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return None
    if str(ip) in METADATA_ADDRESSES:
        return f"metadata endpoint {ip}"
    if ip.version == 6 and ip.ipv4_mapped is not None:
        nested = blocked_address(str(ip.ipv4_mapped))
        if nested:
            return nested
    if ip.is_loopback:
        return f"loopback address {ip}"
    if ip.is_link_local:
        return f"link-local address {ip}"
    if ip.is_private:
        return f"private address {ip}"
    if ip.is_multicast:
        return f"multicast address {ip}"
    if ip.is_unspecified:
        return f"unspecified address {ip}"
    if ip.is_reserved:
        return f"reserved address {ip}"
    if not ip.is_global:
        return f"non-public address {ip}"
    return None


class UrlPolicy:
    """Checks a URL before the browser is allowed to load it."""

    def __init__(
        self,
        resolver: Resolver | None = None,
        *,
        blocked_hosts: Iterable[str] = (),
        allow_private: bool = False,
    ) -> None:
        self._resolver: Resolver = resolver or _default_resolver
        self._blocked = BLOCKED_HOSTS | frozenset(h.lower() for h in blocked_hosts)
        self._allow_private = allow_private

    def check(self, url: str) -> Decision:
        try:
            return self._check(url)
        except BrowserBlocked as exc:
            return Decision(False, exc.reason, url)

    def check_or_raise(self, url: str) -> str:
        decision = self.check(url)
        if not decision.allowed:
            raise BrowserBlocked(decision.reason, url)
        return url.strip()

    def _check(self, url: str) -> Decision:
        text = (url or "").strip()
        if not text:
            raise BrowserBlocked("empty url")
        if len(text) > MAX_URL_LENGTH:
            raise BrowserBlocked(f"url longer than {MAX_URL_LENGTH} characters")
        parts = urlsplit(text)
        scheme = (parts.scheme or "").lower()
        if scheme not in ALLOWED_SCHEMES:
            raise BrowserBlocked(f"scheme {scheme or '(none)'} is not allowed, use http or https")
        if parts.username or parts.password or "@" in parts.netloc:
            raise BrowserBlocked("urls with embedded credentials are not allowed")
        host = (parts.hostname or "").strip().lower().rstrip(".")
        if not host:
            raise BrowserBlocked("url has no host")
        try:
            parts.port
        except ValueError:
            raise BrowserBlocked("url has an invalid port") from None

        if host in self._blocked or host.endswith(BLOCKED_SUFFIXES):
            raise BrowserBlocked(f"host {host} is blocked")

        if self._allow_private:
            return Decision(True, "", text)

        literal: ipaddress.IPv4Address | ipaddress.IPv6Address | None = None
        try:
            literal = ipaddress.ip_address(host)
        except ValueError:
            literal = legacy_ipv4(host)
        if literal is not None:
            reason = blocked_address(str(literal))
            if reason:
                raise BrowserBlocked(reason)
            return Decision(True, "", text)

        for address in self._resolver(host) or ():
            reason = blocked_address(str(address))
            if reason:
                raise BrowserBlocked(f"{host} resolves to a {reason}")
        return Decision(True, "", text)
