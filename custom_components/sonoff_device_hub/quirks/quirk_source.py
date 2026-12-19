"""Download a catalog quirk from its announced URL."""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from aiohttp import ClientError, ClientSession, ClientTimeout, DummyCookieJar

from ..catalog.catalog_contract import validate_public_url
from ..catalog.registry_schema import is_semver
from ..catalog.public_urls import public_connector

MAX_ARTIFACT_BYTES = 2 * 1024 * 1024
SOURCE_TIMEOUT = 60
_EXTENSION_ID = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


class QuirkSourceError(ValueError):
    """Safe failure while resolving a quirk script."""


def quirk_extension_id(value: str) -> str:
    """Require a catalog quirk id."""
    if not _EXTENSION_ID.fullmatch(value):
        raise QuirkSourceError("invalid_source_path")
    return value


def quirk_dirs_in_catalog(catalog: dict) -> set[str]:
    """Unique quirk ids listed on catalog devices."""
    return {
        quirk_id
        for device in catalog.get("devices", [])
        for quirk_id in device.get("quirks", [])
    }


async def _fetch_raw(
    url: str, *, max_bytes: int, json_body: bool, host: str | None = "raw.githubusercontent.com",
    official: bool = False, allow_fake_ip: bool = False,
) -> bytes:
    """Read an artifact from the caller's fixed host without following redirects."""
    try:
        validate_public_url(url)
    except ValueError as error:
        raise QuirkSourceError("unsafe_artifact_source") from error
    if host is not None and urlsplit(url).netloc != host:
        raise QuirkSourceError("unsafe_artifact_source")
    headers = {
        "Accept": "application/json" if json_body else "application/octet-stream",
        "Accept-Encoding": "identity",
    }
    try:
        async with ClientSession(
            timeout=ClientTimeout(total=SOURCE_TIMEOUT), trust_env=False,
            cookie_jar=DummyCookieJar(), auto_decompress=False,
            connector=public_connector(url, official=official, allow_fake_ip=allow_fake_ip),
        ) as session:
            async with session.get(url, headers=headers, allow_redirects=False) as response:
                if response.status != 200:
                    raise QuirkSourceError("artifact_unavailable")
                if response.headers.get("Content-Encoding", "identity").lower() != "identity":
                    raise QuirkSourceError("artifact_unavailable")
                if response.content_length is not None and response.content_length > max_bytes:
                    raise QuirkSourceError("too_large")
                body = bytearray()
                async for chunk in response.content.iter_chunked(64 * 1024):
                    if len(body) + len(chunk) > max_bytes:
                        raise QuirkSourceError("too_large")
                    body.extend(chunk)
    except (TimeoutError, ClientError, OSError) as error:
        raise QuirkSourceError("artifact_unavailable") from error
    raw = bytes(body)
    if not raw:
        raise QuirkSourceError("artifact_unavailable")
    return raw


async def fetch_published_quirk(extension_id: str, entry: dict, *, official: bool = False, allow_fake_ip: bool = False) -> tuple[str, bytes]:
    """Fetch the quirk file announced by version and download_url."""
    version = entry.get("version")
    url = entry.get("download_url")
    if (
        not _EXTENSION_ID.fullmatch(extension_id)
        or not isinstance(version, str)
        or not is_semver(version)
        or not isinstance(url, str)
    ):
        raise QuirkSourceError("invalid_source_path")
    raw = await _fetch_raw(url, max_bytes=MAX_ARTIFACT_BYTES, json_body=False, host=None, official=official,
                           allow_fake_ip=allow_fake_ip)
    return extension_id, raw
