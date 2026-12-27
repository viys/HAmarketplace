"""Private cache of packaged artwork referenced by the active catalog."""

import asyncio
from pathlib import Path
import re
from time import monotonic
from uuid import NAMESPACE_URL, uuid5
from weakref import WeakValueDictionary

from aiohttp import ClientError

from .catalog_contract import MAX_IMAGE, validate_png
from .local_package import atomic_file
from .registry import Registry, _fetch_bytes

MAX_CACHE_BYTES = 50 * 1024 * 1024
RETRY_SECONDS = 300


def image_id(source: str, url: str) -> str:
    """Use a stable filesystem-safe name per source and image path, independent of model."""
    return uuid5(NAMESPACE_URL, f"{source}\n{url}").hex


class DeviceImages:
    """Serve only current catalog references, without blocking catalog operations."""

    def __init__(self, registry: Registry) -> None:
        """Keep concurrency and retry state local to this Hub instance."""
        self.registry = registry
        self.directory = registry.base_path.with_suffix(".images")
        self.locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
        self.downloads = asyncio.Semaphore(3)
        self.retry: dict[str, float] = {}
        self.writes = asyncio.Lock()

    def _read(self, path: Path) -> bytes | None:
        """Treat missing or damaged files as misses and never follow cache links."""
        if self.directory.is_symlink() or path.is_symlink():
            raise OSError("unsafe image cache path")
        try:
            with path.open("rb") as stream:
                raw = stream.read(MAX_IMAGE + 1)
            validate_png(raw)
            return raw
        except (FileNotFoundError, ValueError):
            return None

    def _save(self, path: Path, raw: bytes, active: set[str]) -> None:
        """Evict old, unused Hub files first, then atomically publish the new PNG."""
        validate_png(raw)
        if self.directory.is_symlink() or path.is_symlink():
            raise OSError("unsafe image cache path")
        self.directory.mkdir(parents=True, exist_ok=True)
        files = []
        total = len(raw)
        for entry in self.directory.iterdir():
            if (entry == path or not re.fullmatch(r"[a-f0-9]{32}\.png", entry.name)
                    or entry.is_symlink() or not entry.is_file()):
                continue
            stat = entry.stat()
            total += stat.st_size
            files.append((entry.stem in active, stat.st_mtime, entry, stat.st_size))
        for _, _, entry, size in sorted(files):
            if total <= MAX_CACHE_BYTES:
                break
            entry.unlink(missing_ok=True)
            total -= size
        atomic_file(path, raw)

    async def async_read(self, key: str) -> bytes | None:
        """Resolve an opaque ID against the current source before touching disk or HTTP."""
        registry = self.registry
        current = registry.catalog
        generation = registry.source_generation
        if current is None:
            return None
        urls = {image_id(registry.source_key, item["image"]): item["image"]
                for item in current.data["devices"] if "image" in item}
        if key not in urls:
            return None
        url = urls[key]
        if registry.package:
            return registry.package.read(url)
        path = self.directory / f"{key}.png"
        # All clients waiting for this URL recheck the completed file under the same lock.
        async with self.locks.setdefault(key, asyncio.Lock()):
            if self.retry.get(key, 0) > monotonic():
                return None
            try:
                raw = await registry.hass.async_add_executor_job(self._read, path)
                if raw is None:
                    async with self.downloads:
                        if registry.catalog is not current or registry.source_generation != generation:
                            return None
                        async with asyncio.timeout(10):
                            response = await _fetch_bytes(
                                url, accept="image/png", official=registry.mode in (None, "official"),
                                allow_fake_ip=registry.allow_fake_ip,
                            )
                        if response.status != 200:
                            raise ValueError("image unavailable")
                        raw = response.body
                    async with self.writes:
                        if registry.catalog is not current or registry.source_generation != generation:
                            return None
                        await registry.hass.async_add_executor_job(self._save, path, raw, set(urls))
            except (ClientError, OSError, ValueError):
                self.retry = {k: t for k, t in self.retry.items() if t > monotonic() and k in urls}
                self.retry[key] = monotonic() + RETRY_SECONDS
                return None
            if registry.catalog is current and registry.source_generation == generation:
                return raw
            return None
