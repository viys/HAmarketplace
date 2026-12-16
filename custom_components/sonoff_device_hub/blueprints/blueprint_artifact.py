"""Validate one automation blueprint before it can reach the HA loader."""

import asyncio
from hashlib import sha256
from hmac import compare_digest
import re
from typing import Any
from urllib.parse import urlsplit

from aiohttp import ClientError, ClientResponse, ClientSession, ClientTimeout, DummyCookieJar
from homeassistant.components.automation.config import AUTOMATION_BLUEPRINT_SCHEMA
from homeassistant.components.blueprint import Blueprint
from homeassistant.components.blueprint.errors import BlueprintException
from homeassistant.util import yaml as ha_yaml
import yaml

from ..catalog.extensions_source import ExtensionsSource
from ..catalog.registry_schema import is_semver


MAX_ARTIFACT_BYTES = 1024 * 1024
MAX_YAML_DEPTH = 40
MAX_YAML_NODES = 20_000
ARTIFACT_TIMEOUT = 20
_ASSET_FILE = re.compile(r"[A-Za-z0-9_]+(?:/[A-Za-z0-9._-]+)+\.ya?ml")


class ArtifactError(ValueError):
    """A fixed error code safe to return without blueprint content."""


def check_blueprint_source(
    url: str,
    source_path: str | None = None,
    source: ExtensionsSource | None = None,
) -> None:
    """Permit only raw YAML from the configured curated repository/ref."""
    try:
        configured = source or ExtensionsSource.from_entry(None)
        path = source_path
        if path is None:
            marker = f"/{configured.repository}/{configured.ref}/"
            parsed = urlsplit(url)
            if marker not in parsed.path:
                raise ArtifactError("unsafe_artifact_source")
            path = parsed.path.split(marker, 1)[1]
        expected = configured.blueprint_url(path)
        parsed = urlsplit(url)
        if (
            parsed.scheme != "https"
            or parsed.netloc != "raw.githubusercontent.com"
            or url != expected
            or not _ASSET_FILE.fullmatch(path)
            or any(part in {".", ".."} for part in path.split("/"))
            or parsed.query
            or parsed.fragment
        ):
            raise ArtifactError("unsafe_artifact_source")
    except ValueError as error:
        if isinstance(error, ArtifactError):
            raise
        raise ArtifactError("unsafe_artifact_source") from None


async def download_blueprint(
    url: str,
    size: int | None = None,
    source_path: str | None = None,
    source: ExtensionsSource | None = None,
) -> bytes:
    """Download a bounded configured-tree artifact without credentials or cookies.

    When size is None, accept any body up to MAX_ARTIFACT_BYTES (live tree fetch).
    """
    check_blueprint_source(url, source_path, source)
    if size is not None and not 0 < size <= MAX_ARTIFACT_BYTES:
        raise ArtifactError("size_mismatch")
    headers = {"Accept": "application/octet-stream", "Accept-Encoding": "identity"}
    try:
        async with asyncio.timeout(ARTIFACT_TIMEOUT), ClientSession(
            timeout=ClientTimeout(total=ARTIFACT_TIMEOUT), trust_env=False,
            cookie_jar=DummyCookieJar(), auto_decompress=False,
        ) as session:
            async with session.get(url, headers=headers, allow_redirects=False) as response:
                if response.status != 200:
                    raise ArtifactError("artifact_unavailable")
                return await _read_body(response, size)
    except (TimeoutError, ClientError, OSError):
        raise ArtifactError("artifact_unavailable") from None
    except ValueError as error:
        if isinstance(error, ArtifactError):
            raise
        raise ArtifactError("unsafe_artifact_source") from None


