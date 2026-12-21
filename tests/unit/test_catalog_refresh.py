"""Exercise refresh and persistence with the device-first catalog format."""

import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, call, patch

from custom_components.sonoff_device_hub import _refresh_until_reachable
from custom_components.sonoff_device_hub.config_flow import DeviceHubOptionsFlow
from custom_components.sonoff_device_hub.runtime.discovery import LocalDevice, build_view
from custom_components.sonoff_device_hub.runtime.events import EventLog
from custom_components.sonoff_device_hub.catalog.registry import Registry, Response, read_local_catalog
from custom_components.sonoff_device_hub.runtime.const import (
    DEFAULT_EXTENSIONS_REF,
    DEFAULT_EXTENSIONS_REPOSITORY,
    PAGES_BASE_URL,
    PUBLISHED_CATALOG_URL,
)
from custom_components.sonoff_device_hub.catalog.registry_schema import CatalogError
from custom_components.sonoff_device_hub.catalog.public_urls import PublicResolver
from support.catalog_sample import sample_catalog_bytes, sample_catalog_text


DEVICE = {
    "id": "tp-wgzba",
    "manufacturer": "SONOFF",
    "model": "TP-WGZBA",
    "match_rules": [
        {"id": "tp-zha", "integration": "zha", "predicates": {"manufacturer": "SONOFF", "model": "TP-WGZBA"}},
        {"id": "tp-mqtt", "integration": "mqtt", "predicates": {"manufacturer": "SONOFF", "model_id": "TP-WGZBA"}},
    ],
    "blueprints": {"door_window_link_tp_wgzba": ["zha"]},
    "quirks": ["tp-wgzba-quirk"],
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
    """Exercise single-request Pages refresh and isolated local files."""

    async def asyncSetUp(self):
        """Make independent cache and HA config paths for each test."""
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.hass = FakeHass()
        self.hass.config = SimpleNamespace(path=lambda *parts: str(self.root.joinpath(*parts)))
        self.cache = self.root / ".storage" / "sonoff_device_hub.catalog"
        self.fetch = AsyncMock()

    def catalog(self, version="1.0.0"):
        """Build a valid schema 1 body with one device, Blueprint and Quirk."""
        return json.dumps({
            "schema_version": 1, "dashboard": {},
            "devices": [{
                "id": DEVICE["id"], "manufacturer": DEVICE["manufacturer"], "model": DEVICE["model"],
                "match_rules": DEVICE["match_rules"],
                "blueprints": {"door_window_link_tp_wgzba": ["zha"]}, "quirks": ["tp-wgzba-quirk"],
            }],
            "blueprints": {"door_window_link_tp_wgzba": {
                "version": version,
                "import_url": (
                    f"https://github.com/{DEFAULT_EXTENSIONS_REPOSITORY}/blob/"
                    f"{DEFAULT_EXTENSIONS_REF}/blueprints/automation/sonoff/"
                    "door_window_link_tp_wgzba.yaml"
                ),
            }},
            "quirks": {"tp-wgzba-quirk": {
                "version": "1.0.0",
                "download_url": (
                    f"{PAGES_BASE_URL}/quirks/tp-wgzba-quirk/1.0.0/quirk.py"
                ),
            }},
        }).encode()

    async def test_reload_after_array_cache(self):
        """Discard obsolete device arrays and fetch the mapping without a stale ETag."""
        registry = Registry(self.hass, self.cache, EventLog(), self.fetch, catalog_file="")
        self.fetch.return_value = Response(200, '"current"', self.catalog())
        await registry.async_refresh()
        # Preserve a realistic envelope while simulating the previous wire shape.
        cache = json.loads(registry.path.read_bytes())
        raw = json.loads(cache["wire"])
        raw["devices"][0]["blueprints"] = ["door_window_link_tp_wgzba"]
        cache["wire"] = json.dumps(raw)
        registry.path.write_text(json.dumps(cache), encoding="utf-8")
        reboot = Registry(self.hass, self.cache, EventLog(), self.fetch, catalog_file="")
        await reboot.async_load()
        self.assertIsNone(reboot.catalog)
        self.assertFalse(reboot.path.exists())
        self.fetch.reset_mock()
        self.assertEqual((await reboot.async_refresh())["outcome"], "updated")
        self.fetch.assert_awaited_once_with(None)
        self.assertEqual(reboot.catalog.raw, self.catalog())

    async def test_official_uses_one_request_per_refresh(self):
        """Cache valid bytes, replace a changed catalog, and reject an invalid body."""
        registry = Registry(self.hass, self.cache, EventLog(), self.fetch, catalog_file="")
        await registry.async_load()
        original = self.catalog()
        self.fetch.return_value = Response(200, '"v3"', original)
        self.assertEqual((await registry.async_refresh())["outcome"], "updated")
        for response, error in (
            (Response(304), None),
            (Response(200, body=b"{}"), "invalid_schema"),
        ):
            self.fetch.reset_mock()
            self.fetch.return_value = response
            self.assertEqual((await registry.async_refresh())["safe_error"], error)
            self.fetch.assert_awaited_once_with('"v3"')
            self.assertEqual(registry.catalog.raw, original)
        updated = self.catalog(version="2.0.0")
        self.fetch.reset_mock()
        self.fetch.return_value = Response(200, '"v4"', updated)
        self.assertIsNone((await registry.async_refresh())["safe_error"])
        self.assertEqual(registry.catalog.raw, updated)
        self.fetch.side_effect = TimeoutError
        self.assertEqual((await registry.async_refresh())["safe_error"], "timeout")
        self.assertEqual(registry.catalog.raw, updated)

    async def test_refresh_compares_extensions_before_the_panel_sees_it(self):
        """A finished refresh includes the version comparison; a rejected body does not."""
        registry = Registry(self.hass, self.cache, EventLog(), self.fetch, catalog_file="")
        await registry.async_load()
        seen = []

        async def after_catalog():
            seen.append(registry.outcome)

        registry.after_catalog = after_catalog
        self.fetch.return_value = Response(200, '"v3"', self.catalog())
        self.assertEqual((await registry.async_refresh())["outcome"], "updated")
        self.fetch.return_value = Response(304)
        self.assertEqual((await registry.async_refresh())["outcome"], "unchanged")
        self.fetch.return_value = Response(200, body=b"{}")
        self.assertEqual((await registry.async_refresh())["safe_error"], "invalid_schema")
        self.assertEqual(seen, ["refreshing", "refreshing"])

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
        self.assertEqual(registry.catalog.data["blueprints"]["door_window_link_tp_wgzba"]["version"], "2.0.0")
        path.write_bytes(b"invalid")
        self.assertEqual((await registry.async_refresh())["safe_error"], "invalid_json")
        self.assertEqual(registry.catalog.raw, self.catalog(version="2.0.0"))
        with self.assertRaisesRegex(CatalogError, "invalid_source_path"):
            read_local_catalog(self.hass, "../private.json")
        other = Registry(self.hass, self.cache, EventLog(), self.fetch, catalog_file="")
        await other.async_load()
        self.assertIsNone(other.catalog)
        self.fetch.assert_not_awaited()

    async def test_options_validate_target_before_switching(self):
        """Keep existing options on failure and reuse the verified official cache."""
        raw = sample_catalog_bytes()
        initial = {"other_option": "kept"}
        registry = Registry(self.hass, self.cache, EventLog(), self.fetch, mode="official")
        await registry.async_load()
        self.fetch.return_value = Response(200, '"official"', self.catalog())
        await registry.async_refresh()
        entry = SimpleNamespace(options=initial, runtime_data=SimpleNamespace(registry=registry))
        flow = DeviceHubOptionsFlow(entry)
        with patch.object(flow, "async_create_entry", side_effect=lambda **fields: fields), patch.object(
            flow, "async_show_form", side_effect=lambda **fields: fields,
        ):
            rejected = await flow.async_step_init({"catalog_source": "local", "catalog_json": "{}"})
            self.assertEqual(rejected["errors"], {"base": "invalid_schema"})
            self.assertEqual(entry.options, initial)
            saved = await flow.async_step_init({"catalog_source": "local", "catalog_json": raw.decode()})
            self.assertEqual(saved["data"], {**initial, "catalog_mode": "local", "catalog_url": "",
                                             "catalog_install": False, "catalog_fake_ip": False})
            self.assertEqual(registry.catalog.raw, raw)
            self.assertEqual((await registry.async_refresh(manual=True))["safe_error"], "local_catalog")
            self.fetch.assert_awaited_once()

    async def test_custom_refresh_waits_for_switch_and_isolates_cache(self):
        """One request per refresh, isolated ETags and preservation on invalid switches."""
        raw = sample_catalog_bytes()
        registry = Registry(self.hass, self.cache, EventLog(), mode="official")
        first = "https://example.com/first.json"
        second = "https://example.com/second.json"
        entered, release = asyncio.Event(), asyncio.Event()

        async def fetch_catalog(url, *, etag=None, allow_fake_ip=False, official=False):
            """Hold a refresh while a new source is selected."""
            if url == first and etag:
                entered.set()
                await release.wait()
                return Response(304)
            return Response(200, '"one"' if url == first else '"two"', raw)

        with patch("custom_components.sonoff_device_hub.catalog.registry._fetch_json", side_effect=fetch_catalog) as fetch:
            await registry.async_select("custom", first, None, False)
            first_path = registry.path
            refreshing = asyncio.create_task(registry.async_refresh())
            await asyncio.wait_for(entered.wait(), 2)
            changing = asyncio.create_task(registry.async_select("custom", second, None, True))
            await asyncio.sleep(0)
            self.assertEqual(registry.url, first)
            release.set()
            await refreshing
            await changing
            self.assertEqual(fetch.await_args_list, [
                call(first, etag=None, allow_fake_ip=False, official=False),
                call(first, etag='"one"', allow_fake_ip=False, official=False),
                call(second, etag=None, allow_fake_ip=False, official=False),
            ])
            self.assertEqual(registry.url, second)
            self.assertNotEqual(registry.path, first_path)
            self.assertFalse(registry.allow_install)
            await registry.async_select("custom", second, None, True)
            self.assertTrue(registry.allow_install)
            with self.assertRaisesRegex(CatalogError, "invalid_source_path"):
                await registry.async_select("custom", "https://127.0.0.1/catalog.json", None, False)
            with self.assertRaises(CatalogError):
                await registry.async_select("local", "", "{}", False)
            self.assertEqual(registry.url, second)
            self.assertEqual(registry.catalog.etag, '"two"')

    async def test_pasted_source_restores_without_network(self):
        """Pasted state survives restart, handles same revision updates, and revokes prior trust."""
        raw = sample_catalog_text()
        registry = Registry(self.hass, self.cache, EventLog(), mode="official")
        await registry.async_select("local", "", raw, True)
        self.assertFalse(registry.allow_install)
        await registry.async_select("local", "", None, True)
        self.assertTrue(registry.allow_install)
        changed = raw.replace("TP-WGZBA Weekly Schedule", "Fork schedule")
        await registry.async_select("local", "", changed, True)
        self.assertFalse(registry.allow_install)
        restored = Registry(self.hass, self.cache, EventLog(), self.fetch, mode="local")
        await restored.async_load()
        self.assertEqual(restored.catalog.raw, changed.encode())
        self.assertEqual((await restored.async_refresh(manual=True))["safe_error"], "local_catalog")
        self.fetch.assert_not_awaited()

    async def test_remembered_url_and_paste_survive_other_sources(self):
        """Keep the last custom URL and pasted catalog after another source is saved."""
        raw = sample_catalog_text()
        url = "https://example.com/catalog.json"
        registry = Registry(self.hass, self.cache, EventLog(), mode="official")
        with patch(
            "custom_components.sonoff_device_hub.catalog.registry._fetch_json",
            return_value=Response(200, '"saved"', sample_catalog_bytes()),
        ) as fetch:
            await registry.async_select("custom", url, None, False)
            await registry.async_select("local", "", raw, False)
            self.assertEqual(registry.url, url)
            self.assertEqual(registry.remembered_pasted(), raw)
            await registry.async_select("official", "", None, False)
            self.assertEqual(registry.mode, "official")
            self.assertEqual(registry.url, url)
            self.assertEqual(registry.remembered_pasted(), raw)
            fetch.assert_awaited_with(PUBLISHED_CATALOG_URL, etag=None, allow_fake_ip=False, official=True)
        await registry.async_select("local", "", None, False)
        self.assertEqual(registry.catalog.raw.decode(), raw)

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

    async def test_fake_ip_validation_error(self):
        """Only suggest proxy opt-in when it can resolve the DNS rejection."""
        registry = Registry(self.hass, self.cache, EventLog(), mode="official")
        # Use the real aiohttp connector so wrapped DNS failures reach the form.
        for hosts, code in ((["198.18.0.1"], "fake_ip_blocked"),
                            (["198.18.0.1", "192.168.1.1"], "offline")):
            with patch("aiohttp.resolver.ThreadedResolver.resolve", return_value=[{"host": ip} for ip in hosts]):
                with self.assertRaisesRegex(CatalogError, code):
                    await registry.async_select("custom", "https://example.com/catalog.json", None, False)
            self.assertEqual(registry.mode, "official")

    async def test_fake_ip_custom_source(self):
        """Require explicit opt-in and revoke install approval when DNS policy changes."""
        registry = Registry(self.hass, self.cache, EventLog(), mode="official")
        url = "https://example.com/catalog.json"
        with patch("custom_components.sonoff_device_hub.catalog.registry._fetch_json",
                   return_value=Response(200, None, self.catalog())) as fetch:
            await registry.async_select("custom", url, None, False, allow_fake_ip=True)
            fetch.assert_awaited_with(url, etag=None, official=False, allow_fake_ip=True)
            options = registry.source_options()
            restored = Registry(self.hass, self.cache, EventLog(), mode="custom", url=url)
            await restored.async_restore_source(options)
            self.assertTrue(restored.allow_fake_ip)
            # Saving the same URL with strict DNS must repeat validation.
            await registry.async_select("custom", url, None, True)
            self.assertFalse(registry.allow_install)
            fetch.assert_awaited_with(url, etag=None, official=False, allow_fake_ip=False)
            await registry.async_select("local", "", sample_catalog_text(), False, allow_fake_ip=True)
            self.assertFalse(registry.allow_fake_ip)

    async def test_catalog_links_project_updates_by_id(self):
        """Render device bindings and update flags by stable id."""
        raw = sample_catalog_text()
        registry = Registry(self.hass, self.cache, EventLog(), mode="official")
        await registry.async_select("local", "", raw, False)
        devices = ([LocalDevice("tp", "Panel", "SONOFF", "TP-WGZBA", None, "zha")], 0)
        updates = {("zha_quirk", "tp-wgzba-quirk"), ("dashboard_card", "tp-wgzba-schedule-card"),
                   ("blueprint", "door_window_link_tp_wgzba")}
        view = build_view(devices, registry.catalog.data, "0.4.0", updates)
        self.assertTrue(view.devices[0]["update_available"])
        self.assertIn("door_window_link_tp_wgzba", {row["id"] for row in view.blueprints("tp")})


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
