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
from ..runtime.const import (
    CONF_CATALOG_INSTALL, CONF_CATALOG_LOCAL_DIGEST, CONF_CATALOG_MODE, CONF_CATALOG_URL,
    DOMAIN, PUBLISHED_CATALOG_URL,
)
from ..runtime.events import EventLog, SAFE_ERRORS
from .extensions_source import ExtensionsSource, SourceError
from .public_urls import public_connector
from .registry_schema import CatalogError, MAX_BODY, SHA256, validate_catalog_bundle

HTTP_TIMEOUT = 20
MAX_HISTORY = 10_000
MAX_CACHE = 5 * MAX_BODY
FRESH_FOR = timedelta(hours=24)
MANUAL_COOLDOWN = 10
_ETAG = re.compile(r'(?:W/)?"[\x21\x23-\x7e]{0,254}"')
_USER_AGENT = "SONOFF-Device-Hub"
_LOCAL_FILENAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,100}\.json")
_PASTED_SOURCE = "local:pasted"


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
        connector=public_connector(url, official=url == PUBLISHED_CATALOG_URL),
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


async def _fetch_json(url: str, *, etag: str | None = None) -> Response:
    """GET one JSON document without credentials, redirects or compression."""
    return await _fetch_bytes(url, etag=etag, accept="application/json")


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
        self.mode = mode
        self.url = url
        self.allow_install = mode in (None, "official") or allow_install
        self.source_key = (
            f"remote:{self.url}" if mode == "custom"
            else _PASTED_SOURCE if mode == "local"
            else f"local:{catalog_file}" if catalog_file
            else PUBLISHED_CATALOG_URL
        )
        self.path = cache_path if mode is None and catalog_file is None else _cache_path(cache_path, self.source_key)
        self._fetch_injected = fetch is not None
        self.fetch = fetch
        self.catalog: CachedCatalog | None = None
        self.outcome = "idle"
        self.error: str | None = None
        self._flight: asyncio.Task | None = None
        self._source_lock = asyncio.Lock()
        self.source_generation = 0
        self._last_manual = float("-inf")
        self._untrusted_cache = False
        self._closed = False
        self.after_catalog: Callable[[], Awaitable[None]] | None = None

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
            "safe_error": self.error,
            "local_preview": not self.allow_install or bool(self.catalog_file),
            "source_mode": self.mode or ("local" if self.catalog_file else "official"),
        }

    async def async_refresh(self, *, manual: bool = False) -> dict:
        """Join the active request or start one allowed refresh."""
        async with self._source_lock:
            if self._closed:
                return self.status()
            if self.mode == "local":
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

    async def async_select(self, mode: str, url: str, pasted: str | None, allow_install: bool) -> None:
        """Validate a candidate before replacing the active source and its snapshot."""
        if mode not in {"official", "custom", "local"}:
            raise CatalogError("invalid_source_path")
        url = url.strip()
        if mode == "custom":
            try:
                validate_public_url(url)
            except ValueError as error:
                raise CatalogError("invalid_source_path") from error
        remembered_url = url if mode == "custom" else (url or self.url)
        async with self._source_lock:
            if self._closed:
                raise CatalogError("not_ready")
            if self._flight is not None and not self._flight.done():
                await asyncio.shield(self._flight)
            target = Registry(self.hass, self.base_path, self.events, mode=mode, url=remembered_url)
            changed = target.source_key != self.source_key or (mode == "local" and pasted is not None)
            if mode == "local" and pasted is not None:
                # Replacing a pasted catalog is intentional.
                try:
                    raw = pasted.encode("utf-8")
                except UnicodeError as error:
                    raise CatalogError("invalid_json") from error
                candidate = await self.hass.async_add_executor_job(target._accept_bundle, raw, None, datetime.now(UTC))
                await self.hass.async_add_executor_job(target._write_cache, candidate)
                target.catalog = candidate
            elif not changed and self.catalog is not None:
                target.catalog = self.catalog
            elif mode == "local":
                await target.async_load()
            else:
                await target.async_load()
                if (await target.async_refresh())["outcome"] == "error":
                    raise CatalogError(target.error or "invalid_schema")
            if target.catalog is None:
                raise CatalogError("missing_cache")
            self.mode, self.url, self.catalog_file = mode, target.url, ""
            self.path, self.source_key, self.catalog = target.path, target.source_key, target.catalog
            # Trust must be granted in a separate save after selecting new content.
            self.allow_install = mode == "official" or (not changed and allow_install)
            if changed:
                self.source_generation += 1
            if self.after_catalog is not None:
                await self.after_catalog()
            self.outcome, self.error = "updated", None
            self._last_manual = float("-inf")

    def source_options(self) -> dict:
        """Persist install approval with the specific pasted snapshot it authorizes."""
        options = {CONF_CATALOG_MODE: self.mode, CONF_CATALOG_URL: self.url, CONF_CATALOG_INSTALL: self.allow_install}
        if self.mode == "local" and self.allow_install and self.catalog:
            options[CONF_CATALOG_LOCAL_DIGEST] = self.catalog.digest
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
                address = self.url if self.mode == "custom" else PUBLISHED_CATALOG_URL
                response = await (
                    self.fetch(conditional) if self._fetch_injected
                    else _fetch_json(address, etag=conditional)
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
