"""Validate curated card identity records and their device references."""

import unittest

from custom_components.sonoff_device_hub.runtime.discovery import LocalDevice, build_view
from custom_components.sonoff_device_hub.catalog.registry_schema import validate_catalog_bundle
from support.catalog_sample import sample_catalog_bytes


class DashboardCatalogTests(unittest.TestCase):
    """Exercise the published card bindings consumed by Hub."""

    def _resolve(self) -> dict:
        """Validate the in-code schema 1 sample."""
        return validate_catalog_bundle(sample_catalog_bytes())

    def test_extensions_catalog_resolves(self):
        """Load the published snapshot with the shared Hub schema."""
        self.data = self._resolve()
        self.assertNotIn("revision", self.data)
        self.assertTrue(any(card["id"] == "test-valve-card" for card in self.data["dashboard"]))

    def test_mqtt_and_zha_cards_match_integrations(self):
        """Upstream MQTT card and local ZHA card bind to the right integrations."""
        data = self._resolve()
        inventory = [
            LocalDevice("mqtt", "Valve", "SONOFF", "Valve", "TEST-VALVE", "mqtt"),
            LocalDevice("zha-valve", "Valve ZHA", "SONOFF", "TEST-VALVE", None, "zha"),
            LocalDevice("zha-panel", "Panel", "SONOFF", "TEST-PANEL", None, "zha"),
        ]
        view = build_view((inventory, 0), data, "0.1.2")
        rows = {device["id"]: device for device in view.devices}
        self.assertTrue(any(
            item["type"] == "dashboard_card" and item["id"] == "test-valve-card"
            for item in rows["mqtt"]["applicable_extensions"]
        ))
        self.assertFalse(any(
            item["type"] == "dashboard_card" and item["id"] == "test-valve-card"
            for item in rows["zha-valve"]["applicable_extensions"]
        ))
        self.assertTrue(any(
            item["type"] == "dashboard_card" and item["id"] == "test-panel-schedule-card"
            for item in rows["zha-panel"]["applicable_extensions"]
        ))
