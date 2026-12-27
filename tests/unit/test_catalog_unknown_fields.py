"""Hub catalog reads ignore unknown fields that generation still rejects."""

import json
import unittest

from jsonschema import ValidationError

from custom_components.sonoff_device_hub.catalog.catalog_contract import validate_package_catalog
from custom_components.sonoff_device_hub.catalog.registry_schema import CatalogError, validate_catalog_bundle
from support.catalog_sample import sample_catalog


class CatalogUnknownFieldTests(unittest.TestCase):
    """Keep additive catalog keys from breaking Hub readers."""

    def test_hub_ignores_unknown_fields(self):
        """A later optional field must not make the current Hub reject the catalog."""
        document = sample_catalog()
        document["future_root"] = True
        document["dashboard"]["test-valve-card"]["license"] = "MIT"
        document["devices"][0]["note"] = "ignored"
        document["devices"][0]["match_rules"][0]["predicates"]["firmware"] = "1.0.0"
        document["blueprints"]["test_source_link"]["channel"] = "stable"
        data = validate_catalog_bundle(json.dumps(document).encode())
        self.assertNotIn("future_root", data)
        card = next(item for item in data["dashboard"] if item["id"] == "test-valve-card")
        self.assertNotIn("license", card)
        self.assertEqual(card["title"], "Valve Schedule")
        self.assertNotIn("note", data["devices"][0])
        self.assertNotIn("firmware", data["devices"][0]["match_rules"][0]["predicates"])
        self.assertNotIn("channel", data["blueprints"]["test_source_link"])

    def test_hub_still_rejects_invalid_known_fields(self):
        """Unknown keys do not hide a missing or illegal declared field."""
        document = sample_catalog()
        document["dashboard"]["test-valve-card"]["license"] = "MIT"
        del document["dashboard"]["test-valve-card"]["title"]
        with self.assertRaisesRegex(CatalogError, "invalid_schema"):
            validate_catalog_bundle(json.dumps(document).encode())

    def test_generation_still_rejects_unknown_fields(self):
        """Catalog generation keeps the strict published field list."""
        document = sample_catalog()
        document["future_root"] = True
        with self.assertRaises(ValidationError):
            validate_package_catalog(document)
