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
        self.valve = self.initial["devices"][-1]
        self.valve["dashboard"] = []
        self.valve["quirks"] = []
        self.inventory = [
            LocalDevice("a", "A", "SONOFF", "TRV-ZBL", None, "zha"),
            LocalDevice("b", "B", "SONOFF", "TRV-ZBL", None, "zha"),
            LocalDevice("c", "C", "SONOFF", "Valve", "TRV-ZBL", "mqtt"),
        ]

    async def activate(self, data, mode="official", key="official"):
        """Expose a committed snapshot through the same discovery hook as the runtime."""
        self.registry.mode = mode
        self.registry.source_key = key
        self.registry.catalog = SimpleNamespace(data=data)
        await self.discovery.async_catalog_changed()

    def view(self, user="admin"):
        """Read the current authenticated projection, including a separate version update."""
        updates = {("blueprint", "trv_target_temperature_link_tp_wgzba")}
        view = build_view((self.inventory, 0), self.registry.catalog.data, "0.4.8", updates)
        self.discovery.annotate(view, user)
        return view

    def additions(self, user="admin"):
        """Group new items by device for simple assertions across identical devices."""
        return {device["id"]: {item["id"] for item in device.get("new_extensions", [])}
                for device in self.view(user).devices if device.get("new_extensions")}

    @staticmethod
    def receipt(device):
        """Confirm exactly the additions that were offered for this device."""
        return {"device_id": device["id"], "discovery_token": device["discovery_token"],
                "extensions": device["new_extensions"]}

    async def test_new_platform_only(self):
        """Announce a new platform without notifying existing ZHA users again."""
        await self.activate(self.full)
        key = "trv_target_temperature_link_tp_wgzba"
        # The same valve already has an MQTT card, so it stays visible.
        changed = deepcopy(self.full)
        changed["devices"][-1]["blueprints"][key].append("mqtt")
        await self.activate(changed)
        self.assertEqual(self.additions(), {"c": {key}})
        view = self.view()
        self.assertTrue(await self.discovery.async_seen(view, "admin", self.receipt(view.devices[-1])))
        await self.activate(changed)
        self.assertEqual(self.additions(), {})

    async def test_quirk_only_changes_zha_counts_updates_and_new(self):
        """A shared Blueprint stays available on both integrations when a Quirk is added."""
        changed = deepcopy(self.full)
        changed["devices"][-1]["dashboard"] = []
        for doc in (self.initial, changed):
            doc["devices"][-1]["blueprints"]["trv_target_temperature_link_tp_wgzba"] = ["zha", "mqtt"]
        await self.activate(self.initial)
        await self.activate(changed)
        updates = {("zha_quirk", "trv-zbl-quirk")}
        view = build_view((self.inventory, 0), changed, "0.4.8", updates)
        self.discovery.annotate(view, "admin")
        for device in view.devices:
            is_zha = device["integration"] == "zha"
            matched = {(item["type"], item["id"]) for item in device["applicable_extensions"]
                       if item["state"] == "compatible"}
            expected = {("blueprint", "trv_target_temperature_link_tp_wgzba")}
            if is_zha:
                expected |= updates
            self.assertEqual(matched, expected)
            self.assertEqual(device["compatible_count"], len(expected))
            self.assertEqual(device["update_available"], is_zha)
            self.assertEqual(device.get("new_extensions", []), [
                {"type": "zha_quirk", "id": "trv-zbl-quirk"},
            ] if is_zha else [])
        self.assertEqual(len(view.devices), 3)

    async def test_mqtt_valve_appears_only_when_a_card_matches(self):
        """A Quirk alone cannot list an MQTT device or mask its first compatible card."""
        changed = deepcopy(self.full)
        valve = changed["devices"][-1]
        valve["blueprints"] = {}
        valve["dashboard"] = []
        await self.activate(changed)
        self.assertEqual([row["id"] for row in self.view().devices], ["a", "b"])
        valve["dashboard"] = ["trv-schedule-card"]
        await self.activate(changed)
        self.assertEqual(self.additions(), {"c": {"trv-schedule-card"}})
        view = build_view((self.inventory, 0), changed, "0.4.8", {("dashboard_card", "trv-schedule-card")})
        self.assertEqual([(row["id"], row["compatible_count"], row["update_available"]) for row in view.devices],
                         [("a", 1, False), ("b", 1, False), ("c", 1, True)])

    async def test_bindings_users_and_restart(self):
        """Readers share a model and integration, but not accounts or version state."""
        await self.activate(self.initial)
        self.assertEqual(self.additions(), {})
        await self.activate(self.full)
        expected = {"a": {"trv-zbl-quirk"}, "b": {"trv-zbl-quirk"}, "c": {"trv-schedule-card"}}
        self.assertEqual(self.additions(), expected)
        view = self.view()
        request = self.receipt(view.devices[0])
        self.assertFalse(await self.discovery.async_seen(view, "other", request))
        self.assertFalse(await self.discovery.async_seen(view, "admin", {**request, "device_id": "c"}))
        self.assertTrue(await self.discovery.async_seen(view, "admin", request))
        self.assertTrue(await self.discovery.async_seen(view, "admin", request))
        self.discovery = ExtensionDiscovery(self.registry)
        await self.activate(self.full)
        self.assertEqual(self.additions(), {"c": {"trv-schedule-card"}})
        self.assertEqual(self.additions("other"), expected)
        self.assertEqual([row["id"] for row in self.view().devices if row["update_available"]], ["a", "b"])

    async def test_only_committed_refreshes_advance_discovery(self):
        """Exercise the runtime hook with rejected, identical, changed and cached responses."""
        changed = sample_catalog()
        changed["devices"][-1]["blueprints"]["door_window_link_tp_wgzba"] = ["zha", "mqtt"]
        fetch = AsyncMock(side_effect=[
            Response(200, body=sample_catalog_bytes()), Response(200, body=b"{}"),
            Response(200, body=json.dumps(changed).encode()), Response(304), Response(503),
        ])
        with (
            patch("custom_components.sonoff_device_hub.catalog.registry._fetch_json", fetch),
            patch.object(self.runtime, "async_refresh_extension_updates", AsyncMock()),
        ):
            self.assertEqual((await self.registry.async_refresh())["outcome"], "updated")
            self.assertEqual(self.additions(), {})
            self.assertEqual((await self.registry.async_refresh())["outcome"], "error")
            self.assertEqual(self.additions(), {})
            self.assertEqual((await self.registry.async_refresh())["outcome"], "updated")
            self.assertEqual(len(self.additions()), 3)
            view = self.view()
            self.assertTrue(await self.discovery.async_seen(view, "admin", self.receipt(view.devices[0])))
            for expected in ("unchanged", "error"):
                self.assertEqual((await self.registry.async_refresh())["outcome"], expected)
                self.assertEqual(self.additions(), {"c": {"door_window_link_tp_wgzba"}})

    async def test_first_switch_return_and_package_replacement(self):
        """Compare new sources to the previous one and returning sources to themselves."""
        await self.activate(self.initial)
        await self.activate(self.full, "custom", "remote:https://example.test/one")
        view = self.view()
        request = self.receipt(view.devices[0])
        self.assertTrue(await self.discovery.async_seen(view, "admin", request))
        await self.activate(self.full, "custom", "remote:https://example.test/two")
        self.assertEqual(self.additions(), {})
        await self.activate(self.full, "custom", "remote:https://example.test/one")
        self.assertEqual(self.additions(), {"c": {"trv-schedule-card"}})
        await self.activate(self.full)
        self.assertEqual(len(self.additions()), 3)
        self.assertFalse(await self.discovery.async_seen(self.view(), "admin", request))
        await self.activate(self.initial, "local", "pasted")
        await self.activate(self.full, "package", "package:first")
        self.assertEqual(len(self.additions()), 3)
        newer = deepcopy(self.full)
        newer["devices"][-1]["blueprints"]["door_window_link_tp_wgzba"] = ["zha", "mqtt"]
        await self.activate(newer, "package", "package:second")
        self.assertEqual(self.additions()["c"], {"trv-schedule-card", "door_window_link_tp_wgzba"})
        await self.activate(self.initial, "local", "pasted")
        self.assertEqual(self.additions(), {})
        self.assertNotIn("example.test", str(await self.discovery.store.async_load()))

    async def test_partial_receipt_and_concurrent_addition(self):
        """An old detail cannot clear a later association; partial reads merge safely."""
        await self.activate(self.initial)
        await self.activate(self.full)
        old = self.receipt(self.view().devices[0])
        self.full["devices"][-1]["blueprints"]["door_window_link_tp_wgzba"] = ["zha", "mqtt"]
        await self.activate(self.full)
        view = self.view()
        self.assertFalse(await self.discovery.async_seen(view, "admin", old))
        request = self.receipt(view.devices[0])
        self.assertEqual(len(request["extensions"]), 2)
        self.assertFalse(await self.discovery.async_seen(view, "admin", {
            **request, "extensions": [{"type": "blueprint", "id": "unrelated"}],
        }))
        first, second = ({**request, "extensions": [item]} for item in request["extensions"])
        self.assertTrue(await self.discovery.async_seen(view, "admin", first))
        self.assertEqual(len(self.additions()["a"]), 1)
        results = await asyncio.gather(
            self.discovery.async_seen(view, "admin", second),
            self.discovery.async_seen(view, "other", self.receipt(self.view("other").devices[2])),
        )
        self.assertEqual(results, [True, True])
        self.assertEqual(set(self.additions()), {"c"})
        self.assertEqual(set(self.additions("other")), {"a", "b"})

    async def test_pairing_version_artwork_and_temporary_card_failure(self):
        """Do not announce historical support, version changes, or restored downloads."""
        devices, self.inventory = self.inventory, []
        await self.activate(self.full)
        self.inventory = devices
        self.full["devices"][-1]["image"] = "https://example.test/replacement.png"
        self.full["quirks"]["trv-zbl-quirk"]["version"] = "1.1.0"
        card = next(card for card in self.full["dashboard"] if card["id"] == "trv-schedule-card")
        url, card["download_url"] = card["download_url"], None
        await self.activate(self.full)
        card["download_url"] = url
        await self.activate(self.full)
        self.assertEqual(self.additions(), {})

    async def test_card_only_matching_and_storage_failure(self):
        """A card may be the sole MQTT match. A failed save must leave its badge."""
        await self.activate(self.initial)
        self.full["devices"][-1]["match_rules"] = self.valve["match_rules"][:1]
        await self.activate(self.full)
        view = self.view()
        self.assertIsNone(view.supported_models["c"])
        self.assertEqual(self.additions()["c"], {"trv-schedule-card"})
        with patch.object(self.discovery.store, "async_save", AsyncMock(side_effect=OSError)):
            self.assertFalse(await self.discovery.async_seen(view, "admin", self.receipt(view.devices[2])))
        self.assertEqual(self.additions()["c"], {"trv-schedule-card"})
