"""Read the fixed C1 catalog and atomically retain its last valid snapshot."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from time import monotonic
from uuid import uuid4

from aiohttp import ClientError, ClientSession, ClientTimeout, DummyCookieJar
from homeassistant.core import HomeAssistant

from .catalog_contract import validate_public_url
from ..runtime.const import CONF_CATALOG_MODE, DOMAIN
from ..runtime.events import EventLog, SAFE_ERRORS
from .extensions_source import ExtensionsSource, SourceError
from .public_urls import FakeIpBlocked, public_connector
from .registry_schema import CatalogError, MAX_BODY, SHA256, validate_catalog_bundle
from .local_package import (
    MAX_UPLOAD, PUBLIC, Package, async_ensure_local, atomic_file, check_static, parse_package, publish,
)

HTTP_TIMEOUT = 20
MAX_HISTORY = 10_000
MAX_CACHE = 5 * MAX_BODY
FRESH_FOR = timedelta(hours=24)
MANUAL_COOLDOWN = 10
_ETAG = re.compile(r'(?:W/)?"[\x21\x23-\x7e]{0,254}"')
_USER_AGENT = "SONOFF-Device-Hub"
_LOCAL_FILENAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,100}\.json")
_PASTED_SOURCE = "local:pasted"
_BUNDLED_SOURCE = "bundled"


def bundled_archive_path() -> Path:
    """Return the extensions archive shipped inside the Hub integration."""
    return Path(__file__).resolve().parents[1] / "bundled" / "extensions.zip"


def read_bundled_package() -> Package:
    """Load and validate the Hub's shipped extensions archive."""
    path = bundled_archive_path()
    if not path.is_file():
        raise CatalogError("package_invalid")
    return parse_package(path.read_bytes())


def pasted_package_paths(raw: bytes) -> bool:
    """Detect archive-relative resource paths that belong in a Local ZIP."""
    try:
        document = json.loads(raw)
    except (UnicodeError, json.JSONDecodeError, ValueError):
        return False
    if not isinstance(document, dict):
        return False
    devices = document.get("devices")
    if isinstance(devices, list) and any(
        isinstance(item, dict) and isinstance(item.get("image"), str) and "://" not in item["image"]
        for item in devices
    ):
        return True
    for kind, field in (("blueprints", "import_url"), ("quirks", "download_url"), ("dashboard", "download_url")):
        entries = document.get(kind)
        if not isinstance(entries, dict):
            continue
        for entry in entries.values():
            url = entry.get(field) if isinstance(entry, dict) else None
            if isinstance(url, str) and "://" not in url:
                return True
    return False


def _cache_path(base: Path, source_key: str) -> Path:
    """Cache file for one source, beside the base catalog path."""
    return base.with_suffix(f".catalog-{sha256(source_key.encode()).hexdigest()[:24]}")


@dataclass(frozen=True)
class Response:
    """The only HTTP metadata retained by the catalog client."""

    status: int
    etag: str | None = None
    body: bytes = b""


@dataclass(frozen=True)
class CachedCatalog:
    """An immutable disk and in-memory commit of catalog state."""

    raw: bytes
    data: dict
    etag: str | None
    checked: datetime
    history: dict[str, str]

    @property
    def digest(self) -> str:
        """Identify the exact validated wire bytes."""
        return sha256(self.raw).hexdigest()


async def _fetch_bytes(
    url: str, *, etag: str | None = None, accept: str = "application/json",
    allow_fake_ip: bool = False, official: bool = False,
) -> Response:
    """GET one body without credentials, redirects or compression."""
    headers = {
        "Accept": accept,
        "Accept-Encoding": "identity",
        "User-Agent": _USER_AGENT,
        "Cache-Control": "no-cache",
    }
    if etag is not None:
        headers["If-None-Match"] = etag
    try:
        validate_public_url(url)
    except ValueError as error:
        raise CatalogError("invalid_source_path") from error
    async with ClientSession(
        timeout=ClientTimeout(total=HTTP_TIMEOUT), trust_env=False,
        cookie_jar=DummyCookieJar(), auto_decompress=False,
        connector=public_connector(url, official=official, allow_fake_ip=allow_fake_ip),
    ) as session, session.get(url, headers=headers, allow_redirects=False) as response:
        if response.status != 200:
            return Response(response.status, response.headers.get("ETag"))
        if response.headers.get("Content-Encoding", "identity").lower() != "identity":
            raise CatalogError("unexpected_encoding")
        if response.content_length is not None and response.content_length > MAX_BODY:
            raise CatalogError("too_large")
        body = bytearray()
        async for chunk in response.content.iter_chunked(64 * 1024):
            if len(body) + len(chunk) > MAX_BODY:
                raise CatalogError("too_large")
            body.extend(chunk)
        return Response(response.status, response.headers.get("ETag"), bytes(body))


