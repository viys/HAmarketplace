"""Exercise refresh and persistence with the device-first catalog format."""

import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, call, patch

from custom_components.sonoff_device_hub import _refresh_until_reachable
from custom_components.sonoff_device_hub.runtime.developer import developer_enabled
from custom_components.sonoff_device_hub.runtime.discovery import LocalDevice, build_view
from custom_components.sonoff_device_hub.runtime.events import EventLog
from custom_components.sonoff_device_hub.catalog.registry import Registry, read_local_catalog
from custom_components.sonoff_device_hub.runtime.const import (
    DEFAULT_EXTENSIONS_REF,
    DEFAULT_EXTENSIONS_REPOSITORY,
    PAGES_BASE_URL,
)
from custom_components.sonoff_device_hub.catalog.registry_schema import CatalogError
from custom_components.sonoff_device_hub.catalog.public_urls import PublicResolver
from support.bundled_package import write_bundled_package
from support.catalog_sample import sample_catalog_text


DEVICE = {
    "id": "test-panel",
    "manufacturer": "SONOFF",
    "model": ["TEST-PANEL"],
    "match_rules": [
        {"id": "panel-zha", "integration": "zha", "predicates": {"manufacturer": "SONOFF", "model": "TEST-PANEL"}},
        {"id": "panel-mqtt", "integration": "mqtt", "predicates": {"manufacturer": "SONOFF", "model_id": "TEST-PANEL"}},
    ],
    "blueprints": {"test_contact_link": ["zha"]},
    "quirks": ["test-panel-quirk"],
}


class FakeHass:
    """Run registry work on an event loop without starting Home Assistant."""

    async def async_add_executor_job(self, target, *args):
        """Run synchronous registry operations off the event loop."""
        return await asyncio.to_thread(target, *args)

    def async_create_background_task(self, coro, name):
        """Schedule a named refresh task."""
        return asyncio.create_task(coro, name=name)


