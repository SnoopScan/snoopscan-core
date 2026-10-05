"""Who is really connecting: the one client address a per-visitor limit may key on.

Anything keyed on a client address is only as good as the address. Two ways
it goes wrong, both silent:

1. Behind a CDN or a reverse proxy the socket peer is the PROXY, so every
   visitor lands in one bucket and the first caller of the day spends it.
2. Trusting a forwarded header from anyone lets each request name its own
   address, so a per-visitor limit is a per-request one: rotate the header,
   reset the limit.

So this module never reads `X-Forwarded-For` or `X-Real-IP` itself. The peer
it starts from is `scope["client"]`, which the ASGI server has already
rewritten from a forwarded header ONLY when the connection came from a proxy
it was told to trust (uvicorn's `--forwarded-allow-ips`, loopback by default;
a reverse proxy on loopback appends the address IT saw, and uvicorn takes the
rightmost untrusted entry, so a client-written prefix is never chosen). The
only header read here is `CF-Connecting-IP`, and only when the peer itself is
inside Cloudflare's published ranges — a direct caller sending it is ignored.

IPv6 is keyed on its /64. One host is routinely handed a whole /64, so keying
on the full address would give a single machine 2^64 allowances.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
from typing import Any

from starlette.requests import Request

# Cloudflare's published edge ranges (https://www.cloudflare.com/ips-v4 and
# /ips-v6). Re-fetch rather than edit by hand; a range
# missing here only means that edge's visitors are keyed on the edge address,
# a range wrongly added lets its owner name any address.
CLOUDFLARE_RANGES: tuple[str, ...] = (
    "173.245.48.0/20",
    "103.21.244.0/22",
    "103.22.200.0/22",
    "103.31.4.0/22",
    "141.101.64.0/18",
    "108.162.192.0/18",
    "190.93.240.0/20",
    "188.114.96.0/20",
    "197.234.240.0/22",
    "198.41.128.0/17",
    "162.158.0.0/15",
    "104.16.0.0/13",
    "104.24.0.0/14",
    "172.64.0.0/13",
    "131.0.72.0/22",
    "2400:cb00::/32",
    "2606:4700::/32",
    "2803:f800::/32",
    "2405:b500::/32",
    "2405:8100::/32",
    "2a06:98c0::/29",
    "2c0f:f248::/32",
)
_CDN_NETWORKS = tuple(ipaddress.ip_network(r) for r in CLOUDFLARE_RANGES)

CDN_CLIENT_HEADER = "cf-connecting-ip"


def _parse(value: str | None) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    if not value:
        return None
    try:
        return ipaddress.ip_address(value.strip())
    except ValueError:
        return None


def _from_cdn(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return any(addr.version == net.version and addr in net for net in _CDN_NETWORKS)


def client_ip(request: Request | Any) -> str:
    """The real client address for this request, as a string.

    Falls back to "unknown" when the server gave no peer at all (a test
    transport can), which then shares one bucket — the safe direction.
    """
    client = getattr(request, "client", None)
    peer = _parse(client.host if client else None)
    if peer is None:
        return "unknown"
    if _from_cdn(peer):
        forwarded = _parse(request.headers.get(CDN_CLIENT_HEADER))
        if forwarded is not None:
            peer = forwarded
    return str(peer)


def visitor_key(ip: str) -> str:
    """The unit a per-visitor limit counts: the address, or its /64 for IPv6."""
    addr = _parse(ip)
    if addr is None:
        return ip
    if addr.version == 6:
        mapped = addr.ipv4_mapped
        if mapped is not None:
            return str(mapped)
        return str(ipaddress.ip_network(f"{addr}/64", strict=False))
    return str(addr)


def hashed_visitor(ip: str, salt: str) -> str:
    """A keyed hash of the visitor, so no raw address is ever stored or logged."""
    digest = hmac.new(salt.encode("utf-8"), visitor_key(ip).encode("utf-8"), hashlib.sha256)
    return digest.hexdigest()[:32]
