"""Shared bounded HTTP rules for every direct research source adapter."""

from __future__ import annotations

from ipaddress import ip_address
from urllib.parse import urljoin, urlparse

import httpx

from salience.research.contracts import (
    SourceOutOfReach,
    NetworkScopeDenied,
    SourceFetchError,
    SourceFetchRequest,
)


NOT_A_FEED = "gave something that is not a feed"


def assert_network_scope(
    url: str,
    allowed_domains: frozenset[str],
    *,
    allow_private_network: bool = False,
) -> None:
    parsed = urlparse(url)
    hostname = parsed.hostname
    if parsed.scheme != "https" or not hostname or hostname not in allowed_domains:
        raise NetworkScopeDenied(f"research URL is outside the configured network scope: {url}")
    try:
        address = ip_address(hostname)
    except ValueError:
        return
    if not allow_private_network and (
        address.is_loopback
        or address.is_private
        or address.is_link_local
        or address.is_multicast
        or address.is_unspecified
        or address.is_reserved
    ):
        raise NetworkScopeDenied("research URL targets a private network address")


async def bounded_get(
    client: httpx.AsyncClient,
    request: SourceFetchRequest,
    *,
    accepted_content_types: frozenset[str],
    identity: str | None = None,
) -> httpx.Response:
    """`identity` says who asks, for a site that answers nobody who does not say."""
    assert_network_scope(request.url, request.allowed_domains)
    async with client.stream(
        "GET",
        request.url,
        follow_redirects=False,
        timeout=request.timeout_seconds,
        headers={"User-Agent": identity} if identity else None,
    ) as response:
        if response.is_redirect:
            location = response.headers.get("location")
            if location:
                assert_network_scope(urljoin(request.url, location), request.allowed_domains)
            raise SourceFetchError(
                "redirected source fetches require an explicit configured URL",
                says="sends on to another address, which has to be set instead",
            )
        if response.is_error:
            passes = response.status_code >= 500 or response.status_code in (408, 429)
            failure = SourceOutOfReach if passes else SourceFetchError
            raise failure(
                f"source request failed with HTTP {response.status_code}",
                says=f"answered with an error (HTTP {response.status_code})",
            )
        content_type = response.headers.get("content-type", "").split(";", 1)[0].lower()
        if content_type and content_type not in accepted_content_types:
            raise SourceFetchError(f"unexpected source content type: {content_type}", says=NOT_A_FEED)

        body = bytearray()
        async for chunk in response.aiter_bytes():
            if len(body) + len(chunk) > request.max_response_bytes:
                raise SourceFetchError(
                    "source response exceeded configured byte limit", says="gave more than is read at once"
                )
            body.extend(chunk)

        # Restore transport headers after constructing the already decoded body.
        buffered = httpx.Response(
            response.status_code,
            content=bytes(body),
            request=response.request,
            extensions=response.extensions,
            default_encoding=response.default_encoding,
        )
        buffered.headers = response.headers
        return buffered


def rate_limit_metadata(response: httpx.Response) -> dict[str, str]:
    retry_after = response.headers.get("retry-after")
    return {"retry_after": retry_after} if retry_after else {}
