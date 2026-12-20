"""Outgoing requests to addresses that a user supplied.

Every connection, including each redirect, is resolved once, checked, and then
made to that same checked address. That keeps a request from reaching the local
machine, the private network, or a cloud metadata service.
"""

import ipaddress
import socket
import time
from urllib.parse import urlsplit

import httpx

from app.core.config import settings, split_list

MAX_RESPONSE_BYTES = 2_000_000
MAX_TOTAL_SECONDS = 30
MAX_REDIRECTS = 3
_NAT64 = ipaddress.ip_network("64:ff9b::/96")


class BlockedAddressError(httpx.RequestError):
    """The address is not a public one, so the request was not sent."""


class ResponseTooLargeError(httpx.RequestError):
    """The response was larger, or slower, than allowed."""


def is_public_ip(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%", 1)[0])
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        elif ip.sixtofour or ip.teredo or ip in _NAT64:
            return False
    return ip.is_global and not ip.is_multicast


def resolve_allowed(host: str, port: int, allow_internal: bool = False) -> str:
    """Returns one address to connect to, or raises if any address for the host is not allowed."""
    internal_ok = allow_internal and host.lower() in {h.lower() for h in split_list(settings.allowed_internal_hosts)}
    try:
        found = [info[4][0] for info in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)]
    except (OSError, UnicodeError) as exc:
        raise BlockedAddressError("The address could not be found") from exc
    if not found or (not internal_ok and not all(is_public_ip(ip) for ip in found)):
        raise BlockedAddressError("The address is not a public address")
    # IPv4 first, because many containers have no IPv6 route.
    return next((ip for ip in found if ":" not in ip), found[0])


def check_url(url: str, allow_internal: bool = False) -> None:
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as exc:
        raise BlockedAddressError("The address is not valid") from exc
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise BlockedAddressError("The address must start with http or https")
    if parts.username or parts.password:
        raise BlockedAddressError("The address must not contain a user name or password")
    resolve_allowed(parts.hostname, port or (443 if parts.scheme == "https" else 80), allow_internal)


class _CheckedTransport(httpx.HTTPTransport):
    def __init__(self, allow_internal: bool):
        # One connection per request, so a redirect never reuses a connection opened for another name.
        super().__init__(limits=httpx.Limits(max_keepalive_connections=0))
        self._allow_internal = allow_internal

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        url = request.url
        if url.scheme not in {"http", "https"}:
            raise BlockedAddressError("The address must start with http or https")
        address = resolve_allowed(url.host, url.port or (443 if url.scheme == "https" else 80), self._allow_internal)
        # Connect to the checked address, but keep the real name for TLS. The Host header is already set.
        request.extensions = {**request.extensions, "sni_hostname": url.host}
        request.url = url.copy_with(host=address)
        try:
            return super().handle_request(request)
        finally:
            request.url = url


def safe_client(timeout: float = 20.0, *, follow_redirects: bool = False, allow_internal: bool = False) -> httpx.Client:
    return httpx.Client(
        transport=_CheckedTransport(allow_internal),
        timeout=timeout,
        follow_redirects=follow_redirects,
        max_redirects=MAX_REDIRECTS,
        trust_env=False,
    )


def fetch_text(url: str) -> str:
    """Reads a public text file, with limits on its size and on the time taken."""
    check_url(url)
    deadline = time.monotonic() + MAX_TOTAL_SECONDS
    with (
        safe_client(follow_redirects=True) as client,
        client.stream("GET", url, headers={"User-Agent": "PromptHub/3.0", "Accept-Encoding": "identity"}) as response,
    ):
        response.raise_for_status()
        body = bytearray()
        for chunk in response.iter_bytes():
            body += chunk
            if len(body) > MAX_RESPONSE_BYTES or time.monotonic() > deadline:
                raise ResponseTooLargeError("The file is too large or too slow to read")
        return body.decode(response.encoding or "utf-8", errors="replace")