async def _read_body(response: ClientResponse, expected_size: int | None) -> bytes:
    """Read bounded bytes; exact size when declared, otherwise up to the max."""
    if response.status != 200 or response.headers.get("Content-Encoding", "identity").lower() != "identity":
        raise ArtifactError("artifact_unavailable")
    limit = expected_size if expected_size is not None else MAX_ARTIFACT_BYTES
    if expected_size is not None and response.content_length is not None and response.content_length != expected_size:
        raise ArtifactError("size_mismatch")
    if expected_size is None and response.content_length is not None and response.content_length > MAX_ARTIFACT_BYTES:
        raise ArtifactError("size_mismatch")
    raw = bytearray()
    async for chunk in response.content.iter_chunked(64 * 1024):
        if len(raw) + len(chunk) > limit:
            raise ArtifactError("size_mismatch")
        raw.extend(chunk)
    if expected_size is not None and len(raw) != expected_size:
        raise ArtifactError("size_mismatch")
    if not raw:
        raise ArtifactError("artifact_unavailable")
    return bytes(raw)


class _BlueprintLoader(yaml.SafeLoader):
    """Parse ordinary YAML and allow only Home Assistant's local input tag."""

    def __init__(self, text: str) -> None:
        """Initialize per-document parsing limits."""
        super().__init__(text)
        self.depth = 0
        self.nodes = 0

    def compose_node(self, parent: Any, index: Any) -> yaml.Node:
        """Reject aliases and bound the number and depth of YAML nodes."""
        if self.check_event(yaml.AliasEvent):
            raise ArtifactError("unsafe_artifact")
        self.nodes += 1
        self.depth += 1
        try:
            if self.depth > MAX_YAML_DEPTH or self.nodes > MAX_YAML_NODES:
                raise ArtifactError("unsafe_artifact")
            return super().compose_node(parent, index)
        finally:
            self.depth -= 1

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict:
        """Accept only unique string keys before the document reaches HA."""
        items = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, str) or key in items:
                raise ArtifactError("unsafe_artifact")
            items[key] = self.construct_object(value_node, deep=deep)
        return items


def _construct_input(loader: _BlueprintLoader, node: yaml.ScalarNode) -> Any:
    """Use HA's own input value so native blueprint validation can resolve it."""
    return ha_yaml.Input(loader.construct_scalar(node))


# File includes, HA secrets and Python object tags are deliberately absent.
_BlueprintLoader.add_constructor("!input", _construct_input)


def verify_blueprint(raw: bytes, *, size: int, digest: str) -> Blueprint:
    """Match the catalog's original bytes, then apply Home Assistant validation."""
    if len(raw) != size or not 0 < size <= MAX_ARTIFACT_BYTES:
        raise ArtifactError("size_mismatch")
    if not compare_digest(sha256(raw).hexdigest(), digest):
        raise ArtifactError("hash_mismatch")
    try:
        content = yaml.load(raw.decode("utf-8"), Loader=_BlueprintLoader)
        if not isinstance(content, dict):
            raise ArtifactError("unsafe_artifact")
        blueprint = Blueprint(content, expected_domain="automation", schema=AUTOMATION_BLUEPRINT_SCHEMA)
    except (UnicodeError, yaml.YAMLError, BlueprintException, RecursionError):
        raise ArtifactError("unsafe_artifact") from None
    return blueprint


_DESCRIPTION_VERSION = re.compile(
    r"(?m)^[ \t]*version:[ \t]*['\"]?(\d+\.\d+\.\d+)['\"]?[ \t]*$",
)


def blueprint_hub_version(raw: bytes) -> str | None:
    """Read Hub SemVer from one ``version:`` line in ``blueprint.description``.

    Official import keeps description text and drops YAML comments. Put the
    line in its own paragraph so a folded description does not join it to the
    prose::

        version: 1.0.0
    """
    try:
        document = yaml.load(raw.decode("utf-8"), Loader=_BlueprintLoader)
    except (UnicodeError, yaml.YAMLError, RecursionError, ArtifactError):
        return None
    if not isinstance(document, dict):
        return None
    metadata = document.get("blueprint")
    if not isinstance(metadata, dict):
        return None
    description = metadata.get("description")
    if not isinstance(description, str):
        return None
    matches = _DESCRIPTION_VERSION.findall(description)
    if len(matches) != 1:
        return None
    version = matches[0]
    return version if is_semver(version) else None
