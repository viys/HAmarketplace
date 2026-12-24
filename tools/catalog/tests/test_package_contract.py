"""Exercise both entry points with the same working-tree device rules."""

from copy import deepcopy
from pathlib import Path
import sys
import json
from tempfile import TemporaryDirectory
from unittest.mock import patch

from jsonschema import ValidationError

from tools.catalog.tests.diagnostics import FIXTURE_ROOT, CatalogTestCase

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from generate_catalog import build_from_sources, main
from catalog_contract import validate_catalog, validate_package_catalog


class PackageContractTest(CatalogTestCase):
    """Keep ZIP-only paths out of all untrusted URL inputs."""

    def setUp(self):
        """Build the same wire catalog that the paste dialog accepts."""
        super().setUp()
        # Local builds must not query upstream releases.
        self.enterContext(patch("catalog_sources.github_api", side_effect=AssertionError("unexpected GitHub request")))
        with patch("generate_catalog.REPO_ROOT", FIXTURE_ROOT), patch(
            "generate_catalog.BLUEPRINTS_ROOT", FIXTURE_ROOT / "blueprints",
        ):
            self.doc, _ = build_from_sources({}, repository="owner/repo", ref="master")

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
        validate_catalog(doc)
        for bad in ("DEMO", [], [""], ["DEMO", "DEMO"]):
            with self.subTest(model=bad), self.assertRaises(ValidationError):
                validate_catalog(dict(doc, devices=[dict(device, model=bad)]))
        with self.assertRaisesRegex(ValueError, "incomplete zha"):
            validate_catalog(dict(doc, devices=[dict(device, model=["DEMO", "OTHER"])]))
        with self.assertRaisesRegex(ValueError, "duplicate device match"):
            validate_catalog(dict(doc, devices=[device, dict(device, id="other")]))
        for bad in ([key], {key: []}, {key: ["zha", "zha"]}, {key: ["z2m"]}):
            device["blueprints"] = bad
            with self.subTest(bad=bad):
                with self.assertRaises(ValidationError) as error:
                    validate_catalog(doc)
                self.assertEqual(list(error.exception.path)[:3], ["devices", 0, "blueprints"])
        for bad, reason in (({"missing": ["zha"]}, "unmatched blueprints references"),
                            ({key: ["mqtt"]}, "unsupported blueprint integration")):
            device["blueprints"] = bad
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, reason):
                validate_catalog(doc)
        from catalog_sources import unique_json_object
        with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
            json.loads('{"link":["zha"],"link":["mqtt"]}', object_pairs_hook=unique_json_object)

    def test_fixture_paths(self):
        """Keep traversal checks active even without real cards or Quirks."""
        # Use the same URL and path checks as the workspace catalog.
        self.check_paths(self.doc)

    def test_paths(self):
        """Check all declared package paths in the working tree."""
        # Real manifests may contain multiple resources of each type or none.
        doc, _ = build_from_sources({}, repository="owner/repo", ref="master")
        self.check_paths(doc)

    def check_paths(self, remote):
        """Accept exact member names and reject URLs and traversal."""
        # Validate both controls before swapping a single URL or archive path.
        package = deepcopy(remote)
        for key, entry in package["blueprints"].items():
            entry["import_url"] = f"blueprints/automation/sonoff/{key}.yaml"
        for key, entry in package["quirks"].items():
            entry["download_url"] = f"quirks/{key}/quirk.py"
        for key, entry in package["dashboard"].items():
            entry.update(version="1.0.0", download_url=f"dashboard/upstream/{key}.js")
        for device in package["devices"]:
            if "image" in device:
                device["image"] = device["image"].split("/extensions/")[1]
        validate_catalog(remote)
        validate_package_catalog(package)
        for kind, field in (("blueprints", "import_url"), ("quirks", "download_url"), ("dashboard", "download_url")):
            for key, entry in package[kind].items():
                url = remote[kind][key][field] or f"https://example.org/{key}.js"
                with self.subTest(kind=kind, key=key, source="package"), patch.dict(entry, {field: url}):
                    with self.assertRaisesRegex(ValueError, f"invalid package resource: {key}"):
                        validate_package_catalog(package)
                with self.subTest(kind=kind, key=key, source="remote"), patch.dict(remote[kind][key], entry):
                    with self.assertRaises(ValidationError) as error:
                        validate_catalog(remote)
                    self.assertEqual(list(error.exception.path), [kind, key, field])
        for device in package["devices"]:
            for bad in ("../devices/images/a.png", "devices/images/x.svg", "https://example.org/device.png"):
                with self.subTest(device=device["id"], bad=bad), patch.dict(device, image=bad):
                    with self.assertRaisesRegex(ValueError, "invalid package image"):
                        validate_package_catalog(package)
        for key, card in package["dashboard"].items():
            with self.subTest(card=key), patch.dict(card, download_url="../other.js"):
                with self.assertRaisesRegex(ValueError, f"invalid package resource: {key}"):
                    validate_package_catalog(package)

    def test_timestamp(self):
        """Require a real UTC second, while keeping existing snapshots readable."""
        # Validate both the legacy and the timestamped document.
        validate_catalog(self.doc)
        self.doc["built_at"] = "2026-12-18T07:30:42Z"
        validate_catalog(self.doc)
        # Compare leap and non-leap years without depending on Python's error wording.
        validate_catalog({**self.doc, "built_at": "2024-02-29T00:00:00Z"})
        with self.assertRaises(ValueError):
            validate_catalog({**self.doc, "built_at": "2026-02-29T00:00:00Z"})
        for bad in (None, "2026-01-01T00:00:00+00:00",
                    "2026-01-01T00:00:00.000Z", "2026-01-01T00:00:00"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValidationError) as error:
                    validate_catalog({**self.doc, "built_at": bad})
                self.assertEqual(list(error.exception.path), ["built_at"])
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
                self.assert_cli_error("rollback snapshot must differ from the current snapshot", main)
