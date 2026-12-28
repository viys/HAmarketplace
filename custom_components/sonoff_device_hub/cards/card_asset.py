"""Read packaged Dashboard module bytes and publish content-addressed local copies."""

from hashlib import sha256
from hmac import compare_digest
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from ..runtime.const import DOMAIN
from ..catalog.registry_schema import CatalogError

CARD_PREFIX = f"/{DOMAIN}_cards"
MAX_CARD_BYTES = 1024 * 1024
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


async def resolve_candidate(card: dict) -> dict:
    """Read the packaged SONOFF module and measure its digest."""
    asset = card_asset_name(card)
    if not _ASSET.fullmatch(asset):
        raise CardError("card_source_invalid")
    package = card.get("package")
    path = card.get("download_url")
    if package is None or not isinstance(path, str):
        raise CardError("card_source_invalid")
    try:
        raw = package.read(path)
    except (CatalogError, KeyError, TypeError, AttributeError) as error:
        raise CardError("card_source_invalid") from error
    digest = sha256(raw).hexdigest()
    tag = card["version"]
    if _blocked(card, tag, digest):
        raise CardError("card_incompatible")
    return {
        "tag": tag, "sha256": digest, "asset": asset, "raw": raw,
        "sequence": 1, "withdrawn": False,
    }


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
