"""Fetch Dashboard module bytes and publish content-addressed local copies."""

from hashlib import sha256
from hmac import compare_digest
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from urllib.parse import urljoin, urlsplit

from aiohttp import ClientError, ClientSession, ClientTimeout, DummyCookieJar

from ..catalog.catalog_contract import validate_public_url
from ..runtime.const import DOMAIN
from ..catalog.public_urls import public_connector

CARD_PREFIX = f"/{DOMAIN}_cards"
MAX_CARD_BYTES = 1024 * 1024
_RELEASE_HOST = "release-assets.githubusercontent.com"
_USER_AGENT = "SONOFF-Device-Hub"
_TAG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_ASSET = re.compile(r"^[a-z0-9][a-z0-9._-]{0,95}\.js$")


class CardError(ValueError):
    """A card lifecycle error with a fixed, safe UI code."""


def card_asset_name(card: dict) -> str:
    """Default module filename is ``{id}.js`` unless overridden."""
    if url := card.get("download_url"):
        return urlsplit(url).path.rsplit("/", 1)[-1]
    return str(card.get("asset") or f"{card['id']}.js")


def asset_url(card_id: str, release: dict) -> str:
    """Use a content-addressed local URL for each installed digest."""
    return f"{CARD_PREFIX}/{card_id}/{release['sha256']}/{release['asset']}"


def _blocked(card: dict, tag: str, digest: str) -> bool:
    return tag in set(card.get("blocked_tags") or ()) or digest in set(card.get("blocked_sha256") or ())


async def _session_get(session: ClientSession, url: str, *, allow_redirects: bool = False):
    return session.get(url, allow_redirects=allow_redirects)


async def _read_body(response) -> bytes:
    """Bound streamed bytes without digest verification."""
    if response.status != 200:
        raise CardError("card_download_failed")
    if (
        response.headers.get("Content-Encoding", "identity").lower() != "identity"
        or (response.content_length is not None and response.content_length > MAX_CARD_BYTES)
    ):
        raise CardError("card_digest_mismatch")
    data = bytearray()
    async for chunk in response.content.iter_chunked(64 * 1024):
        if len(data) + len(chunk) > MAX_CARD_BYTES:
            raise CardError("card_digest_mismatch")
        data.extend(chunk)
    raw = bytes(data)
    if not raw:
        raise CardError("card_digest_mismatch")
    return raw


def _tag_from_release_url(url: str, repository: str) -> str:
    """Best-effort tag from a release download or CDN path; fall back to ``latest``."""
    match = re.search(rf"/{re.escape(repository)}/releases/download/([^/]+)/", url)
    if match and _TAG.fullmatch(match.group(1)):
        return match.group(1)
    match = re.search(r"/download/([^/]+)/", url)
    if match and _TAG.fullmatch(match.group(1)):
        return match.group(1)
    return "latest"


def _github_download_hop(url: str, repository: str, asset: str) -> str | None:
    """Accept one github.com releases/download hop; return its tag when valid."""
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc != "github.com" or parsed.query or parsed.fragment:
        return None
    prefix = f"/{repository}/releases/download/"
    if not parsed.path.startswith(prefix):
        return None
    parts = parsed.path[len(prefix):].split("/")
    if len(parts) != 2 or parts[1] != asset or not _TAG.fullmatch(parts[0]):
        return None
    return parts[0]


async def _fetch_github_release_asset(
    session: ClientSession, start_url: str, repository: str, asset: str,
) -> tuple[str, bytes]:
    """Follow latest→tag and tag→CDN hops, then read bytes from the release CDN."""
    url = start_url
    pinned = _github_download_hop(start_url, repository, asset)
    tag: str | None = pinned
    for _ in range(3):
        async with session.get(url, allow_redirects=False) as response:
            if response.status not in (301, 302, 303, 307, 308):
                raise CardError("card_download_failed")
            destination = urljoin(url, response.headers.get("Location", ""))
            parsed = urlsplit(destination)
            if parsed.scheme != "https" or parsed.fragment:
                raise CardError("card_source_invalid")
            if parsed.netloc == _RELEASE_HOST:
                if tag is None:
                    tag = _tag_from_release_url(destination, repository)
                async with session.get(destination, allow_redirects=False) as body:
                    return tag or "latest", await _read_body(body)
            hop_tag = _github_download_hop(destination, repository, asset)
            if hop_tag is None or (pinned is not None and hop_tag != pinned):
                raise CardError("card_source_invalid")
            tag = hop_tag
            url = destination
    raise CardError("card_download_failed")


async def _fetch_catalog_card(session: ClientSession, card: dict) -> tuple[str, bytes]:
    """Use the announced URL and follow only the GitHub release CDN redirect."""
    url = card.get("download_url")
    if not url:
        raise CardError("card_incompatible")
    try:
        validate_public_url(url)
        parsed = urlsplit(url)
        tag = card["version"]
        is_release = parsed.hostname == "github.com" and "/releases/download/" in parsed.path
        async with session.get(url, allow_redirects=False) as response:
            if is_release and response.status in (301, 302, 303, 307, 308):
                target = urljoin(url, response.headers.get("Location", ""))
                validate_public_url(target)
                if urlsplit(target).hostname != _RELEASE_HOST:
                    raise CardError("card_source_invalid")
                async with session.get(target, allow_redirects=False) as asset:
                    return parsed.path.rsplit("/", 2)[-2], await _read_body(asset)
            raw = await _read_body(response)
        return tag, raw
    except CardError:
        raise
    except ValueError as error:
        raise CardError("card_source_invalid") from error


