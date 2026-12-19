"""Check Supported artwork in an isolated config directory without network access."""

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from homeassistant.exceptions import Unauthorized

from custom_components.sonoff_device_hub.catalog.device_images import DeviceImages, image_id
from custom_components.sonoff_device_hub.catalog.registry import Registry, Response
from custom_components.sonoff_device_hub.panel.websocket import DeviceImageView
from custom_components.sonoff_device_hub.runtime.events import EventLog
from custom_components.sonoff_device_hub.runtime.runtime import Runtime

IMAGES = "custom_components.sonoff_device_hub.catalog.device_images."


class DeviceImageTests(IsolatedAsyncioTestCase):
    """Count origin requests across concurrent reads, restarts and source changes."""

    def setUp(self):
        """Two models share one real, transparent PNG."""
        root = Path(self.enterContext(TemporaryDirectory()))
        self.hass = SimpleNamespace(async_add_executor_job=asyncio.to_thread)
        self.registry = Registry(self.hass, root / "hub.catalog", EventLog(), mode="official")
        self.cache = DeviceImages(self.registry)
        self.url = "https://example.org/images/valve.png"
        self.key = image_id(self.registry.source_key, self.url)
        self.raw = Path("extensions/devices/images/swv-zf.png").read_bytes()
        self.fetch = self.enterContext(patch(IMAGES + "_fetch_bytes", return_value=Response(200, body=self.raw)))
        self.registry.catalog = SimpleNamespace(data={"devices": [
            {"id": "one", "image": self.url}, {"id": "two", "image": self.url}, {"id": "none"},
        ]})

    async def test_shared_url_is_downloaded_once_and_survives_restart(self):
        """Verify the Supported mapping, local file and cold read after reloading HA."""
        runtime = SimpleNamespace(registry=self.registry, hass=self.hass, _extension_updates=set())
        with patch("custom_components.sonoff_device_hub.runtime.runtime.read_inventory", return_value=([], 0)), \
                patch("custom_components.sonoff_device_hub.runtime.runtime.build_supported_devices",
                      return_value=[{"id": "one"}, {"id": "two"}, {"id": "none"}]):
            rows = await Runtime.async_supported_devices(runtime)
        self.assertEqual([row.get("image_id") for row in rows], [self.key, self.key, None])
        reads = await asyncio.gather(*(self.cache.async_read(self.key) for _ in range(10)))
        self.assertEqual(reads, [self.raw] * 10)
        self.assertEqual(len(list(self.cache.directory.glob("*.png"))), 1)
        restarted = Registry(self.hass, self.registry.base_path, EventLog(), mode="official")
        restarted.catalog = self.registry.catalog
        self.assertEqual(await DeviceImages(restarted).async_read(self.key), self.raw)
        self.fetch.assert_awaited_once()

    async def test_source_switch_replacement_and_corruption(self):
        """Separate origins, reuse on return and repair corrupt cache files."""
        self.assertEqual(await self.cache.async_read(self.key), self.raw)
        old_source = self.registry.source_key
        self.registry.source_key = "remote:https://example.org/custom.json"
        self.assertIsNone(await self.cache.async_read(self.key))
        self.assertEqual(await self.cache.async_read(image_id(self.registry.source_key, self.url)), self.raw)
        self.registry.source_key = old_source
        self.assertEqual(await self.cache.async_read(self.key), self.raw)
        self.assertEqual(self.fetch.await_count, 2)
        (self.cache.directory / f"{self.key}.png").write_bytes(self.raw[:-4])
        self.assertEqual(await self.cache.async_read(self.key), self.raw)
        new = self.url.replace("valve", "valve-v2")
        self.registry.catalog = SimpleNamespace(data={"devices": [{"image": new}]})
        self.assertIsNone(await self.cache.async_read(self.key))
        self.assertEqual(await self.cache.async_read(image_id(old_source, new)), self.raw)
        self.assertEqual(self.fetch.await_count, 4)

    async def test_failed_images_do_not_retry_on_every_request(self):
        """Reject malformed content, network errors and IDs outside the catalog."""
        self.assertIsNone(await self.cache.async_read("../private"))
        self.fetch.assert_not_called()
        for result in (Response(404), Response(200, body=b"<html>"), TimeoutError()):
            cache = DeviceImages(self.registry)
            self.fetch.reset_mock()
            self.fetch.side_effect = [result]
            self.assertIsNone(await cache.async_read(self.key))
            self.assertIsNone(await cache.async_read(self.key))
            self.fetch.assert_awaited_once()
            self.assertFalse(cache.directory.exists())

    async def test_source_change_discards_inflight_image(self):
        """No stale image reaches the caller or the cache after a source change."""
        async def change_source(*args, **kwargs):
            """Switch the active catalog while the first download is pending."""
            self.registry.source_generation += 1
            return Response(200, body=self.raw)

        self.fetch.side_effect = change_source
        self.assertIsNone(await self.cache.async_read(self.key))
        self.assertFalse(self.cache.directory.exists())

    async def test_eviction_keeps_user_files_and_live_images(self):
        """Reclaim space from former catalogs before any currently referenced URL."""
        directory = self.cache.directory
        directory.mkdir()
        stale = directory / ("a" * 32 + ".png")
        active = directory / ("b" * 32 + ".png")
        other = directory / "unmanaged.png"
        for path in (active, stale, other):
            path.write_bytes(self.raw)
        with patch(IMAGES + "MAX_CACHE_BYTES", 2 * len(self.raw)):
            self.cache._save(directory / f"{self.key}.png", self.raw, {self.key, active.stem})
        self.assertFalse(stale.exists())
        self.assertEqual(active.read_bytes(), self.raw)
        self.assertEqual(other.read_bytes(), self.raw)

    async def test_only_admins_can_read_images(self):
        """The image endpoint must enforce the same admin boundary as Supported."""
        with self.assertRaises(Unauthorized):
            await DeviceImageView().get({"hass_user": SimpleNamespace(is_admin=False)}, image_id=self.key)
