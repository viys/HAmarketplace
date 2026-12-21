"""Exercise both entry points with the same working-tree device rules."""

from pathlib import Path
import sys
import json
from tempfile import TemporaryDirectory
from unittest.mock import patch
from unittest import TestCase

from jsonschema import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from generate_catalog import build_from_sources, main
from catalog_contract import validate_catalog, validate_package_catalog


class PackageContractTest(TestCase):
    """Keep ZIP-only paths out of all untrusted URL inputs."""

    def setUp(self):
        """Build the same wire catalog that the paste dialog accepts."""
        # Local generation does not need GitHub credentials.
        self.doc, _ = build_from_sources({}, repository="owner/repo", ref="master")

    def test_device_bindings(self):
        """Reject ambiguous or invalid bindings in the shared contract."""
        device = self.doc["devices"][0]
        key = next(iter(device["blueprints"]))
        # A custom match rule may expose fewer integrations than the model.
        device["match_rules"] = [device["match_rules"][0]]
        for bad in ([key], {"missing": ["zha"]}, {key: []}, {key: ["zha", "zha"]},
                    {key: ["z2m"]}, {key: ["mqtt"]}):
            device["blueprints"] = bad
            with self.subTest(bad=bad), self.assertRaises((ValueError, ValidationError)):
                validate_catalog(self.doc)
        from catalog_sources import unique_json_object
        with self.assertRaises(ValueError):
            json.loads('{"link":["zha"],"link":["mqtt"]}', object_pairs_hook=unique_json_object)

    def test_paths(self):
        """Accept exact member names and reject URLs and traversal."""
        # Resolve the optional upstream releases for this fixture.
        validate_catalog(self.doc)
        with self.assertRaises((ValueError, ValidationError)):
            validate_package_catalog(self.doc)
        for key, entry in self.doc["blueprints"].items():
            entry["import_url"] = f"blueprints/automation/sonoff/{key}.yaml"
        for key, entry in self.doc["quirks"].items():
            entry["download_url"] = f"quirks/{key}/quirk.py"
        for key, entry in self.doc["dashboard"].items():
            entry.update(version="1.0.0", download_url=f"dashboard/upstream/{key}.js")
        for device in self.doc["devices"]:
            if "image" in device:
                device["image"] = device["image"].split("/extensions/")[1]
        validate_package_catalog(self.doc)
        for bad in ("../devices/images/a.png", "devices/images/x.svg", "https://example.org/device.png"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_package_catalog({**self.doc, "devices": [dict(self.doc["devices"][0], image=bad),
                                                                   *self.doc["devices"][1:]]})
        with self.assertRaises(ValidationError):
            validate_catalog(self.doc)
        entry["download_url"] = "../other.js"
        with self.assertRaises(ValueError):
            validate_package_catalog(self.doc)

    def test_timestamp(self):
        """Require a real UTC second, while keeping existing snapshots readable."""
        # Validate both the legacy and the timestamped document.
        validate_catalog(self.doc)
        self.doc["built_at"] = "2026-12-18T07:30:42Z"
        validate_catalog(self.doc)
        for bad in (None, "2026-02-29T00:00:00Z", "2026-01-01T00:00:00+00:00",
                    "2026-01-01T00:00:00.000Z", "2026-01-01T00:00:00"):
            with self.subTest(bad=bad), self.assertRaises((ValueError, ValidationError)):
                validate_catalog({**self.doc, "built_at": bad})
        with self.assertRaises(ValidationError):
            validate_catalog({**self.doc, "unknown": 1})

    def test_publication_clock(self):
        """Exercise the actual changed flag and backup path with a controlled clock."""
        # Use separate runs so old files cannot mask a backup rotation.
        for previous, repair, expected in (({}, False, True), (self.doc, False, False),
                                           ({**self.doc, "built_at": "2026-01-01T00:00:00Z"}, False, False),
                                           (self.doc, True, True)):
            with TemporaryDirectory() as folder:
                path = Path(folder) / "catalog.json"
                args = ["generate", "--repository", "owner/repo", "--output", str(path),
                        "--published-url", "https://example.org/preview/catalog.json", "--acceptance"]
                with patch.object(sys, "argv", args), patch("generate_catalog.read_baseline", return_value=(previous, False)), patch(
                    "generate_catalog.build_from_sources", return_value=(dict(self.doc), {})
                ), patch(
                    "generate_catalog.published_files_missing", return_value=repair
                ), patch("generate_catalog.utc_second", return_value="2026-12-31T23:59:59Z"):
                    self.assertEqual(main(), 0)
                result = json.loads(path.read_bytes())
                self.assertEqual(result.get("built_at"), previous.get("built_at") if previous else "2026-12-31T23:59:59Z")
                self.assertEqual(path.with_name("changed.txt").read_text().strip(), str(expected).lower())
                self.assertEqual(path.with_name("catalog.previous.json").exists(), repair)

    def test_local_midnight_and_rollback(self):
        """Local generation always samples UTC and a clock-only rollback fails."""
        # Drive two consecutive UTC dates through the command.
        with TemporaryDirectory() as folder:
            path = Path(folder) / "catalog.json"
            args = ["generate", "--repository", "owner/repo", "--output", str(path)]
            for instant in ("2026-12-31T23:59:59Z", "2027-01-01T00:00:00Z"):
                with patch.object(sys, "argv", args), patch("generate_catalog.utc_second", return_value=instant):
                    self.assertEqual(main(), 0)
                    self.assertEqual(json.loads(path.read_bytes())["built_at"], instant)
            args.extend(["--rollback", "--published-url", "https://example.org/catalog.json"])
            with patch.object(sys, "argv", args), patch("generate_catalog.read_baseline", side_effect=[
                (self.doc, False), ({**self.doc, "built_at": instant}, False)
            ]):
                self.assertEqual(main(), 1)