async def resolve_candidate(card: dict) -> dict:
    """Download the selected release or Extensions asset and measure its digest."""
    asset = card_asset_name(card)
    if not _ASSET.fullmatch(asset):
        raise CardError("card_source_invalid")
    if package := card.get("package"):
        # Use only validated, private package bytes and the existing content-addressed installer.
        raw = package.read(card["download_url"])
        return {"tag": card["version"], "sha256": sha256(raw).hexdigest(), "asset": asset,
                "raw": raw, "sequence": 1, "withdrawn": False}
    source = card["source"]
    try:
        async with ClientSession(
            timeout=ClientTimeout(total=20), trust_env=False, cookie_jar=DummyCookieJar(),
            auto_decompress=False,
            headers={"Accept-Encoding": "identity", "User-Agent": _USER_AGENT},
            **({"connector": public_connector(card["download_url"] or "", official=card.get("official_origin", False),
                                               allow_fake_ip=card.get("allow_fake_ip", False))}
               if "download_url" in card else {}),
        ) as session:
            if card.get("download_url"):
                tag, raw = await _fetch_catalog_card(session, card)
            elif source == "github_release":
                if "release" in card:
                    release = card["release"]
                    if not release:
                        raise CardError("card_incompatible")
                    url = release["url"]
                    if _github_download_hop(url, card["repository"], asset) != release["tag"]:
                        raise CardError("card_source_invalid")
                else:
                    url = f"https://github.com/{card['repository']}/releases/latest/download/{asset}"
                tag, raw = await _fetch_github_release_asset(
                    session, url, card["repository"], asset,
                )
            else:
                raise CardError("card_source_invalid")
    except (ClientError, TimeoutError, OSError) as error:
        raise CardError("card_download_failed") from error

    digest = sha256(raw).hexdigest()
    if _blocked(card, tag, digest):
        raise CardError("card_incompatible")
    return {
        "tag": tag, "sha256": digest, "asset": asset, "raw": raw,
        "sequence": 1, "withdrawn": False,
    }


async def fetch_release(card: dict, release: dict) -> bytes:
    """Re-fetch bytes for an already chosen candidate and verify the digest."""
    asset = release["asset"]
    source = card["source"]
    try:
        async with ClientSession(
            timeout=ClientTimeout(total=20), trust_env=False, cookie_jar=DummyCookieJar(),
            auto_decompress=False,
            headers={"Accept-Encoding": "identity", "User-Agent": _USER_AGENT},
        ) as session:
            if card.get("download_url"):
                async with session.get(card["download_url"], allow_redirects=False) as response:
                    raw = await _read_body(response)
            elif source == "github_release":
                url = (
                    f"https://github.com/{card['repository']}/releases/download/"
                    f"{release['tag']}/{asset}"
                )
                _, raw = await _fetch_github_release_asset(
                    session, url, card["repository"], asset,
                )
            else:
                raise CardError("card_source_invalid")
    except (ClientError, TimeoutError, OSError) as error:
        raise CardError("card_download_failed") from error
    return _require_digest(raw, release["sha256"])


def _require_digest(raw: bytes, digest: str) -> bytes:
    if not compare_digest(sha256(raw).hexdigest(), digest):
        raise CardError("card_digest_mismatch")
    return raw


def owned_file(root: Path, url: str) -> Path:
    """Resolve a Hub-managed asset URL without following links outside its root."""
    relative = url.removeprefix(f"{CARD_PREFIX}/")
    if relative == url or not relative or ".." in Path(relative).parts:
        raise CardError("card_ownership_conflict")
    root_resolved = root.resolve()
    target = (root_resolved / relative).resolve()
    if target == root_resolved or not target.is_relative_to(root_resolved):
        raise CardError("card_ownership_conflict")
    return target


def verify_file(root: Path, url: str, release: dict) -> bool:
    """Check that the active local resource still refers to installed bytes."""
    path = owned_file(root, url)
    try:
        with path.open("rb") as file:
            found = file.read(MAX_CARD_BYTES + 1)
    except FileNotFoundError:
        return False
    return 0 < len(found) <= MAX_CARD_BYTES and compare_digest(sha256(found).hexdigest(), release["sha256"])


def write_asset(root: Path, url: str, release: dict, raw: bytes) -> None:
    """Atomically publish an immutable asset without replacing an unrelated file."""
    if not 0 < len(raw) <= MAX_CARD_BYTES or not compare_digest(sha256(raw).hexdigest(), release["sha256"]):
        raise CardError("card_digest_mismatch")
    target = owned_file(root, url)
    if target.exists():
        if verify_file(root, url, release):
            return
        raise CardError("card_ownership_conflict")
    target.parent.mkdir(parents=True, exist_ok=True)
    stage = None
    try:
        with NamedTemporaryFile(dir=target.parent, prefix=".card-", delete=False) as file:
            stage = Path(file.name)
            file.write(raw)
            file.flush()
            os.fsync(file.fileno())
        try:
            os.link(stage, target)
        except OSError:
            # Windows often disallows hard links; atomic replace still keeps one digest path.
            os.replace(stage, target)
            stage = None
    finally:
        if stage is not None:
            stage.unlink(missing_ok=True)
