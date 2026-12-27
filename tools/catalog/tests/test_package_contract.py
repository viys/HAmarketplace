"""Keep the packaged catalog contract aligned with the working-tree device rules."""

from pathlib import Path
import sys
import json
from unittest.mock import patch

from jsonschema import ValidationError

from tools.catalog.tests.diagnostics import FIXTURE_ROOT, CatalogTestCase

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from generate_catalog import SCHEMA_VERSION, build_catalog, load_sources
from catalog_contract import validate_package_catalog


def package_catalog(root: Path) -> dict:
    """Assemble one archive catalog with relative member paths."""
    devices, pins, cards = load_sources(root)
    base = build_catalog(pins, cards, devices)
    dashboard = {}
    for key, card in cards.items():
        entry = {
            "title": card["title"],
            "integrations": card["integrations"],
            "version": card["version"],
            "download_url": f"dashboard/sonoff/{card['asset']}",
        }
        if card.get("description"):
            entry["description"] = card["description"]
        dashboard[key] = entry
    return {
        "schema_version": SCHEMA_VERSION,
        "devices": devices,
        "blueprints": {
            key: {"version": entry["version"], "import_url": f"blueprints/{entry['path']}"}
            for key, entry in base["blueprints"].items()
        },
        "quirks": {
            key: {"version": pin["version"], "download_url": f"quirks/{key}/quirk.py"}
            for key, pin in pins.items()
        },
        "dashboard": dashboard,
    }


class PackageContractTest(CatalogTestCase):
    """Keep ZIP-only paths as the only accepted catalog resource addresses."""

    def setUp(self):
        """Build the same wire catalog that Hub reads from an extensions ZIP."""
        super().setUp()
        with patch("generate_catalog.REPO_ROOT", FIXTURE_ROOT), patch(
            "generate_catalog.BLUEPRINTS_ROOT", FIXTURE_ROOT / "blueprints",
        ):
            self.doc = package_catalog(FIXTURE_ROOT)

    def test_device_bindings(self):
        """Reject ambiguous or invalid bindings in the shared contract."""
        # Start from a valid single-platform binding, independent of device ordering.
        key = "fixture_link"
        device = {"id": "demo", "model": ["DEMO"], "manufacturer": "SONOFF",
                  "match_rules": [{"id": "demo-zha", "integration": "zha",
                                   "predicates": {"manufacturer": "SONOFF", "model": "DEMO"}}],
                  "blueprints": {key: ["zha"]}}
        doc = {**self.doc, "devices": [device], "blueprints": {key: self.doc["blueprints"][key]},
               "quirks": {}, "dashboard": {}}
        validate_package_catalog(doc)
        for bad in ("DEMO", [], [""], ["DEMO", "DEMO"]):
            with self.subTest(model=bad), self.assertRaises(ValidationError):
                validate_package_catalog(dict(doc, devices=[dict(device, model=bad)]))
        with self.assertRaisesRegex(ValueError, "incomplete zha"):
            validate_package_catalog(dict(doc, devices=[dict(device, model=["DEMO", "OTHER"])]))
        with self.assertRaisesRegex(ValueError, "duplicate device match"):
            validate_package_catalog(dict(doc, devices=[device, dict(device, id="other")]))
        for bad in ([key], {key: []}, {key: ["zha", "zha"]}, {key: ["z2m"]}):
            device["blueprints"] = bad
            with self.subTest(bad=bad):
                with self.assertRaises(ValidationError) as error:
                    validate_package_catalog(doc)
                self.assertEqual(list(error.exception.path)[:3], ["devices", 0, "blueprints"])
        for bad, reason in (({"missing": ["zha"]}, "unmatched blueprints references"),
                            ({key: ["mqtt"]}, "unsupported blueprint integration")):
            device["blueprints"] = bad
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, reason):
                validate_package_catalog(doc)
        from catalog_contract import unique_json_object
        with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
            json.loads('{"link":["zha"],"link":["mqtt"]}', object_pairs_hook=unique_json_object)

    def test_fixture_paths(self):
        """Keep traversal checks active even without real cards or Quirks."""
        self.check_paths(self.doc)

    def test_paths(self):
        """Check all declared package paths in the working tree."""
        self.check_paths(package_catalog(Path(__file__).resolve().parents[3] / "extensions"))

    def check_paths(self, package):
        """Accept exact member names and reject URLs and traversal."""
        validate_package_catalog(package)
        for kind, field in (("blueprints", "import_url"), ("quirks", "download_url"), ("dashboard", "download_url")):
            for key, entry in package[kind].items():
                url = f"https://example.org/{key}.js"
                with self.subTest(kind=kind, key=key), patch.dict(entry, {field: url}):
                    with self.assertRaises(ValidationError):
                        validate_package_catalog(package)
        for device in package["devices"]:
            for bad in ("../devices/images/a.png", "devices/images/x.svg", "https://example.org/device.png"):
                with self.subTest(device=device["id"], bad=bad), patch.dict(device, image=bad):
                    with self.assertRaises(ValidationError):
                        validate_package_catalog(package)
        for key, card in package["dashboard"].items():
            with self.subTest(card=key), patch.dict(card, download_url="../other.js"):
                with self.assertRaises(ValidationError):
                    validate_package_catalog(package)

    def test_timestamp(self):
        """Require a real UTC second, while keeping existing snapshots readable."""
        validate_package_catalog(self.doc)
        self.doc["built_at"] = "2026-12-18T07:30:42Z"
        validate_package_catalog(self.doc)
        validate_package_catalog({**self.doc, "built_at": "2024-02-29T00:00:00Z"})
        with self.assertRaises(ValueError):
            validate_package_catalog({**self.doc, "built_at": "2026-02-29T00:00:00Z"})
        for bad in (None, "2026-01-01T00:00:00+00:00",
                    "2026-01-01T00:00:00.000Z", "2026-01-01T00:00:00"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValidationError) as error:
                    validate_package_catalog({**self.doc, "built_at": bad})
                self.assertEqual(list(error.exception.path), ["built_at"])
        with self.assertRaises(ValidationError):
            validate_package_catalog({**self.doc, "unknown": 1})
