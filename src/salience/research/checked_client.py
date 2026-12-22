"""Connects only to network addresses that were checked, whatever a site's name says a moment later."""

from __future__ import annotations

import ssl
from collections.abc import Sequence
from functools import cache
from ipaddress import IPv6Address, ip_address

import httpx


def client_to(addresses: Sequence[str], *, verify: ssl.SSLContext | None = None) -> httpx.AsyncClient:
    """A client that connects to these network addresses whatever the name in the web address is.

    The certificate must still be for that name. No proxy from the environment is used: it would look the name up again.
    """
    transport = _GivenAddresses(addresses, verify or _trusted())
    return httpx.AsyncClient(transport=transport, trust_env=False, timeout=httpx.Timeout(15, connect=4))


def is_public(address: str) -> bool:
    """Whether a network address is one that a public web site can have."""
    try:
        ip = ip_address(address)
    except ValueError:
        return False
    # Python also calls some addresses global that no web site has: groups of receivers, old local ones, and those of
    # IPv6 that carry an IPv4 address, which can be a private one.
    if isinstance(ip, IPv6Address) and (ip.ipv4_mapped is not None or ip.is_site_local):
        return False
    return ip.is_global and not ip.is_multicast and not ip.is_reserved


class _GivenAddresses(httpx.AsyncBaseTransport):
    """Connects to the given addresses, tried in turn, instead of looking the name up."""

    def __init__(self, addresses: Sequence[str], verify: ssl.SSLContext) -> None:
        self._addresses = addresses
        # No connection is used twice. The transport knows them by network address only, so another name at the same
        # address would get one whose certificate was checked for the first name.
        limits = httpx.Limits(max_keepalive_connections=0)
        self._transport = httpx.AsyncHTTPTransport(verify=verify, trust_env=False, limits=limits)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        name = request.url.raw_host.decode("ascii")
        failed: httpx.TransportError = httpx.ConnectError("there is no address to connect to")
        for address in self._addresses:
            to_address = httpx.Request(
                request.method,
                request.url.copy_with(host=address),
                # The Host header in here is the real name's.
                headers=request.headers,
                stream=request.stream,
                # For the server to choose its certificate by, and for us to check it by.
                extensions={**request.extensions, "sni_hostname": name},
            )
            try:
                return await self._transport.handle_async_request(to_address)
            except (httpx.ConnectError, httpx.ConnectTimeout) as error:
                failed = error
        raise failed

    async def aclose(self) -> None:
        await self._transport.aclose()


@cache
def _trusted() -> ssl.SSLContext:
    return httpx.create_ssl_context(trust_env=False)
