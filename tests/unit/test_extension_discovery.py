"""New extensions follow catalog associations, not versions or local pairing dates."""

import asyncio
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from homeassistant.core import HomeAssistant

from custom_components.sonoff_device_hub.catalog.registry import Response
from custom_components.sonoff_device_hub.catalog.registry_schema import validate_catalog_bundle
from custom_components.sonoff_device_hub.runtime.discovery import LocalDevice, build_view
from custom_components.sonoff_device_hub.runtime.extension_discovery import ExtensionDiscovery
from custom_components.sonoff_device_hub.runtime.runtime import Runtime
from support.catalog_sample import sample_catalog, sample_catalog_bytes


class ExtensionDiscoveryTests(unittest.IsolatedAsyncioTestCase):
    """Exercise the real matcher and HA storage in a disposable configuration."""

    async def asyncSetUp(self):
        """Pair two ZHA valves and one MQTT valve of the same catalog identity."""
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.runtime = Runtime(HomeAssistant(str(folder)), "0.4.8")
        self.registry = self.runtime.registry
        self.discovery = self.runtime.discovery
        self.full = validate_catalog_bundle(sample_catalog_bytes())
        self.initial = deepcopy(self.full)
        self.valve = self.catalog_valve(self.initial)
        self.valve["dashboard"] = []
        self.valve["quirks"] = []
        self.inventory = [
            LocalDevice("a", "A", "SONOFF", "TEST-VALVE", None, "zha"),
            LocalDevice("b", "B", "SONOFF", "TEST-VALVE", None, "zha"),
            LocalDevice("c", "C", "SONOFF", "Valve", "TEST-VALVE", "mqtt"),
        ]

    async def activate(self, data, mode="bundled", key="bundled"):
        """Expose a committed snapshot through the same discovery hook as the runtime."""
        self.registry.mode = mode
        self.registry.source_key = key
        self.registry.catalog = SimpleNamespace(data=data)
        await self.discovery.async_catalog_changed()

    def view(self, user="admin"):
        """Read the current authenticated projection, including a separate version update."""
        updates = {("blueprint", "test_target_link")}
        view = build_view((self.inventory, 0), self.registry.catalog.data, "0.4.8", updates)
        self.discovery.annotate(view, user)
        return view

    def additions(self, user="admin"):
        """Group new items by device for simple assertions across identical devices."""
        return {device["id"]: {item["id"] for item in device.get("new_extensions", [])}
                for device in self.view(user).devices if device.get("new_extensions")}

    @staticmethod
    def catalog_valve(catalog):
        """Locate the valve in each independent copy of the test catalog."""
        # Match by fixture identity so adding or sorting devices cannot change the target.
        return next(d for d in catalog["devices"] if d["id"] == "test-valve")

    @staticmethod
    def receipt(view, device_id):
        """Confirm exactly the additions that were offered for this device."""
        # Receipts belong to a specific HA device regardless of display order.
        device = next(d for d in view.devices if d["id"] == device_id)
        return {"device_id": device["id"], "discovery_token": device["discovery_token"],
                "extensions": device["new_extensions"]}

    async def test_new_platform_only(self):
        """Announce a new platform without notifying existing ZHA users again."""
        await self.activate(self.full)
        key = "test_target_link"
        # The same valve already has an MQTT card, so it stays visible.
        changed = deepcopy(self.full)
        self.catalog_valve(changed)["blueprints"][key].append("mqtt")
        await self.activate(changed)
        self.assertEqual(self.additions(), {"c": {key}})
        view = self.view()
        self.assertTrue(await self.discovery.async_seen(view, "admin", self.receipt(view, "c")))
        await self.activate(changed)
        self.assertEqual(self.additions(), {})

    async def test_quirk_only_changes_zha_counts_updates_and_new(self):
        """A shared Blueprint stays available on both integrations when a Quirk is added."""
        changed = deepcopy(self.full)
        self.catalog_valve(changed)["dashboard"] = []
        for doc in (self.initial, changed):
            self.catalog_valve(doc)["blueprints"]["test_target_link"] = ["zha", "mqtt"]
        await self.activate(self.initial)
        await self.activate(changed)
        updates = {("zha_quirk", "test-valve-quirk")}
        view = build_view((self.inventory, 0), changed, "0.4.8", updates)
        self.discovery.annotate(view, "admin")
        for device in view.devices:
            is_zha = device["integration"] == "zha"
            matched = {(item["type"], item["id"]) for item in device["applicable_extensions"]
                       if item["state"] == "compatible"}
            expected = {("blueprint", "test_target_link")}
            if is_zha:
                expected |= updates
            self.assertEqual(matched, expected)
            self.assertEqual(device["compatible_count"], len(expected))
            self.assertEqual(device["update_available"], is_zha)
            self.assertEqual(device.get("new_extensions", []), [
                {"type": "zha_quirk", "id": "test-valve-quirk"},
            ] if is_zha else [])
        self.assertEqual(len(view.devices), 3)

    async def test_mqtt_valve_appears_only_when_a_card_matches(self):
        """A Quirk alone cannot list an MQTT device or mask its first compatible card."""
        changed = deepcopy(self.full)
        valve = self.catalog_valve(changed)
        valve["blueprints"] = {}
        valve["dashboard"] = []
        await self.activate(changed)
        self.assertEqual([row["id"] for row in self.view().devices], ["a", "b"])
        valve["dashboard"] = ["test-valve-card"]
        await self.activate(changed)
        self.assertEqual(self.additions(), {"c": {"test-valve-card"}})
        view = build_view((self.inventory, 0), changed, "0.4.8", {("dashboard_card", "test-valve-card")})
        self.assertEqual([(row["id"], row["compatible_count"], row["update_available"]) for row in view.devices],
                         [("a", 1, False), ("b", 1, False), ("c", 1, True)])

    async def test_bindings_users_and_restart(self):
        """Readers share a model and integration, but not accounts or version state."""
        await self.activate(self.initial)
        self.assertEqual(self.additions(), {})
        await self.activate(self.full)
        expected = {"a": {"test-valve-quirk"}, "b": {"test-valve-quirk"}, "c": {"test-valve-card"}}
        self.assertEqual(self.additions(), expected)
        view = self.view()
        request = self.receipt(view, "a")
        self.assertFalse(await self.discovery.async_seen(view, "other", request))
        self.assertFalse(await self.discovery.async_seen(view, "admin", {**request, "device_id": "c"}))
        self.assertTrue(await self.discovery.async_seen(view, "admin", request))
        self.assertTrue(await self.discovery.async_seen(view, "admin", request))
        self.discovery = ExtensionDiscovery(self.registry)
        await self.activate(self.full)
        self.assertEqual(self.additions(), {"c": {"test-valve-card"}})
        self.assertEqual(self.additions("other"), expected)
        self.assertEqual([row["id"] for row in self.view().devices if row["update_available"]], ["a", "b"])

    async def test_only_committed_refreshes_advance_discovery(self):
        """Exercise the runtime hook with rejected, identical, changed and cached responses."""
        changed = sample_catalog()
        self.catalog_valve(changed)["blueprints"]["test_contact_link"] = ["zha", "mqtt"]
        snapshots = [
            validate_catalog_bundle(sample_catalog_bytes()),
            None,
            validate_catalog_bundle(json.dumps(changed).encode()),
            validate_catalog_bundle(json.dumps(changed).encode()),
            None,
        ]

        async def load_bundled(registry=self.registry):
            data = snapshots.pop(0)
            if data is None:
                raise CatalogError("package_invalid")
            from datetime import UTC, datetime
            registry.catalog = SimpleNamespace(data=data, digest="bundled", checked=datetime.now(UTC))
            registry.mode = "bundled"
            registry.outcome = "updated"
            registry.error = None

        from custom_components.sonoff_device_hub.catalog.registry_schema import CatalogError
        with (
            patch.object(self.registry, "async_load_bundled", load_bundled),
            patch.object(self.runtime, "async_refresh_extension_updates", AsyncMock()),
        ):
            self.registry.after_catalog = self.runtime.async_catalog_changed
            self.assertEqual((await self.registry.async_refresh())["outcome"], "updated")
            self.assertEqual(self.additions(), {})
            self.assertEqual((await self.registry.async_refresh())["safe_error"], "package_invalid")
            self.assertEqual(self.additions(), {})
            self.assertEqual((await self.registry.async_refresh())["outcome"], "updated")
            self.assertEqual(len(self.additions()), 3)
            view = self.view()
            self.assertTrue(await self.discovery.async_seen(view, "admin", self.receipt(view, "a")))
            self.assertEqual((await self.registry.async_refresh())["outcome"], "updated")
            self.assertEqual(self.additions(), {"c": {"test_contact_link"}})
            self.assertEqual((await self.registry.async_refresh())["safe_error"], "package_invalid")
            self.assertEqual(self.additions(), {"c": {"test_contact_link"}})

    async def test_first_switch_return_and_package_replacement(self):
        """Compare new sources to the previous one and returning sources to themselves."""
        await self.activate(self.initial)
        await self.activate(self.full, "custom", "remote:https://example.test/one")
        view = self.view()
        request = self.receipt(view, "a")
        self.assertTrue(await self.discovery.async_seen(view, "admin", request))
        await self.activate(self.full, "custom", "remote:https://example.test/two")
        self.assertEqual(self.additions(), {})
        await self.activate(self.full, "custom", "remote:https://example.test/one")
        self.assertEqual(self.additions(), {"c": {"test-valve-card"}})
        await self.activate(self.full)
        self.assertEqual(len(self.additions()), 3)
        self.assertFalse(await self.discovery.async_seen(self.view(), "admin", request))
        await self.activate(self.initial, "local", "pasted")
        await self.activate(self.full, "package", "package:first")
        self.assertEqual(len(self.additions()), 3)
        newer = deepcopy(self.full)
        self.catalog_valve(newer)["blueprints"]["test_contact_link"] = ["zha", "mqtt"]
        await self.activate(newer, "package", "package:second")
        self.assertEqual(self.additions()["c"], {"test-valve-card", "test_contact_link"})
        await self.activate(self.initial, "local", "pasted")
        self.assertEqual(self.additions(), {})
        self.assertNotIn("example.test", str(await self.discovery.store.async_load()))

    async def test_partial_receipt_and_concurrent_addition(self):
        """An old detail cannot clear a later association; partial reads merge safely."""
        await self.activate(self.initial)
        await self.activate(self.full)
        old = self.receipt(self.view(), "a")
        self.catalog_valve(self.full)["blueprints"]["test_contact_link"] = ["zha", "mqtt"]
        await self.activate(self.full)
        view = self.view()
        self.assertFalse(await self.discovery.async_seen(view, "admin", old))
        request = self.receipt(view, "a")
        self.assertEqual(len(request["extensions"]), 2)
        self.assertFalse(await self.discovery.async_seen(view, "admin", {
            **request, "extensions": [{"type": "blueprint", "id": "unrelated"}],
        }))
        first, second = ({**request, "extensions": [item]} for item in request["extensions"])
        self.assertTrue(await self.discovery.async_seen(view, "admin", first))
        self.assertEqual(len(self.additions()["a"]), 1)
        results = await asyncio.gather(
            self.discovery.async_seen(view, "admin", second),
            self.discovery.async_seen(view, "other", self.receipt(self.view("other"), "c")),
        )
        self.assertEqual(results, [True, True])
        self.assertEqual(set(self.additions()), {"c"})
        self.assertEqual(set(self.additions("other")), {"a", "b"})

    async def test_pairing_version_artwork_and_temporary_card_failure(self):
        """Do not announce historical support, version changes, or restored downloads."""
        devices, self.inventory = self.inventory, []
        await self.activate(self.full)
        self.inventory = devices
        self.catalog_valve(self.full)["image"] = "https://example.test/replacement.png"
        self.full["quirks"]["test-valve-quirk"]["version"] = "1.1.0"
        card = next(card for card in self.full["dashboard"] if card["id"] == "test-valve-card")
        url, card["download_url"] = card["download_url"], None
        await self.activate(self.full)
        card["download_url"] = url
        await self.activate(self.full)
        self.assertEqual(self.additions(), {})

    async def test_card_only_matching_and_storage_failure(self):
        """A card may be the sole MQTT match. A failed save must leave its badge."""
        await self.activate(self.initial)
        self.catalog_valve(self.full)["match_rules"] = [
            rule for rule in self.valve["match_rules"] if rule["integration"] == "zha"
        ]
        await self.activate(self.full)
        view = self.view()
        self.assertIsNone(view.supported_models["c"])
        self.assertEqual(self.additions()["c"], {"test-valve-card"})
        with patch.object(self.discovery.store, "async_save", AsyncMock(side_effect=OSError)):
            self.assertFalse(await self.discovery.async_seen(view, "admin", self.receipt(view, "c")))
        self.assertEqual(self.additions()["c"], {"test-valve-card"})
