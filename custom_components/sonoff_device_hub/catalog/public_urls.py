"""Constrain connections to public addresses for catalog-provided URLs."""

from ipaddress import ip_address, ip_network
import socket
from urllib.parse import urlsplit

from aiohttp import TCPConnector
from aiohttp.resolver import ThreadedResolver

from ..runtime.const import PAGES_BASE_URL


# Clash, Surge and similar proxies answer DNS with this benchmark range.
_FAKE_IP = ip_network("198.18.0.0/15")


def _connectable(address) -> bool:
    """Allow a public address or the virtual address used by a local fake-IP proxy."""
    return address.is_global or (address.version == 4 and address in _FAKE_IP)


class PublicResolver(ThreadedResolver):
    """Validate the same address records used by the actual TLS connection."""

    async def resolve(self, host, port=0, family=socket.AF_INET):
        """Reject a host if any returned address is a private or local destination."""
        addresses = await super().resolve(host, port, family)
        for entry in addresses:
            address = ip_address(entry["host"])
            if address.is_multicast or not _connectable(address):
                raise OSError("non-public address")
        return addresses


def public_connector(url: str = "", *, official: bool = False) -> TCPConnector:
    """Filter editable origins and retain system DNS for predefined official hosts."""
    if official and urlsplit(url).hostname in {
        urlsplit(PAGES_BASE_URL).hostname, "raw.githubusercontent.com", "github.com",
    }:
        # Fixed HTTPS publishers also work on networks with a trusted fake-IP DNS proxy.
        return TCPConnector()
    return TCPConnector(resolver=PublicResolver())
