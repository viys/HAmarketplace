"""Constrain connections to public addresses for catalog-provided URLs."""

from ipaddress import ip_address, ip_network
import socket
from urllib.parse import urlsplit

from aiohttp import TCPConnector
from aiohttp.resolver import ThreadedResolver

from ..runtime.const import PAGES_BASE_URL


# Clash, Surge and similar proxies answer DNS with this benchmark range.
_FAKE_IP = ip_network("198.18.0.0/15")


class FakeIpBlocked(OSError):
    """DNS returned proxy addresses that require explicit administrator consent."""


class PublicResolver(ThreadedResolver):
    """Validate the same address records used by the actual TLS connection."""

    def __init__(self, *, allow_fake_ip: bool = False) -> None:
        """Limit proxy DNS acceptance to the requesting custom source."""
        super().__init__()
        # Never share an opt-in between connections to different sources.
        self.allow_fake_ip = allow_fake_ip

    async def resolve(self, host, port=0, family=socket.AF_INET):
        """Reject a host if any returned address is a private or local destination."""
        addresses = await super().resolve(host, port, family)
        blocked = False
        for entry in addresses:
            address = ip_address(entry["host"])
            if address in _FAKE_IP:
                blocked = not self.allow_fake_ip
            elif address.is_multicast or not address.is_global:
                raise OSError("non-public address")
        # Never suggest enabling Fake-IP when another address would still be denied.
        if blocked:
            raise FakeIpBlocked("non-public address")
        return addresses


def public_connector(url: str = "", *, official: bool = False, allow_fake_ip: bool = False) -> TCPConnector:
    """Filter editable origins and retain system DNS for predefined official hosts."""
    if official and urlsplit(url).hostname in {
        urlsplit(PAGES_BASE_URL).hostname, "raw.githubusercontent.com", "github.com",
    }:
        # Fixed HTTPS publishers also work on networks with a trusted fake-IP DNS proxy.
        return TCPConnector()
    return TCPConnector(resolver=PublicResolver(allow_fake_ip=allow_fake_ip))
