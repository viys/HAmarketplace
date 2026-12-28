"""Exercise catalog restore and load with the device-first catalog format."""

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from custom_components.sonoff_device_hub.runtime.developer import developer_enabled
from custom_components.sonoff_device_hub.runtime.discovery import LocalDevice, build_view
from custom_components.sonoff_device_hub.runtime.events import EventLog
from custom_components.sonoff_device_hub.catalog.registry import Registry
from custom_components.sonoff_device_hub.catalog.registry_schema import CatalogError
from custom_components.sonoff_device_hub.catalog.public_urls import PublicResolver
from support.bundled_package import write_bundled_package


class FakeHass:
    """Run registry work on an event loop without starting Home Assistant."""

    async def async_add_executor_job(self, target, *args):
        """Run synchronous registry operations off the event loop."""
        return await asyncio.to_thread(target, *args)

    def async_create_background_task(self, coro, name):
        """Schedule a named background task."""
        return asyncio.create_task(coro, name=name)


class CatalogLoadTests(unittest.IsolatedAsyncioTestCase):
    """Exercise bundled restore, damaged archives and Local ZIP recovery."""

    async def asyncSetUp(self):
        """Make independent cache and HA config paths for each test."""
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.hass = FakeHass()
        self.hass.config = SimpleNamespace(path=lambda *parts: str(self.root.joinpath(*parts)))
        self.cache = self.root / ".storage" / "sonoff_device_hub.catalog"
        self.bundled = self.root / "bundled" / "extensions.zip"
        write_bundled_package(self.bundled)
        self.enterContext(patch(
            "custom_components.sonoff_device_hub.catalog.registry.bundled_archive_path",
            return_value=self.bundled,
        ))
        self.enterContext(patch("homeassistant.helpers.network.get_url", return_value="http://127.0.0.1:18123"))

    async def test_bundled_restore_loads_the_shipped_archive(self):
        """Startup reads the packaged extensions ZIP without a network request."""
        registry = Registry(self.hass, self.cache, EventLog())
        await registry.async_restore_source({})
        self.assertEqual(registry.mode, "bundled")
        self.assertTrue(registry.allow_install)
        self.assertEqual(registry.catalog.data["blueprints"]["test_contact_link"]["version"], "1.0.0")
        status = registry.status()
        self.assertEqual(status["active_digest"], registry.package.digest)
        self.assertIsNone(status["package_digest"])
        self.assertIsNone(status["imported_at"])
        self.assertEqual(status["freshness"], "fresh")
        self.assertEqual(status["outcome"], "updated")

    async def test_invalid_bundled_archive_keeps_the_last_catalog(self):
        """A damaged shipped archive reports an error and leaves the previous catalog."""
        registry = Registry(self.hass, self.cache, EventLog())
        await registry.async_restore_source({})
        original = registry.catalog.raw
        self.bundled.write_bytes(b"not-a-zip")
        with self.assertRaises(CatalogError):
            await registry.async_load_bundled()
        self.assertEqual(registry.catalog.raw, original)
        await registry.async_restore_source({})
        self.assertEqual(registry.catalog.raw, original)
        self.assertEqual(registry.error, "package_invalid")

    async def test_legacy_remote_options_restore_the_bundled_catalog(self):
        """Ignore saved Official, Custom URL and Paste JSON options after an upgrade."""
        registry = Registry(self.hass, self.cache, EventLog(), mode="official")
        await registry.async_restore_source({
            "catalog_mode": "custom", "catalog_url": "https://example.com/catalog.json",
        })
        self.assertEqual(registry.mode, "bundled")
        self.assertTrue(registry.allow_install)
        self.assertIsNotNone(registry.catalog)

    async def test_developer_package_restores_only_when_developer_mode_is_on(self):
        """A saved Local ZIP stays active only while developer mode is enabled."""
        registry = Registry(self.hass, self.cache, EventLog())
        registry.developer = True
        await registry.async_restore_source({})
        from support.bundled_package import bundled_package_bytes
        from custom_components.sonoff_device_hub.catalog.local_package import parse_package
        blob = bundled_package_bytes(change=b"\n# developer\n")
        package = parse_package(blob)
        registry.preview = ("admin", "token", registry.source_generation, 10**12, package, blob)
        with patch("custom_components.sonoff_device_hub.catalog.registry.check_static", AsyncMock()):
            await registry.async_activate("admin", "token")
        options = registry.source_options()
        restored = Registry(self.hass, self.cache, EventLog())
        restored.developer = True
        await restored.async_restore_source(options)
        self.assertEqual(restored.mode, "package")
        self.assertEqual(restored.status()["active_digest"], package.digest)
        closed = Registry(self.hass, self.cache, EventLog())
        await closed.async_restore_source(options)
        self.assertEqual(closed.mode, "bundled")
        await registry.async_use_bundled()
        status = registry.status()
        self.assertEqual(status["active_digest"], registry.package.digest)
        self.assertEqual(status["package_digest"], package.digest)
        self.assertNotEqual(status["active_digest"], status["package_digest"])

    async def test_corrupt_saved_zip_falls_back_on_bundled_startup(self):
        """A damaged developer ZIP must not leave the production startup path without a catalog."""
        registry = Registry(self.hass, self.cache, EventLog())
        registry.developer = True
        await registry.async_restore_source({})
        from support.bundled_package import bundled_package_bytes
        from custom_components.sonoff_device_hub.catalog.local_package import parse_package
        blob = bundled_package_bytes(change=b"\n# developer\n")
        package = parse_package(blob)
        registry.preview = ("admin", "token", registry.source_generation, 10**12, package, blob)
        with patch("custom_components.sonoff_device_hub.catalog.registry.check_static", AsyncMock()):
            await registry.async_activate("admin", "token")
        options = registry.source_options()
        (registry.package_dir / f"{package.digest}.zip").write_bytes(b"bad")
        restored = Registry(self.hass, self.cache, EventLog())
        restored.developer = True
        await restored.async_restore_source(options)
        self.assertEqual(restored.mode, "bundled")
        self.assertTrue(restored.allow_install)
        self.assertIsNotNone(restored.catalog)
        self.assertEqual(restored.status()["active_digest"], restored.package.digest)

    async def test_developer_flag_reads_yaml_and_environment(self):
        """Open Local ZIP only from configuration.yaml or the process environment."""
        self.assertFalse(developer_enabled(config={}))
        self.assertTrue(developer_enabled(config={"sonoff_device_hub": {"developer": True}}))
        with patch.dict("os.environ", {"SONOFF_DEVICE_HUB_DEVELOPER": "1"}):
            self.assertTrue(developer_enabled(config={}))

    async def test_public_resolver_rejects_private_results(self):
        """Reject a private result, and allow the fake-IP range used by local proxies."""
        resolver = PublicResolver()
        with patch("aiohttp.resolver.ThreadedResolver.resolve", return_value=[{"host": "192.168.1.1"}]):
            with self.assertRaisesRegex(OSError, "non-public address"):
                await resolver.resolve("example.com")
        with patch("aiohttp.resolver.ThreadedResolver.resolve", return_value=[{"host": "198.18.0.164"}]):
            with self.assertRaisesRegex(OSError, "non-public address"):
                await resolver.resolve("catalog.example")
            proxy = PublicResolver(allow_fake_ip=True)
            self.assertEqual((await proxy.resolve("catalog.example"))[0]["host"], "198.18.0.164")
        for address in ("127.0.0.1", "10.0.0.1", "169.254.1.2", "::1", "224.0.0.1"):
            with patch("aiohttp.resolver.ThreadedResolver.resolve", return_value=[{"host": "198.19.1.1"}, {"host": address}]):
                with self.assertRaises(OSError):
                    await proxy.resolve("example.com")

    async def test_catalog_links_project_updates_by_id(self):
        """Render device bindings and update flags by stable id."""
        from custom_components.sonoff_device_hub.catalog.registry_schema import validate_catalog_bundle
        from support.catalog_sample import sample_catalog_bytes

        raw = sample_catalog_bytes()
        registry = Registry(self.hass, self.cache, EventLog())
        registry.catalog = type("Catalog", (), {"data": validate_catalog_bundle(raw), "raw": raw})()
        devices = ([LocalDevice("panel", "Panel", "SONOFF", "TEST-PANEL", None, "zha")], 0)
        updates = {("zha_quirk", "test-panel-quirk"), ("dashboard_card", "test-panel-schedule-card"),
                   ("blueprint", "test_contact_link")}
        view = build_view(devices, registry.catalog.data, "0.4.0", updates)
        self.assertTrue(view.devices[0]["update_available"])
        self.assertIn("test_contact_link", {row["id"] for row in view.blueprints("panel")})
