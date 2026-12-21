"""Supported catalog list and model detail projection."""

from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from homeassistant.core import HomeAssistant

from custom_components.sonoff_device_hub.runtime.discovery import (
    LocalDevice, build_view, build_supported_devices, catalog_device_detail,
)
from custom_components.sonoff_device_hub.catalog.registry_schema import validate_catalog_bundle
from custom_components.sonoff_device_hub.runtime.runtime import Runtime
from support.catalog_sample import sample_catalog_bytes


class SupportedDevicesTests(unittest.IsolatedAsyncioTestCase):
    """Project published Catalog identities with optional in-home overlay."""

    @classmethod
    def setUpClass(cls):
        """Validate the in-code schema 1 sample."""
        cls.data = validate_catalog_bundle(sample_catalog_bytes())
        cls.index_ids = [device["id"] for device in cls.data["devices"]]

    def test_platform_scoped_blueprint_queries(self):
        """Select by actual integration even when no valve is paired."""
        data = validate_catalog_bundle(sample_catalog_bytes())
        panel = next(d for d in data["devices"] if d["id"] == "tp-wgzba")
        door = "door_window_link_tp_wgzba"
        link = "trv_target_temperature_link_tp_wgzba"
        panel["blueprints"][link] = ["zha", "mqtt"]
        # Only the ZHA panel may see the door automation.
        inventory = [LocalDevice("m", "Panel", "SONOFF", "Panel", "TP-WGZBA", "mqtt")]
        for paired in (False, True):
            if paired:
                inventory.append(LocalDevice("z", "Panel", "SONOFF", "TP-WGZBA", None, "zha"))
            view = build_view((inventory, 0), data, "test", {("blueprint", door)})
            self.assertEqual([row["id"] for row in view.blueprints("m")], [link])
            self.assertEqual(view.extension(door, "m")["match"]["state"], "incompatible")
            mqtt = next(d for d in view.devices if d["id"] == "m")
            self.assertEqual(mqtt["compatible_count"], 1)
            self.assertFalse(mqtt["update_available"])
            if paired:
                self.assertCountEqual([row["id"] for row in view.blueprints("z")], [door, link])

    def test_lists_every_catalog_device_with_empty_inventory(self):
        """Supported rows exist even when HA has no matched hardware."""
        rows = build_supported_devices(([], 0), self.data)
        ids = [row["id"] for row in rows]
        self.assertEqual(ids, sorted(self.index_ids))
        self.assertTrue(all(row["matched_count"] == 0 for row in rows))
        tp = next(row for row in rows if row["id"] == "tp-wgzba")
        self.assertIn("zha", tp["integrations"])
        self.assertIn("mqtt", tp["integrations"])
        self.assertGreater(tp["extension_count"], 0)

    def test_in_home_overlay_does_not_hide_unpaired(self):
        """Paired and unpaired models both appear; only match counts differ."""
        inventory = [
            LocalDevice("zha-tp", "TP", "SONOFF", "TP-WGZBA", None, "zha"),
        ]
        rows = {row["id"]: row for row in build_supported_devices((inventory, 0), self.data)}
        self.assertEqual(set(rows), set(self.index_ids))
        self.assertEqual(rows["tp-wgzba"]["matched_count"], 1)
        self.assertEqual(rows["tp-wgzba"]["matched_device_ids"], ["zha-tp"])
        self.assertEqual(rows["trv-zbl"]["matched_count"], 0)

    def test_quirk_only_model_keeps_mqtt_in_home_and_model_updates(self):
        """Supported retains the full model even when My Devices has no applicable extension."""
        data = validate_catalog_bundle(sample_catalog_bytes())
        valve = next(item for item in data["devices"] if item["id"] == "trv-zbl")
        valve.update(blueprints={}, dashboard=[])
        inventory = ([LocalDevice("valve", "Valve", "SONOFF", "Valve", "TRV-ZBL", "mqtt")], 0)
        rows = build_supported_devices(inventory, data, {("zha_quirk", "trv-zbl-quirk")})
        row = next(item for item in rows if item["id"] == "trv-zbl")
        self.assertEqual(row["matched_device_ids"], ["valve"])
        self.assertEqual(row["extension_count"], 1)
        self.assertTrue(row["update_available"])
        self.assertEqual(catalog_device_detail(data, "trv-zbl")["quirks"][0]["id"], "trv-zbl-quirk")

    def test_catalog_detail_labels_card_integrations(self):
        """Model detail keeps zha/mqtt labels on dashboard cards."""
        detail = catalog_device_detail(self.data, "trv-zbl")
        self.assertIsNotNone(detail)
        self.assertEqual(detail["blueprints"][0]["integrations"], ["zha"])
        data = validate_catalog_bundle(sample_catalog_bytes())
        data["devices"][-1]["blueprints"]["trv_target_temperature_link_tp_wgzba"].append("mqtt")
        row = next(r for r in build_supported_devices(([], 0), data) if r["id"] == "trv-zbl")
        self.assertEqual(row["blueprint_count"], 1)
        self.assertEqual(catalog_device_detail(data, "trv-zbl")["blueprints"][0]["integrations"], ["zha", "mqtt"])
        self.assertTrue(detail["quirks"])
        card = next(item for item in detail["dashboard"] if item["id"] == "trv-schedule-card")
        self.assertEqual(card["integrations"], ["mqtt"])

    async def test_device_lists_aggregate_local_extension_updates(self):
        """Mark compatible models using installed versions and one published snapshot."""
        inventory = ([
            LocalDevice("sensor", "Sensor", "SONOFF", "SNZB-02DR2", None, "zha"),
            LocalDevice("contact-zha", "Contact", "SONOFF", "TP-WGZBA", None, "zha"),
            LocalDevice("contact-mqtt", "Contact", "SONOFF", "Contact", "TP-WGZBA", "mqtt"),
            LocalDevice("valve", "Valve", "SONOFF", "Valve", "TRV-ZBL", "mqtt"),
        ], 0)
        folder = Path(self.enterContext(TemporaryDirectory()))
        runtime = Runtime(HomeAssistant(str(folder)), "0.3.2")
        runtime.registry.catalog = SimpleNamespace(data=self.data, digest="0" * 64)
        # Read a Settings-imported Blueprint without a Hub installation record.
        blueprint = folder / "blueprints" / "automation" / runtime.source.blueprint_owner / "remote_source_link_snzb02dr2.yaml"
        blueprint.parent.mkdir(parents=True)
        blueprint.write_text(
            "blueprint:\n  name: Sensor\n  description: |\n    version: 0.9.0\n",
            encoding="utf-8",
        )
        quirks = folder / "zha_quirks"
        quirks.mkdir()
        older = b"installed-quirk\n"
        (quirks / "sonoff_hub_tp_wgzba_quirk_0_9_0.py").write_bytes(older)
        older_digest = sha256(older).hexdigest()
        runtime.quirks = SimpleNamespace(installed_record=Mock(side_effect=lambda extension_id: (
            {"version": "1.2.3", "directory": str(quirks), "digest": older_digest}
            if extension_id == "tp-wgzba-quirk" else None
        )))
        runtime.cards.async_list = AsyncMock(return_value=[
            {"id": "tp-wgzba-schedule-card", "state": "installed", "update_available": True},
        ])

        with patch("custom_components.sonoff_device_hub.runtime.runtime.read_inventory", return_value=inventory):
            await runtime.async_refresh_extension_updates()
            view, _ = await runtime.async_view(include_updates=True)
            supported = await runtime.async_supported_devices()
            runtime.cards.async_list.reset_mock()
            await runtime.async_view(include_updates=True)
            await runtime.async_supported_devices()
            runtime.cards.async_list.assert_not_awaited()
            # A local card can mark Supported even if the local Quirk is current.
            current = b"current-quirk\n"
            (quirks / "sonoff_hub_tp_wgzba_quirk_0_9_0.py").unlink()
            (quirks / "sonoff_hub_tp_wgzba_quirk_1_0_0.py").write_bytes(current)
            runtime.quirks.installed_record.side_effect = None
            runtime.quirks.installed_record.return_value = {
                "version": "0.9.0", "directory": str(quirks), "digest": sha256(current).hexdigest(),
            }
            opened = await runtime.async_supported_devices()
            self.assertTrue(next(row for row in opened if row["id"] == "tp-wgzba")["update_available"])
            await runtime.async_refresh_extension_updates()
            supported_from_cards = await runtime.async_supported_devices()
            runtime.cards.async_list.return_value = [
                {"id": "trv-schedule-card", "state": "installed", "update_available": True},
            ]
            before_refresh, _ = await runtime.async_view(include_updates=True)
            self.assertFalse(next(row for row in before_refresh.devices if row["id"] == "valve")["update_available"])
            await runtime.async_refresh_extension_updates()
            upstream, _ = await runtime.async_view(include_updates=True)
            self.assertTrue(next(row for row in upstream.devices if row["id"] == "valve")["update_available"])

        self.assertEqual({row["id"] for row in view.devices if row["update_available"]}, {"sensor", "contact-zha"})
        self.assertEqual({row["id"] for row in supported if row["update_available"]}, {"snzb-02dr2", "tp-wgzba"})
        self.assertTrue(next(row for row in supported_from_cards if row["id"] == "tp-wgzba")["update_available"])
        for call in runtime.cards.async_list.await_args_list:
            self.assertEqual([card["id"] for card in call.args[0]], ["tp-wgzba-schedule-card", "trv-schedule-card"])
