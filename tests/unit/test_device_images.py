"""Check packaged Supported artwork without network access."""

import asyncio
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from homeassistant.exceptions import Unauthorized

from custom_components.sonoff_device_hub.catalog.device_images import DeviceImages, image_id
from custom_components.sonoff_device_hub.catalog.local_package import Package
from custom_components.sonoff_device_hub.catalog.registry import Registry
from custom_components.sonoff_device_hub.panel.websocket import DeviceImageView
from custom_components.sonoff_device_hub.runtime.events import EventLog
from custom_components.sonoff_device_hub.runtime.runtime import Runtime


def packaged_image(path: str, raw: bytes) -> Package:
    """Hold one catalog image member for private Hub reads."""
    digest = sha256(raw).hexdigest()
    return Package(digest, b"", {}, {path: raw}, {path: digest})


class DeviceImageTests(IsolatedAsyncioTestCase):
    """Read shared packaged artwork and reject IDs outside the active catalog."""

    def setUp(self):
        """Two models share one packaged PNG."""
        root = Path(self.enterContext(TemporaryDirectory()))
        self.hass = SimpleNamespace(async_add_executor_job=asyncio.to_thread)
        self.registry = Registry(self.hass, root / "hub.catalog", EventLog(), mode="bundled")
        self.cache = DeviceImages(self.registry)
        self.path = "devices/images/valve.png"
        self.raw = Path("tests/fixtures/device.png").read_bytes()
        self.registry.package = packaged_image(self.path, self.raw)
        self.registry.source_key = "bundled:" + self.registry.package.digest
        self.key = image_id(self.registry.source_key, self.path)
        self.registry.catalog = SimpleNamespace(data={"devices": [
            {"id": "one", "image": self.path}, {"id": "two", "image": self.path}, {"id": "none"},
        ]})

    async def test_shared_path_is_read_from_the_active_package(self):
        """Verify the Supported mapping and concurrent reads of one packaged PNG."""
        runtime = SimpleNamespace(registry=self.registry, hass=self.hass, _extension_updates=set())
        with patch("custom_components.sonoff_device_hub.runtime.runtime.read_inventory", return_value=([], 0)), \
                patch("custom_components.sonoff_device_hub.runtime.runtime.build_supported_devices",
                      return_value=[{"id": "one"}, {"id": "two"}, {"id": "none"}]):
            rows = await Runtime.async_supported_devices(runtime)
        self.assertEqual([row.get("image_id") for row in rows], [self.key, self.key, None])
        reads = await asyncio.gather(*(self.cache.async_read(self.key) for _ in range(10)))
        self.assertEqual(reads, [self.raw] * 10)

    async def test_source_switch_and_missing_package(self):
        """Keep image IDs scoped to the active source and require a loaded package."""
        self.assertEqual(await self.cache.async_read(self.key), self.raw)
        old_source = self.registry.source_key
        self.registry.source_key = "package:" + ("a" * 64)
        self.assertIsNone(await self.cache.async_read(self.key))
        self.assertEqual(await self.cache.async_read(image_id(self.registry.source_key, self.path)), self.raw)
        self.registry.source_key = old_source
        self.assertEqual(await self.cache.async_read(self.key), self.raw)
        self.registry.package = None
        self.assertIsNone(await self.cache.async_read(self.key))

    async def test_unknown_or_damaged_images_are_rejected(self):
        """Reject IDs outside the catalog and package members that fail the hash check."""
        self.assertIsNone(await self.cache.async_read("../private"))
        damaged = packaged_image(self.path, self.raw)
        self.registry.package = Package(
            damaged.digest, damaged.wire, damaged.data, {self.path: b"not-a-png"}, damaged.hashes,
        )
        self.assertIsNone(await self.cache.async_read(self.key))

    async def test_only_admins_can_read_images(self):
        """The image endpoint must enforce the same admin boundary as Supported."""
        with self.assertRaises(Unauthorized):
            await DeviceImageView().get({"hass_user": SimpleNamespace(is_admin=False)}, image_id=self.key)