async def _fetch_json(url: str, *, etag: str | None = None, allow_fake_ip: bool = False, official: bool = False) -> Response:
    """GET one JSON document without credentials, redirects or compression."""
    return await _fetch_bytes(url, etag=etag, accept="application/json",
                              allow_fake_ip=allow_fake_ip, official=official)


def read_local_catalog(hass: HomeAssistant, filename: str) -> bytes:
    """Read a bounded catalog from the HA config subtree, resolving symlinks first."""
    if not _LOCAL_FILENAME.fullmatch(filename):
        raise CatalogError("invalid_source_path")
    config = Path(hass.config.path()).resolve()
    expected = config / DOMAIN / "catalogs"
    path = (expected / filename).resolve()
    if not path.is_relative_to(expected) or not path.is_file():
        raise CatalogError("artifact_unavailable")
    with path.open("rb") as stream:
        return stream.read(MAX_BODY + 1)


class Registry:
    """Own refresh and lifecycle of one active HA config entry."""

    def __init__(
        self, hass: HomeAssistant, cache_path: Path, events: EventLog,
        fetch: Callable[[str | None], Awaitable[Response]] | None = None,
        source: ExtensionsSource | None = None,
        catalog_file: str | None = None,
        *, mode: str | None = None, url: str = "", allow_install: bool = False,
    ) -> None:
        """Create an unloaded cache and bind the configured or test transport."""
        self.hass = hass
        self.events = events
        self.source = source or ExtensionsSource.from_entry(None)
        self.catalog_file = catalog_file
        self.base_path = cache_path
        self.mode = mode or "bundled"
        self.allow_fake_ip = False
        self.url = url
        self.developer = False
        self.allow_install = self.mode in {"bundled", "package", "official"} or allow_install
        self.source_key = (
            f"local:{catalog_file}" if catalog_file
            else f"package:{self.mode}" if self.mode == "package"
            else _BUNDLED_SOURCE
        )
        self.path = cache_path if not catalog_file and self.mode == "bundled" else _cache_path(cache_path, self.source_key)
        self._fetch_injected = fetch is not None
        self.fetch = fetch
        self.catalog: CachedCatalog | None = None
        self.outcome = "idle"
        self.error: str | None = None
        self._flight: asyncio.Task | None = None
        self._source_lock = asyncio.Lock()
        self.source_generation = 0
        self.package: Package | None = None
        self.imported_at: str | None = None
        # Kept after another source is selected so Local ZIP can still describe the archive.
        self.remembered: Package | None = None
        self.remembered_imported_at: str | None = None
        self.package_dir = cache_path.parent / f"{DOMAIN}.packages"
        self.preview = None
        self._cleanup_timer: asyncio.TimerHandle | None = None
        self.uploading = False
        self.mutation_lock = asyncio.Lock()
        self._last_manual = float("-inf")
        self._untrusted_cache = False
        self._closed = False
        self.after_catalog: Callable[[], Awaitable[None]] | None = None

    def cancel_preview(self, token: str, owner: str | None = None) -> None:
        """Release the matching candidate on cancellation or timeout."""
        # An old expiry callback cannot cancel a newer candidate.
        if self.preview and self.preview[1] == token and (owner is None or self.preview[0] == owner):
            self.preview = None

    def _prune_packages(self, keep: str) -> None:
        """Remove only Hub-named archives from the private directory."""
        # A failed cleanup is retried on the next successful restore or activation.
        try:
            if self.package_dir.is_symlink() or not self.package_dir.is_dir():
                return
            for path in self.package_dir.glob("*.zip"):
                if (path.stem != keep and SHA256.fullmatch(path.stem)
                        and not path.is_symlink() and path.is_file()):
                    path.unlink(missing_ok=True)
        except OSError:
            self.events.record("cache_save_failure", error="cache_write")

    async def _cleanup_packages(self) -> None:
        """Serialize delayed garbage collection with new uploads and source changes."""
        async with self._source_lock:
            # Re-read the active reference after waiting, including when switched away.
            saved = self.package or self.remembered
            if not self._closed and saved:
                await self.hass.async_add_executor_job(self._prune_packages, saved.digest)

    def schedule_package_cleanup(self) -> None:
        """Leave a recovery window for HA's delayed config entry save."""
        if self._cleanup_timer:
            self._cleanup_timer.cancel()
        # Coalesce rapid replacements and retain the last committed archive during a switch.
        self._cleanup_timer = asyncio.get_running_loop().call_later(
            60, lambda: self.hass.async_create_task(self._cleanup_packages()),
        )

    def _restore_package(self, digest: str) -> Package:
        """Revalidate the persisted snapshot before making it visible."""
        if not SHA256.fullmatch(digest):
            raise CatalogError("package_invalid")
        # Do not trust the stored filename as evidence of file integrity.
        with (self.package_dir / f"{digest}.zip").open("rb") as stream:
            package = parse_package(stream.read(MAX_UPLOAD + 1))
        if package.digest != digest:
            raise CatalogError("package_invalid")
        return package

    def _note_package(self, package: Package, imported_at: str | None) -> None:
        """Remember an archive after the active catalog moves to another source."""
        self.remembered = package
        self.remembered_imported_at = imported_at

    def _load_remembered(self, options: dict) -> None:
        """Read a saved archive for display without publishing it."""
        digest = options.get("package_digest", "")
        imported = options.get("package_imported_at")
        if not isinstance(digest, str) or not digest or not isinstance(imported, str):
            return
        try:
            self._note_package(self._restore_package(digest), imported)
        except (OSError, CatalogError, ValueError, TypeError, KeyError):
            return

    def _bind_package(self, package: Package) -> None:
        """Derive native import URLs from HA settings, never from uploaded hosts."""
        from homeassistant.helpers.network import get_url, NoURLAvailableError
        if not package.data["blueprints"]:
            return
        try:
            base = get_url(self.hass, allow_external=False, allow_cloud=False).rstrip("/")
        except NoURLAvailableError as error:
            raise CatalogError("package_static") from error
        # Keep the portable wire bytes intact for diagnostics and cache identity.
        for key, entry in package.data["blueprints"].items():
            entry["import_url"] = f"{base}/local/{PUBLIC}/{key}.yaml"

    async def _activate_loaded_package(self, package: Package, *, mode: str, imported_at: str | None) -> None:
        """Publish one validated archive and make it the active catalog."""
        root = self.base_path.parent.parent
        self._bind_package(package)
        await self.hass.async_add_executor_job(publish, root, self.package_dir, package)
        await async_ensure_local(self.hass)
        checked = datetime.fromisoformat(imported_at) if imported_at else datetime.now(UTC).replace(microsecond=0)
        self.package = package
        # Bundled loads keep imported_at empty so the Local ZIP page does not
        # treat the shipped archive as a developer import.
        self.imported_at = (imported_at or checked.isoformat().replace("+00:00", "Z")) if mode == "package" else None
        if mode == "package":
            self._note_package(package, self.imported_at)
        self.mode = mode
        self.catalog_file = ""
        self.allow_install = True
        self.allow_fake_ip = False
        self.source_key = f"{mode}:{package.digest}"
        self.path = _cache_path(self.base_path, self.source_key)
        self.catalog = CachedCatalog(package.wire, package.data, None, checked, {})
        self.outcome = "updated"
        self.error = None

    async def async_load_bundled(self) -> None:
        """Read the shipped extensions archive and publish its blueprint YAML."""
        package = await self.hass.async_add_executor_job(read_bundled_package)
        await self._activate_loaded_package(package, mode="bundled", imported_at=None)

    async def async_restore_source(self, options: dict) -> None:
        """Use the committed HA options to recover interrupted static publication."""
        root = self.base_path.parent.parent
        try:
            if self.developer and options.get(CONF_CATALOG_MODE) == "package":
                self.allow_install = False
                package = await self.hass.async_add_executor_job(
                    self._restore_package, options.get("package_digest", ""),
                )
                imported = options.get("package_imported_at")
                if not isinstance(imported, str):
                    raise CatalogError("package_invalid")
                await self._activate_loaded_package(package, mode="package", imported_at=imported)
                await self.hass.async_add_executor_job(self._prune_packages, package.digest)
                return
            await self.async_load_bundled()
            if self.developer:
                await self.hass.async_add_executor_job(self._load_remembered, options)
                if self.remembered:
                    await self.hass.async_add_executor_job(self._prune_packages, self.remembered.digest)
            return
        except (OSError, KeyError, TypeError, ValueError, CatalogError):
            self.error, self.outcome = "package_invalid", "error"
            # Setup always starts in bundled mode, so a damaged saved ZIP must
            # still fall back even when self.mode has not switched to package.
            if self.developer and options.get(CONF_CATALOG_MODE) == "package":
                try:
                    await self.async_load_bundled()
                    await self.hass.async_add_executor_job(self._load_remembered, options)
                except (OSError, CatalogError, ValueError):
                    await self.hass.async_add_executor_job(publish, root, self.package_dir, None)
            elif self.mode == "package":
                try:
                    await self.async_load_bundled()
                except (OSError, CatalogError, ValueError):
                    await self.hass.async_add_executor_job(publish, root, self.package_dir, None)

    async def async_use_bundled(self) -> None:
        """Leave a developer ZIP and return to the shipped extensions archive."""
        async with self._source_lock:
            if self._flight is not None and not self._flight.done():
                await asyncio.shield(self._flight)
            if self.mode == "package" and self.package is not None:
                self._note_package(self.package, self.imported_at)
            await self.async_load_bundled()
            self.source_generation += 1

    async def async_activate(self, owner: str, token: str) -> None:
        """Consume an administrator's validated preview under the source lock."""
        if not self.developer:
            raise CatalogError("invalid_source_path")
        async with self._source_lock:
            if self._flight is not None and not self._flight.done():
                await asyncio.shield(self._flight)
            preview = self.preview
            if (self._closed or not preview or preview[:3] != (owner, token, self.source_generation)
                    or monotonic() >= preview[3]):
                raise CatalogError("package_expired")
            self.preview = None
            package, blob = preview[4:]
            self._bind_package(package)
            root = self.base_path.parent.parent
            archive = self.package_dir / f"{package.digest}.zip"
            job = self.hass.async_add_executor_job
            try:
                await job(publish, root, self.package_dir, package)
                await async_ensure_local(self.hass)
                async with asyncio.timeout(30):
                    for key in package.data["blueprints"]:
                        await check_static(self.hass, package, key)
                # Do not leave archives behind when publication or self-check fails.
                await job(atomic_file, archive, blob)
            except (Exception, asyncio.CancelledError) as error:
                # Restore old public files before allowing a second activation.
                await job(publish, root, self.package_dir, self.package)
                if isinstance(error, TimeoutError):
                    raise CatalogError("package_static") from error
                raise
            checked = datetime.now(UTC).replace(microsecond=0)
            self.imported_at = checked.isoformat().replace("+00:00", "Z")
            self.package = package
            self._note_package(package, self.imported_at)
            self.catalog = CachedCatalog(package.wire, package.data, None, checked, {})
            self.mode, self.catalog_file, self.allow_install, self.allow_fake_ip = "package", "", True, False
            self.source_key = "package:" + package.digest
            self.path = _cache_path(self.base_path, self.source_key)
            self.source_generation += 1
            self.outcome, self.error = "updated", None

    async def async_reuse(self, digest: str) -> None:
        """Return to the retained archive without asking for another upload."""
        if not self.developer:
            raise CatalogError("invalid_source_path")
        async with self._source_lock:
            if self._flight is not None and not self._flight.done():
                await asyncio.shield(self._flight)
            remembered, imported = self.remembered, self.remembered_imported_at
            if self._closed or remembered is None or not imported:
                raise CatalogError("package_invalid")
            # A different administrator may have replaced the displayed package.
            if digest != remembered.digest or self.mode == "package":
                raise CatalogError("package_expired")
            package = await self.hass.async_add_executor_job(self._restore_package, remembered.digest)
            self._bind_package(package)
            root = self.base_path.parent.parent
            job = self.hass.async_add_executor_job
            try:
                await job(publish, root, self.package_dir, package)
                await async_ensure_local(self.hass)
                async with asyncio.timeout(30):
                    for key in package.data["blueprints"]:
                        await check_static(self.hass, package, key)
            except (Exception, asyncio.CancelledError) as error:
                await job(publish, root, self.package_dir, None)
                if isinstance(error, TimeoutError):
                    raise CatalogError("package_static") from error
                raise
            checked = datetime.fromisoformat(imported)
            self.imported_at = imported
            self.package = package
            self._note_package(package, imported)
            self.catalog = CachedCatalog(package.wire, package.data, None, checked, {})
            self.mode, self.catalog_file, self.allow_install, self.allow_fake_ip = "package", "", True, False
            self.source_key = "package:" + package.digest
            self.path = _cache_path(self.base_path, self.source_key)
            self.source_generation += 1
            self.preview = None
            self.outcome, self.error = "updated", None

    async def async_load(self) -> None:
        """Load the saved catalog on a worker before serving requests."""
        try:
            self.catalog = await self.hass.async_add_executor_job(self._read_cache)
        except (OSError, CatalogError):
            # Schema migrations and corrupt envelopes leave catalog=None; discard the
            # unreadable file so a later network refresh can commit a fresh snapshot.
            self.catalog = None
            self._untrusted_cache = False
            self.error = "cache_invalid"
            self.outcome = "error"
            self.events.record("cache_load_failure", error=self.error)
            await self.hass.async_add_executor_job(self._discard_cache)
            return
        if self.catalog:
            self.events.record("cache_load")

    def _read_cache(self) -> CachedCatalog | None:
        """Recover bounded, internally consistent data or refuse corrupted history."""
        try:
            with self.path.open("rb") as stream:
                content = stream.read(MAX_CACHE + 1)
        except FileNotFoundError:
            return None
        if len(content) > MAX_CACHE:
            raise CatalogError("cache_invalid")

        try:
            envelope = json.loads(content)
            if (
                set(envelope) != {"schema", "wire", "etag", "checked", "history", "source"}
                or envelope["schema"] != 1
                or envelope["source"] != self.source_key
            ):
                raise ValueError
            raw = envelope["wire"].encode("utf-8")
            data = self._validate_bundle(raw)
            checked = datetime.fromisoformat(envelope["checked"])
            etag = envelope["etag"]
            history = envelope["history"]
            if (
                checked.tzinfo != UTC
                or (etag is not None and (not isinstance(etag, str) or not _ETAG.fullmatch(etag)))
                or not isinstance(history, dict)
                or len(history) > MAX_HISTORY
                or any(
                    not isinstance(key, str) or not isinstance(digest, str) or not SHA256.fullmatch(digest)
                    for key, digest in history.items()
                )
            ):
                raise ValueError
        except (ValueError, TypeError, AttributeError, KeyError, RecursionError):
            raise CatalogError("cache_invalid") from None
        return CachedCatalog(raw, data, etag, checked, history)

    def _write_cache(self, catalog: CachedCatalog) -> None:
        """Persist a private cache atomically without logging a local path."""
        content = json.dumps({
            "schema": 1, "wire": catalog.raw.decode("utf-8"),
            "source": self.source_key,
            "etag": catalog.etag, "checked": catalog.checked.isoformat(),
            "history": catalog.history,
        }, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(content) > MAX_CACHE:
            raise CatalogError("history_limit")

        # A sibling temporary file gives os.replace an atomic same-volume target.
        self.path.parent.mkdir(parents=True, exist_ok=True)
        stage = None
        try:
            with NamedTemporaryFile(dir=self.path.parent, prefix=".device-hub-", delete=False) as stream:
                stage = Path(stream.name)
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(stage, self.path)
        finally:
            if stage is not None:
                stage.unlink(missing_ok=True)

    def status(self) -> dict:
        """Report browsing freshness without a network request."""
        current = self.catalog
        if current is None:
            freshness = "missing"
        else:
            age = datetime.now(UTC) - current.checked
            # Age decides freshness; last refresh error stays in safe_error for the UI.
            freshness = "fresh" if timedelta() <= age < FRESH_FOR else "stale"
        return {
            "schema_version": current.data["schema_version"] if current else None,
            "freshness": freshness,
            "outcome": self.outcome,
            "last_checked_at": current.checked.isoformat().replace("+00:00", "Z") if current else None,
            "generated_at": None,
            "built_at": current.data.get("built_at") if current else None,
            "imported_at": (self.imported_at if self.mode == "package" else None) or self.remembered_imported_at,
            "package_digest": saved.digest if (saved := (self.package if self.mode == "package" else self.remembered)) else None,
            "package_built_at": saved.data.get("built_at") if saved else None,
            "active_digest": self.package.digest if self.package else None,
            "safe_error": self.error,
            "local_preview": not self.allow_install or bool(self.catalog_file),
            "source_mode": self.mode or "bundled",
            "developer": self.developer,
        }

    async def async_refresh(self, *, manual: bool = False) -> dict:
        """Join the active request or start one allowed refresh."""
        async with self._source_lock:
            if self._closed:
                return self.status()
            if self.catalog_file:
                pass
            elif self.mode == "bundled":
                try:
                    await self.async_load_bundled()
                    if self.after_catalog is not None:
                        await self.after_catalog()
                except (OSError, CatalogError, ValueError):
                    self.error, self.outcome = "package_invalid", "error"
                return self.status()
            elif self.mode in {"local", "package"}:
                return {**self.status(), "safe_error": "local_catalog"} if manual else self.status()
            if self._flight is None or self._flight.done():
                now = monotonic()
                if manual:
                    if now - self._last_manual < MANUAL_COOLDOWN:
                        return {**self.status(), "outcome": "rate_limited", "safe_error": "rate_limited"}
                    self._last_manual = now
                self._flight = self.hass.async_create_background_task(
                    self._refresh(), "Sonoff Device Hub catalog refresh",
                )
            flight = self._flight
        # An abandoned WebSocket request must not cancel other refresh callers.
        return await asyncio.shield(flight)

    async def async_select(self, mode: str, url: str, pasted: str | None, allow_install: bool, *, allow_fake_ip: bool = False) -> None:
        """Reject the retired Official, Custom URL and Paste JSON sources."""
        raise CatalogError("invalid_source_path")

    def source_options(self) -> dict:
        """Persist install approval with the specific pasted snapshot it authorizes."""
        options = {CONF_CATALOG_MODE: self.mode or "bundled"}
        remembered = self.package if self.mode == "package" else self.remembered
        imported = self.imported_at if self.mode == "package" else self.remembered_imported_at
        if remembered is not None and imported:
            options.update(package_digest=remembered.digest, package_imported_at=imported)
        return options

    def remembered_pasted(self) -> str:
        """Return the last pasted catalog, including after another source is active."""
        if self.mode == "local" and self.catalog is not None:
            return self.catalog.raw.decode("utf-8")
        path = _cache_path(self.base_path, _PASTED_SOURCE)
        try:
            with path.open("rb") as stream:
                content = stream.read(MAX_CACHE + 1)
        except OSError:
            return ""
        if len(content) > MAX_CACHE:
            return ""
        try:
            envelope = json.loads(content)
            wire = envelope["wire"]
            if envelope["source"] != _PASTED_SOURCE or not isinstance(wire, str):
                return ""
        except (ValueError, TypeError, KeyError):
            return ""
        return wire

    async def async_close(self) -> None:
        """Stop the owned refresh and finish any persistence already in flight."""
        async with self._source_lock:
            self._closed = True
            if self._cleanup_timer:
                self._cleanup_timer.cancel()
            if self._flight is not None and not self._flight.done():
                self._flight.cancel()
                try:
                    await self._flight
                except asyncio.CancelledError:
                    pass

    def _discard_cache(self) -> None:
        """Remove an unreadable cache file so the next refresh can rewrite it."""
        try:
            self.path.unlink(missing_ok=True)
        except OSError:
            pass

    def catalog_token(self) -> str | None:
        """Identify the cached catalog bytes for cursors and in-flight checks."""
        if self.package:
            return self.package.digest
        return None if self.catalog is None else self.catalog.digest

    def _accept_bundle(self, raw: bytes, etag: str | None, checked: datetime) -> CachedCatalog:
        """Validate one catalog and keep its wire bytes."""
        return CachedCatalog(raw, self._validate_bundle(raw), etag, checked, {})

    def _validate_bundle(self, raw: bytes) -> dict:
        """Accept only the current catalog protocol."""
        return validate_catalog_bundle(raw)

    async def _refresh(self) -> dict:
        """Validate, expand devices, persist, then expose the result of one refresh."""
        correlation = uuid4()
        start = monotonic()
        previous = self.catalog
        self.outcome = "refreshing"
        self.events.record("refresh_start", correlation=correlation)
        stage = "refresh_failure"
        try:
            if self.catalog_file:
                raw = await self.hass.async_add_executor_job(read_local_catalog, self.hass, self.catalog_file)
                response = Response(200, body=raw)
            else:
                conditional = previous.etag if previous else None
                # A remembered custom URL must not replace the official catalog.
                raise CatalogError("invalid_source_path")
                response = await (
                    self.fetch(conditional) if self._fetch_injected
                    else _fetch_json(address, etag=conditional, allow_fake_ip=self.allow_fake_ip,
                                     official=self.mode in (None, "official"))
                )

            etag = response.etag if response.etag and _ETAG.fullmatch(response.etag) else None
            checked = datetime.now(UTC)
            if response.status == 304:
                if previous is None:
                    raise CatalogError("missing_cache")
                candidate = replace(previous, etag=etag or previous.etag, checked=checked)
            elif response.status == 200:
                stage = "validation_rejected"
                candidate = await self.hass.async_add_executor_job(self._accept_bundle, response.body, etag, checked)
            else:
                raise CatalogError("http_status")

            stage = "cache_save_failure"
            write = self.hass.async_add_executor_job(self._write_cache, candidate)
            try:
                await asyncio.shield(write)
            except asyncio.CancelledError:
                try:
                    await write
                except (OSError, CatalogError):
                    pass
                raise
        except (CatalogError, TimeoutError, ClientError, OSError, SourceError) as error:
            if isinstance(error, CatalogError):
                code = str(error)
            elif isinstance(error, SourceError):
                code = str(error) if str(error) in SAFE_ERRORS else "invalid_schema"
            elif stage == "cache_save_failure":
                code = "cache_write"
            elif isinstance(error, TimeoutError):
                code = "timeout"
            elif self.mode == "custom" and isinstance(getattr(error, "os_error", error), FakeIpBlocked):
                # aiohttp wraps resolver failures in a connector error.
                code = "fake_ip_blocked"
            else:
                code = "offline"
            self.error = code if code in SAFE_ERRORS else "invalid_schema"
            self.outcome = "error"
            self.events.record(stage, correlation=correlation, error=self.error,
                               duration_ms=int((monotonic() - start) * 1000))
        else:
            self.catalog = candidate
            self.error = None
            # Compare installed versions before the panel sees this refresh as finished.
            if self.after_catalog is not None:
                await self.after_catalog()
            self.outcome = "updated" if response.status == 200 else "unchanged"
            self.events.record("cache_save", correlation=correlation)
            self.events.record(f"refresh_{response.status}", correlation=correlation,
                               duration_ms=int((monotonic() - start) * 1000))
        return self.status()