class CatalogBundleTests(unittest.IsolatedAsyncioTestCase):
    """Exercise bundled catalog refresh and isolated local files."""

    async def asyncSetUp(self):
        """Make independent cache and HA config paths for each test."""
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.hass = FakeHass()
        self.hass.config = SimpleNamespace(path=lambda *parts: str(self.root.joinpath(*parts)))
        self.cache = self.root / ".storage" / "sonoff_device_hub.catalog"
        self.fetch = AsyncMock()
        self.bundled = self.root / "bundled" / "extensions.zip"
        write_bundled_package(self.bundled)
        self.enterContext(patch(
            "custom_components.sonoff_device_hub.catalog.registry.bundled_archive_path",
            return_value=self.bundled,
        ))
        self.enterContext(patch("homeassistant.helpers.network.get_url", return_value="http://127.0.0.1:18123"))

    def catalog(self, version="1.0.0"):
        """Build a valid schema 1 body with one device, Blueprint and Quirk."""
        return json.dumps({
            "schema_version": 1, "dashboard": {},
            "devices": [{
                "id": DEVICE["id"], "manufacturer": DEVICE["manufacturer"], "model": DEVICE["model"],
                "match_rules": DEVICE["match_rules"],
                "blueprints": {"test_contact_link": ["zha"]}, "quirks": ["test-panel-quirk"],
            }],
            "blueprints": {"test_contact_link": {
                "version": version,
                "import_url": (
                    f"https://github.com/{DEFAULT_EXTENSIONS_REPOSITORY}/blob/"
                    f"{DEFAULT_EXTENSIONS_REF}/blueprints/automation/sonoff/"
                    "test_contact_link.yaml"
                ),
            }},
            "quirks": {"test-panel-quirk": {
                "version": "1.0.0",
                "download_url": (
                    f"{PAGES_BASE_URL}/quirks/test-panel-quirk/1.0.0/quirk.py"
                ),
            }},
        }).encode()

    async def test_bundled_refresh_reloads_the_shipped_archive(self):
        """Startup and refresh read the packaged extensions ZIP without a network request."""
        registry = Registry(self.hass, self.cache, EventLog(), catalog_file="")
        await registry.async_restore_source({})
        self.assertEqual(registry.mode, "bundled")
        self.assertTrue(registry.allow_install)
        self.assertEqual(registry.catalog.data["blueprints"]["test_contact_link"]["version"], "1.0.0")
        status = registry.status()
        self.assertEqual(status["active_digest"], registry.package.digest)
        self.assertIsNone(status["package_digest"])
        self.assertIsNone(status["imported_at"])
        write_bundled_package(self.bundled, version="2.0.0")
        self.assertEqual((await registry.async_refresh())["outcome"], "updated")
        self.assertEqual(registry.catalog.data["blueprints"]["test_contact_link"]["version"], "2.0.0")
        self.fetch.assert_not_awaited()

    async def test_invalid_bundled_archive_keeps_the_last_catalog(self):
        """A damaged shipped archive reports an error and leaves the previous catalog."""
        registry = Registry(self.hass, self.cache, EventLog(), catalog_file="")
        await registry.async_restore_source({})
        original = registry.catalog.raw
        self.bundled.write_bytes(b"not-a-zip")
        self.assertEqual((await registry.async_refresh())["safe_error"], "package_invalid")
        self.assertEqual(registry.catalog.raw, original)

    async def test_refresh_compares_extensions_before_the_panel_sees_it(self):
        """A finished bundled refresh includes the version comparison."""
        registry = Registry(self.hass, self.cache, EventLog(), catalog_file="")
        await registry.async_restore_source({})
        seen = []

        async def after_catalog():
            seen.append(registry.outcome)

        registry.after_catalog = after_catalog
        self.assertEqual((await registry.async_refresh())["outcome"], "updated")
        self.assertEqual(seen, ["updated"])

    async def test_local_accepts_rebuild_and_keeps_separate_last_good(self):
        """Replace local bytes at the same revision without a network fetch."""
        path = self.root / "sonoff_device_hub" / "catalogs" / "preview.json"
        path.parent.mkdir(parents=True)
        path.write_bytes(self.catalog())
        registry = Registry(self.hass, self.cache, EventLog(), self.fetch, catalog_file=path.name)
        await registry.async_load()
        self.assertTrue((await registry.async_refresh())["local_preview"])
        path.write_bytes(self.catalog(version="2.0.0"))
        await registry.async_refresh()
        self.assertEqual(registry.catalog.data["blueprints"]["test_contact_link"]["version"], "2.0.0")
        path.write_bytes(b"invalid")
        self.assertEqual((await registry.async_refresh())["safe_error"], "invalid_json")
        self.assertEqual(registry.catalog.raw, self.catalog(version="2.0.0"))
        with self.assertRaisesRegex(CatalogError, "invalid_source_path"):
            read_local_catalog(self.hass, "../private.json")
        other = Registry(self.hass, self.cache, EventLog(), self.fetch, catalog_file="")
        await other.async_load()
        self.assertIsNone(other.catalog)
        self.fetch.assert_not_awaited()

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
                await resolver.resolve("pages.example")
            proxy = PublicResolver(allow_fake_ip=True)
            self.assertEqual((await proxy.resolve("pages.example"))[0]["host"], "198.18.0.164")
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


class StartupRefreshRetryTests(unittest.IsolatedAsyncioTestCase):
    """Startup repeats only a refresh that never reached the catalog host."""

    async def test_retries_offline_and_timeout_then_keeps_a_reached_catalog(self):
        """Two unreachable attempts wait, and the successful attempt ends the loop."""
        responses = [
            {"outcome": "error", "safe_error": "offline"},
            {"outcome": "error", "safe_error": "timeout"},
            {"outcome": "unchanged", "safe_error": None},
        ]
        calls = []
        sleeps = []

        async def refresh():
            calls.append("refresh")
            return responses[len(calls) - 1]

        async def sleep(delay):
            sleeps.append(delay)

        status = await _refresh_until_reachable(refresh, sleep)
        self.assertEqual(status["outcome"], "unchanged")
        self.assertEqual(sleeps, [5, 10])
        self.assertEqual(len(calls), 3)

    async def test_schema_error_is_not_retried(self):
        """A catalog that was reached but rejected stays failed without another request."""
        calls = []

        async def refresh():
            calls.append("refresh")
            return {"outcome": "error", "safe_error": "invalid_schema"}

        async def sleep(delay):
            raise AssertionError(delay)

        status = await _refresh_until_reachable(refresh, sleep)
        self.assertEqual(status["safe_error"], "invalid_schema")
        self.assertEqual(calls, ["refresh"])
