"""Supported catalog list and model detail projection."""

import asyncio
from datetime import UTC, datetime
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
from custom_components.sonoff_device_hub.panel.websocket import _handle
from support.catalog_sample import sample_catalog_bytes
from support.local_import import HOST, bind_local_blueprints


class SupportedDevicesTests(unittest.IsolatedAsyncioTestCase):
    """Project published Catalog identities with optional in-home overlay."""

    @classmethod
    def setUpClass(cls):
        """Validate the in-code schema 1 sample."""
        cls.data = validate_catalog_bundle(sample_catalog_bytes())
        cls.index_ids = [device["id"] for device in cls.data["devices"]]

    def test_grouped_models_share_extensions_and_keep_physical_identity(self):
        """Match the second model on both platforms without duplicating Supported rows."""
        data = validate_catalog_bundle(sample_catalog_bytes())
        valve = next(d for d in data["devices"] if d["id"] == "test-valve")
        valve["model"].append("TEST-ALIAS")
        for rule in list(valve["match_rules"]):
            field = "model" if rule["integration"] == "zha" else "model_id"
            valve["match_rules"].append(dict(rule, id=rule["id"] + "-alt",
                                             predicates={"manufacturer": "SONOFF", field: "TEST-ALIAS"}))
        # MQTT reports the actual SKU in model_id, while ZHA reports model.
        inventory = ([
            LocalDevice("a", "First", "SONOFF", "TEST-VALVE", None, "zha"),
            LocalDevice("b", "Second", "SONOFF", "TEST-ALIAS", None, "zha"),
            LocalDevice("c", "Third", "SONOFF", "Valve", "TEST-ALIAS", "mqtt"),
        ], 0)
        rows = [row for row in build_supported_devices(inventory, data) if row["id"] == valve["id"]]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["matched_device_ids"], ["a", "b", "c"])
        self.assertEqual(catalog_device_detail(data, valve["id"])["model"], valve["model"])
        view = build_view(inventory, data, "test")
        self.assertEqual(view.card_models["c", "test-valve-card"], valve["id"])
        self.assertEqual({d["id"]: d["model"] for d in view.devices},
                         {"a": "TEST-VALVE", "b": "TEST-ALIAS", "c": "TEST-ALIAS"})
        self.assertIn("TEST-ALIAS", view.blueprints("b")[0]["models"])

    def test_platform_scoped_blueprint_queries(self):
        """Select by actual integration even when no valve is paired."""
        data = validate_catalog_bundle(sample_catalog_bytes())
        panel = next(d for d in data["devices"] if d["id"] == "test-panel")
        door = "test_contact_link"
        link = "test_target_link"
        panel["blueprints"][link] = ["zha", "mqtt"]
        # Only the ZHA panel may see the door automation.
        inventory = [LocalDevice("m", "Panel", "SONOFF", "Panel", "TEST-PANEL", "mqtt")]
        for paired in (False, True):
            if paired:
                inventory.append(LocalDevice("z", "Panel", "SONOFF", "TEST-PANEL", None, "zha"))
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
        panel = next(row for row in rows if row["id"] == "test-panel")
        self.assertIn("zha", panel["integrations"])
        self.assertIn("mqtt", panel["integrations"])
        self.assertGreater(panel["extension_count"], 0)

    def test_in_home_overlay_does_not_hide_unpaired(self):
        """Paired and unpaired models both appear; only match counts differ."""
        inventory = [
            LocalDevice("zha-panel", "Panel", "SONOFF", "TEST-PANEL", None, "zha"),
        ]
        rows = {row["id"]: row for row in build_supported_devices((inventory, 0), self.data)}
        self.assertEqual(set(rows), set(self.index_ids))
        self.assertEqual(rows["test-panel"]["matched_count"], 1)
        self.assertEqual(rows["test-panel"]["matched_device_ids"], ["zha-panel"])
        self.assertEqual(rows["test-valve"]["matched_count"], 0)

    def test_quirk_only_model_keeps_mqtt_in_home_and_model_updates(self):
        """Supported retains the full model even when My Devices has no applicable extension."""
        data = validate_catalog_bundle(sample_catalog_bytes())
        valve = next(item for item in data["devices"] if item["id"] == "test-valve")
        valve.update(blueprints={}, dashboard=[])
        inventory = ([LocalDevice("valve", "Valve", "SONOFF", "Valve", "TEST-VALVE", "mqtt")], 0)
        rows = build_supported_devices(inventory, data, {("zha_quirk", "test-valve-quirk")})
        row = next(item for item in rows if item["id"] == "test-valve")
        self.assertEqual(row["matched_device_ids"], ["valve"])
        self.assertEqual(row["extension_count"], 1)
        self.assertTrue(row["update_available"])
        self.assertEqual(catalog_device_detail(data, "test-valve")["quirks"][0]["id"], "test-valve-quirk")

    def test_catalog_detail_labels_card_integrations(self):
        """Model detail keeps zha/mqtt labels on dashboard cards."""
        detail = catalog_device_detail(self.data, "test-valve")
        self.assertIsNotNone(detail)
        self.assertEqual(detail["blueprints"][0]["integrations"], ["zha"])
        data = validate_catalog_bundle(sample_catalog_bytes())
        valve = next(item for item in data["devices"] if item["id"] == "test-valve")
        valve["blueprints"]["test_target_link"].append("mqtt")
        row = next(r for r in build_supported_devices(([], 0), data) if r["id"] == "test-valve")
        self.assertEqual(row["blueprint_count"], 1)
        self.assertEqual(catalog_device_detail(data, "test-valve")["blueprints"][0]["integrations"], ["zha", "mqtt"])
        self.assertTrue(detail["quirks"])
        card = next(item for item in detail["dashboard"] if item["id"] == "test-valve-card")
        self.assertEqual(card["integrations"], ["mqtt"])

    async def test_overview_shares_inventory_and_rejects_stale_pages(self):
        """Bind both projections to one inventory and one update generation."""
        folder = Path(self.enterContext(TemporaryDirectory()))
        runtime = Runtime(HomeAssistant(str(folder)), "0.3.2")
        runtime.registry.catalog = SimpleNamespace(data=self.data, digest="a" * 64, checked=datetime.now(UTC))
        inventory = ([
            LocalDevice("a", "First", "SONOFF", "TEST-PANEL", None, "zha"),
            LocalDevice("b", "Second", "SONOFF", "Valve", "TEST-VALVE", "mqtt"),
        ], 0)
        connection = Mock()
        msg = {"id": 1, "type": "sonoff_device_hub/get_overview", "limit": 100}
        with patch("custom_components.sonoff_device_hub.panel.websocket.active_runtime", return_value=runtime), \
                patch("custom_components.sonoff_device_hub.runtime.runtime.read_inventory", return_value=inventory) as read:
            await _handle(runtime.hass, connection, msg)
            read.assert_called_once()
            reply = connection.send_result.call_args.args[1]
            self.assertEqual(reply["catalog"]["freshness"], "fresh")
            self.assertEqual(reply["update_revision"], 0)
            # Compare both projections with the original individual endpoints.
            expected = build_view(inventory, self.data, "0.3.2").devices
            for row in expected:
                row.pop("applicable_extensions")
            self.assertEqual(reply["items"], expected + await runtime.async_supported_devices())
            # Pages cross the My Devices / Supported boundary without another scan.
            read.reset_mock()
            collected = []
            cursor = None
            while True:
                await _handle(runtime.hass, connection, dict(msg, limit=1, cursor=cursor))
                page = connection.send_result.call_args.args[1]
                collected.extend(page["items"])
                cursor = page["next_cursor"]
                if not cursor:
                    break
                # A second administrator cannot consume this cursor.
                other = Mock()
                await _handle(runtime.hass, other, dict(msg, limit=1, cursor=cursor))
                self.assertEqual(other.send_error.call_args.args[1], "stale_cursor")
            self.assertEqual(collected, reply["items"])
            self.assertFalse(runtime.overview_pages)
            read.assert_called_once()
            # A fresh first page always takes another snapshot.
            await _handle(runtime.hass, connection, dict(msg, limit=1))
            cursor = connection.send_result.call_args.args[1]["next_cursor"]
            self.assertTrue(cursor)
            runtime.update_revision += 1
            await _handle(runtime.hass, connection, dict(msg, limit=1, cursor=cursor))
            self.assertEqual(connection.send_error.call_args.args[1], "stale_cursor")

    async def test_catalog_switch_during_comparison_refreshes_unchanged_badges(self):
        """Report a different revision even when both sources have no updates."""
        folder = Path(self.enterContext(TemporaryDirectory()))
        runtime = Runtime(HomeAssistant(str(folder)), "0.3.2")
        connection = Mock()
        old = runtime.update_revision
        # Hold the source lock while another administrator's comparison finishes.
        with patch.object(runtime, "async_refresh_extension_updates", AsyncMock()) as compare, \
                patch.object(runtime.discovery, "async_catalog_changed", AsyncMock()), \
                patch("custom_components.sonoff_device_hub.panel.websocket.active_runtime", return_value=runtime):
            async with runtime.registry.mutation_lock:
                pending = asyncio.create_task(_handle(runtime.hass, connection, {
                    "id": 1, "type": "sonoff_device_hub/compare_extension_updates",
                }))
                await asyncio.sleep(0)
                compare.assert_awaited_once()
                connection.send_result.assert_not_called()
                runtime.registry.source_generation += 1
                await runtime.async_catalog_changed()
            await asyncio.wait_for(pending, 1)
        self.assertGreater(connection.send_result.call_args.args[1]["update_revision"], old)

    async def test_overview_cursor_lifetime_and_invalidation(self):
        """Expire idle snapshots and reject pages after a rename or source change."""
        folder = Path(self.enterContext(TemporaryDirectory()))
        runtime = Runtime(HomeAssistant(str(folder)), "0.3.2")
        runtime.registry.catalog = SimpleNamespace(data=self.data, digest="a" * 64, checked=datetime.now(UTC))
        connection = Mock()
        msg = {"id": 1, "type": "sonoff_device_hub/get_overview", "limit": 1}
        with patch("custom_components.sonoff_device_hub.panel.websocket.active_runtime", return_value=runtime), \
                patch("custom_components.sonoff_device_hub.runtime.runtime.read_inventory", return_value=([], 0)), \
                patch("custom_components.sonoff_device_hub.panel.websocket.MAX_OVERVIEW_SNAPSHOTS", 2):
            # Independent tabs do not overwrite each other even with identical inventory.
            cursors = []
            for _ in range(3):
                await _handle(runtime.hass, connection, msg)
                cursors.append(connection.send_result.call_args.args[1]["next_cursor"])
            self.assertEqual(len(set(cursors)), 3)
            self.assertEqual(len(runtime.overview_pages), 2)
            await _handle(runtime.hass, connection, dict(msg, cursor=cursors[0]))
            runtime.notifications.started = True
            runtime.notifications._device_changed(SimpleNamespace(data={"action": "update", "changes": {"name": "old"}}))
            await _handle(runtime.hass, connection, dict(msg, cursor=cursors[1]))
            await _handle(runtime.hass, connection, msg)
            cursor = connection.send_result.call_args.args[1]["next_cursor"]
            runtime.registry.source_generation += 1
            await _handle(runtime.hass, connection, dict(msg, cursor=cursor))
            self.assertEqual(connection.send_error.call_count, 3)
            # Let the loop retire abandoned snapshots without waiting for the normal TTL.
            with patch("custom_components.sonoff_device_hub.panel.websocket.OVERVIEW_IDLE_SECONDS", 0):
                await _handle(runtime.hass, connection, msg)
                expired = connection.send_result.call_args.args[1]["next_cursor"]
                await _handle(runtime.hass, connection, msg)
                await asyncio.sleep(0.01)
            self.assertFalse(runtime.overview_pages)
            await _handle(runtime.hass, connection, dict(msg, cursor=expired))
            self.assertEqual(connection.send_error.call_args.args[1], "stale_cursor")

    async def test_device_lists_aggregate_local_extension_updates(self):
        """Mark compatible models using installed versions and one published snapshot."""
        inventory = ([
            LocalDevice("sensor", "Sensor", "SONOFF", "TEST-SENSOR", None, "zha"),
            LocalDevice("contact-zha", "Contact", "SONOFF", "TEST-PANEL", None, "zha"),
            LocalDevice("contact-mqtt", "Contact", "SONOFF", "Contact", "TEST-PANEL", "mqtt"),
            LocalDevice("valve", "Valve", "SONOFF", "Valve", "TEST-VALVE", "mqtt"),
        ], 0)
        folder = Path(self.enterContext(TemporaryDirectory()))
        runtime = Runtime(HomeAssistant(str(folder)), "0.3.2")
        runtime.registry.package = object()
        runtime.registry.catalog = SimpleNamespace(data=bind_local_blueprints(self.data), digest="0" * 64)
        # Read a Settings-imported Blueprint without a Hub installation record.
        blueprint = folder / "blueprints" / "automation" / HOST / "test_source_link.yaml"
        blueprint.parent.mkdir(parents=True)
        blueprint.write_text(
            "blueprint:\n  name: Sensor\n  description: |\n    version: 0.9.0\n",
            encoding="utf-8",
        )
        quirks = folder / "zha_quirks"
        quirks.mkdir()
        older = b"installed-quirk\n"
        (quirks / "sonoff_hub_test_panel_quirk_0_9_0.py").write_bytes(older)
        older_digest = sha256(older).hexdigest()
        runtime.quirks = SimpleNamespace(installed_record=Mock(side_effect=lambda extension_id: (
            {"version": "1.2.3", "directory": str(quirks), "digest": older_digest}
            if extension_id == "test-panel-quirk" else None
        )))
        runtime.cards.async_list = AsyncMock(return_value=[
            {"id": "test-panel-schedule-card", "state": "installed", "update_available": True},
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
            (quirks / "sonoff_hub_test_panel_quirk_0_9_0.py").unlink()
            (quirks / "sonoff_hub_test_panel_quirk_1_0_0.py").write_bytes(current)
            runtime.quirks.installed_record.side_effect = None
            runtime.quirks.installed_record.return_value = {
                "version": "0.9.0", "directory": str(quirks), "digest": sha256(current).hexdigest(),
            }
            opened = await runtime.async_supported_devices()
            self.assertTrue(next(row for row in opened if row["id"] == "test-panel")["update_available"])
            await runtime.async_refresh_extension_updates()
            supported_from_cards = await runtime.async_supported_devices()
            runtime.cards.async_list.return_value = [
                {"id": "test-valve-card", "state": "installed", "update_available": True},
            ]
            before_refresh, _ = await runtime.async_view(include_updates=True)
            self.assertFalse(next(row for row in before_refresh.devices if row["id"] == "valve")["update_available"])
            await runtime.async_refresh_extension_updates()
            upstream, _ = await runtime.async_view(include_updates=True)
            self.assertTrue(next(row for row in upstream.devices if row["id"] == "valve")["update_available"])

        self.assertEqual({row["id"] for row in view.devices if row["update_available"]}, {"sensor", "contact-zha"})
        self.assertEqual({row["id"] for row in supported if row["update_available"]}, {"test-sensor", "test-panel"})
        self.assertTrue(next(row for row in supported_from_cards if row["id"] == "test-panel")["update_available"])
        for call in runtime.cards.async_list.await_args_list:
            self.assertCountEqual([card["id"] for card in call.args[0]], ["test-panel-schedule-card", "test-valve-card"])
