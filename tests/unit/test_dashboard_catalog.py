"""Validate curated card identity records and their device references."""

import json
import unittest

from jsonschema import ValidationError

from custom_components.sonoff_device_hub.runtime.discovery import LocalDevice, build_view
from custom_components.sonoff_device_hub.catalog.catalog_contract import validate_package_catalog
from custom_components.sonoff_device_hub.catalog.registry_schema import CatalogError, validate_catalog_bundle
from support.catalog_sample import sample_catalog, sample_catalog_bytes


class DashboardCatalogTests(unittest.TestCase):
    """Exercise the published card bindings consumed by Hub."""

    def _resolve(self) -> dict:
        """Validate the in-code schema 1 sample."""
        return validate_catalog_bundle(sample_catalog_bytes())

    def test_extensions_catalog_resolves(self):
        """Load the published snapshot with the shared Hub schema."""
        self.data = self._resolve()
        self.assertNotIn("revision", self.data)
        valve = next(card for card in self.data["dashboard"] if card["id"] == "test-valve-card")
        self.assertNotIn("description", valve)
        panel = next(card for card in self.data["dashboard"] if card["id"] == "test-panel-schedule-card")
        self.assertEqual(panel["description"], "View and edit a weekly schedule for TEST-PANEL.")

    def test_github_release_card_is_rejected(self):
        """Hub accepts official Dashboard modules and rejects GitHub Release cards."""
        document = sample_catalog()
        document["dashboard"]["test-valve-card"]["download_url"] = (
            "https://github.com/example/test-valve-card/releases/download/v1.0.0/test-valve-card.js"
        )
        with self.assertRaises(ValidationError):
            validate_package_catalog(document)
        with self.assertRaisesRegex(CatalogError, "invalid_schema"):
            validate_catalog_bundle(json.dumps(document).encode())

    def test_mqtt_and_zha_cards_match_integrations(self):
        """MQTT and ZHA official cards bind to the right integrations."""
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
