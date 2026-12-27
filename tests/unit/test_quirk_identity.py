"""Verify published Quirk identities align with their device references."""

import unittest

from custom_components.sonoff_device_hub.quirks.quirk_source import QuirkSourceError, quirk_extension_id
from custom_components.sonoff_device_hub.catalog.registry_schema import validate_catalog_bundle
from support.catalog_sample import sample_catalog_bytes


class QuirkIdentityTests(unittest.TestCase):
    """Cover the quirk ids used for install and update."""

    def test_catalog_id_is_used_unchanged(self):
        """A published quirk id is already the install id."""
        self.assertEqual(quirk_extension_id("test-panel-quirk"), "test-panel-quirk")

    def test_published_manifest_pins_all_device_quirks(self):
        """Each device reference maps to one published version and download URL."""
        data = validate_catalog_bundle(sample_catalog_bytes())
        refs = {ref for device in data["devices"] for ref in device.get("quirks", [])}
        self.assertEqual(refs, set(data["quirks"]))
        for key, entry in data["quirks"].items():
            self.assertRegex(entry["version"], r"^[0-9]+\.[0-9]+\.[0-9]+$")
            self.assertEqual(entry["download_url"], f"quirks/{key}/quirk.py")

    def test_path_is_not_an_id(self):
        """Directory paths are not catalog quirk ids."""
        for value in ("sonoff/test_panel", "sonoff.test-panel"):
            with self.assertRaisesRegex(QuirkSourceError, "invalid_source_path"):
                quirk_extension_id(value)
