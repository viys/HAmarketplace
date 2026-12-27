"""Verify pinned Quirk and Release resolution without public network access."""

from io import StringIO
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

import yaml

from tools.catalog.tests.diagnostics import CatalogTestCase

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from catalog_sources import download, resolve_card, resolve_quirk
from generate_catalog import (
    REPO_ROOT, check_blueprint_inputs, load_devices, load_sources, build_catalog, load_yaml,
)
from catalog_sources import parse_card_header


def write_device_tree(root: Path, devices: dict) -> Path:
    """Write one YAML file per fictional device under a temporary source tree."""
    folder = root / "devices"
    folder.mkdir(parents=True, exist_ok=True)
    for device_id, entry in devices.items():
        (folder / f"{device_id}.yaml").write_text(yaml.safe_dump(entry, sort_keys=False), encoding="utf-8")
    return root


class PartialResponse:
    """Return short reads so download() must keep reading until the body ends."""

    def __init__(self, data, *, chunk=7, content_length=None, status=200, stop_at=None):
        """Serve one in-memory body with an optional declared length."""
        self._data = data
        self._offset = 0
        self._chunk = chunk
        self._stop = stop_at
        self.status = status
        self.headers = {}
        if content_length is not None:
            self.headers["Content-Length"] = str(content_length)

    def read(self, amt=None):
        """Give back at most one short chunk, even when more bytes remain."""
        if self._stop is not None and self._offset >= self._stop:
            return b""
        remaining = self._data[self._offset:]
        if amt is None:
            piece = remaining
        else:
            piece = remaining[: min(amt, self._chunk)]
        if self._stop is not None:
            piece = piece[: self._stop - self._offset]
        self._offset += len(piece)
        return piece

    def __enter__(self):
        """Use the same response object as the download context manager."""
        return self

    def __exit__(self, *_args):
        """Leave the in-memory body available for assertions after download."""
        return False


class TestCatalogSources(CatalogTestCase):
    """Check source verification and reuse of published assets."""

    pin = "1" * 40
    tip = "2" * 40
    quirk = {
        "repository": "owner/upstream", "version": "1.0.0",
        "commit": pin, "file": "zhaquirks/sonoff/test.py",
    }
    script = b'QuirkBuilder("SONOFF", "Test model")\n'
    models = {("SONOFF", "Test model")}

    def test_download_keeps_reading_short_chunks(self):
        """A single short HTTP read must not be treated as the complete body."""
        body = self.script * 40
        response = PartialResponse(body, chunk=11, content_length=len(body))
        with patch("catalog_sources.urlopen", return_value=response):
            self.assertEqual(download("https://example.com/quirk.py"), body)

    def test_download_resumes_a_truncated_body(self):
        """Continue with Range when the first response ends before Content-Length."""
        body = b"complete-body-with-more-bytes"

        def open_response(request, timeout=25):
            """Serve the first bytes, then the remainder as a partial response."""
            del timeout
            if (header := request.get_header("Range")):
                start = int(header.removeprefix("bytes=").split("-", 1)[0])
                piece = body[start:]
                response = PartialResponse(piece, chunk=4, content_length=len(piece), status=206)
                response.headers["Content-Range"] = f"bytes {start}-{len(body) - 1}/{len(body)}"
                return response
            return PartialResponse(body, chunk=4, content_length=len(body), stop_at=10)

        with patch("catalog_sources.urlopen", side_effect=open_response):
            self.assertEqual(download("https://example.com/quirk.py"), body)

    def test_download_rejects_truncated_declared_length(self):
        """Fail after repeated transfers that never match Content-Length."""
        body = b"complete-body"
        with patch(
            "catalog_sources.urlopen",
            side_effect=lambda *_args, **_kwargs: PartialResponse(body[:5], chunk=5, content_length=len(body)),
        ), self.assertRaisesRegex(ValueError, "incomplete response"):
            download("https://example.com/quirk.py")

    def test_download_rejects_empty_and_oversized_bodies(self):
        """Keep the existing empty and upper size limits after a complete read."""
        with patch("catalog_sources.urlopen", return_value=PartialResponse(b"", content_length=0)), self.assertRaisesRegex(
            ValueError, "invalid response size",
        ):
            download("https://example.com/empty")
        oversized = PartialResponse(b"x" * 20, chunk=8, content_length=20)
        with patch("catalog_sources.MAX_DOWNLOAD", 16), patch(
            "catalog_sources.urlopen", return_value=oversized,
        ), self.assertRaisesRegex(ValueError, "invalid response size"):
            download("https://example.com/large")

    def selector_devices(self):
        """Provide fresh devices with different bindings for the same Blueprint."""
        # Keep selector behavior independent of the products currently in the catalog.
        manifest = {
            "panel": {"model": "PANEL", "integrations": ["zha", "mqtt"], "blueprints": {"demo": ["zha", "mqtt"]}},
            "valve": {"model": "VALVE", "integrations": ["zha", "mqtt"], "blueprints": {"demo": ["zha"]}},
        }
        with TemporaryDirectory() as directory:
            devices = {d["id"]: d for d in load_devices(write_device_tree(Path(directory), manifest))}
            return devices["panel"], devices["valve"]

    def test_model_groups(self):
        """Expand all variants into precise rules with unique IDs and reject bad source lists."""
        manifest = {"fixture": {"model": ["A", "B"], "integrations": ["zha", "mqtt"]}}
        with TemporaryDirectory() as directory:
            root = write_device_tree(Path(directory), manifest)
            # Only the catalog device holds an array. Each predicate is a scalar.
            device, = load_devices(root)
            rules = device["match_rules"]
            self.assertEqual(device["model"], ["A", "B"])
            self.assertEqual(len({r["id"] for r in rules}), 4)
            for kind, field in (("zha", "model"), ("mqtt", "model_id")):
                self.assertEqual([r["predicates"][field] for r in rules if r["integration"] == kind], ["A", "B"])
            manifest["fixture"]["model"] = "A"
            write_device_tree(root, manifest)
            self.assertEqual(load_devices(root)[0]["model"], ["A"])
            for invalid in ([], ["A", "A"], [" "], ["A", 2], None):
                manifest["fixture"]["model"] = invalid
                write_device_tree(root, manifest)
                with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "model"):
                    load_devices(root)

    def test_selector_evidence(self):
        """Check grouped filters independently for each model and input."""
        key = "demo"
        panel, valve = self.selector_devices()
        # A descriptive MQTT model must not be used as a ZHA identity.
        options = [{"integration": "zha", "model": "PANEL"},
                   {"integration": "mqtt", "model_id": "PANEL", "model": "VALVE"}]
        target = {"model": "VALVE"}
        fields = {"panel": {"selector": {"device": {"filter": options}}},
                  "valve": {"selector": {"device": {"filter": target}}}}
        inputs = {"group": {"input": fields}}
        with patch("sys.stderr", new_callable=StringIO) as log:
            check_blueprint_inputs(key, inputs, [panel, valve])
            self.assertIn("valve blueprint.input.group.valve uncertain", log.getvalue())
            self.assertNotIn("candidate", log.getvalue())
            target["integration"] = "zha"
            panel["blueprints"][key] = ["zha"]
            check_blueprint_inputs(key, inputs, [panel, valve])
            self.assertIn("panel blueprint.input.group.panel candidate mqtt", log.getvalue())
            self.assertEqual(panel["blueprints"][key], ["zha"])
            # A templated alternative cannot establish an explicit exclusion.
            panel["blueprints"][key] = ["zha", "mqtt"]
            options[1]["model_id"] = "{{ dynamic_model }}"
            check_blueprint_inputs(key, inputs, [panel])
            self.assertIn("panel blueprint.input.group.panel uncertain", log.getvalue())
            options[1]["model_id"] = "PANEL"
        valve["blueprints"][key] = ["mqtt"]
        with self.assertRaisesRegex(ValueError, f"{key}/valve.*group.valve.*mqtt"):
            check_blueprint_inputs(key, inputs, [panel, valve])
        self.assert_diagnostic("WARNING: demo/valve blueprint.input.group.valve candidate zha")

    def test_unrelated_selector_cannot_mask_conflict(self):
        """Limit incomplete evidence to the model and platform it could describe."""
        key = "demo"
        panel, _ = self.selector_devices()
        panel["blueprints"][key] = ["mqtt"]
        # Neither a different manufacturer nor a ZHA-only wildcard can admit MQTT.
        for other in ({"integration": "zha", "manufacturer": "OTHER"},
                      {"integration": "mqtt", "manufacturer": "OTHER"},
                      {"integration": "zha"}, {"integration": "mqtt", "model_id": "OTHER"},
                      {"model": "VALVE"}):
            inputs = {
                "panel": {"selector": {"device": {"filter": {"integration": "zha", "model": "PANEL"}}}},
                "other": {"selector": {"device": {"filter": other}}},
            }
            with self.subTest(other=other), self.assertRaisesRegex(ValueError, "panel.*panel.*mqtt"):
                check_blueprint_inputs(key, inputs, [panel])
        self.assert_diagnostic("WARNING: demo/panel blueprint.input.panel candidate zha")

    def test_custom_selector_predicates(self):
        """Match custom model fields, including AND predicates and alternate rules."""
        key = "demo"
        panel, _ = self.selector_devices()
        mqtt = {"integration": "mqtt", "model": "Zigbee thermostat panel", "model_id": "PANEL"}
        inputs = {"panel": {"selector": {"device": {"filter": [
            {"integration": "zha", "model": "PANEL"}, mqtt,
        ]}}}}
        # The MQTT rule may identify a panel by model alone, or require both fields.
        rule = next(r for r in panel["match_rules"] if r["integration"] == "mqtt")
        rule["predicates"] = {"manufacturer": "SONOFF", "model": mqtt["model"]}
        with patch("sys.stderr", new_callable=StringIO) as log:
            check_blueprint_inputs(key, inputs, [panel])
            self.assertEqual(log.getvalue(), "")
            rule["predicates"]["model_id"] = mqtt["model_id"]
            mqtt["model"] = "Different"
            with self.assertRaisesRegex(ValueError, "excludes.*mqtt"):
                check_blueprint_inputs(key, inputs, [panel])
            del mqtt["model"]
            check_blueprint_inputs(key, inputs, [panel])
            self.assertIn("panel uncertain", log.getvalue())
            panel["match_rules"].append(dict(rule, id="alternate", predicates={
                "manufacturer": "SONOFF", "model_id": mqtt["model_id"],
            }))
            log.truncate(0)
            log.seek(0)
            check_blueprint_inputs(key, inputs, [panel])
            self.assertEqual(log.getvalue(), "")

    def test_blueprint_matrix(self):
        """Check shared resources and per-device platforms in the source catalog."""
        doc = build_catalog({}, {})
        # Shared IDs must appear once per YAML file, regardless of the number of devices.
        authored = (REPO_ROOT / "blueprints").rglob("*.yaml")
        self.assertCountEqual(doc["blueprints"], (path.stem for path in authored))
        devices = {path.stem: load_yaml(path) for path in (REPO_ROOT / "devices").glob("*.yaml")}
        links = {d["id"]: d["blueprints"] for d in doc["devices"]}
        self.assertCountEqual((d["id"] for d in doc["devices"]), devices)
        for device_id, device in devices.items():
            # The generator normalizes platform order.
            expected = device.get("blueprints", {})
            self.assertIsInstance(links[device_id], dict, device_id)
            self.assertEqual(links[device_id].keys(), expected.keys(), device_id)
            for blueprint_id, platforms in expected.items():
                self.assertCountEqual(links[device_id][blueprint_id], platforms, f"{device_id}/{blueprint_id}")

    def test_fork_pr_uses_pin(self):
        """The fetched file is from the reviewed commit in the PR's head repo."""
        metadata = [{"head": {"sha": self.tip, "repo": {"full_name": "fork/upstream"}}}, [{"sha": self.pin}]]
        with patch("catalog_sources.github_api", side_effect=metadata), patch("catalog_sources.download", return_value=self.script) as get:
            entry, raw = resolve_quirk("sonoff.test", {**self.quirk, "pr": 17}, self.models)
        get.assert_called_once_with(f"https://raw.githubusercontent.com/fork/upstream/{self.pin}/zhaquirks/sonoff/test.py")
        self.assertNotIn("sha256", entry)
        self.assertEqual(raw, self.script)

    def test_also_applies_to_counts_as_model(self):
        """A v2 builder chain registers every also_applies_to model."""
        script = b'QuirkBuilder("SONOFF", "Primary").also_applies_to("SONOFF", "Alias")\n'
        models = {("SONOFF", "Primary"), ("SONOFF", "Alias")}
        with patch("catalog_sources.github_api", return_value={"head": {"sha": self.pin, "repo": {"full_name": "fork/upstream"}}}), patch(
            "catalog_sources.download", return_value=script,
        ):
            resolve_quirk("sonoff.test", {**self.quirk, "pr": 17}, models)

    def test_advanced_branch_uses_pin(self):
        """A newer branch tip confirms ancestry without replacing the pin."""
        with patch("catalog_sources.github_api", side_effect=[{"commit": {"sha": self.tip}}, {"status": "ahead"}]), patch("catalog_sources.download", return_value=self.script) as get:
            resolve_quirk("sonoff.test", {**self.quirk, "branch": "feature/test"}, self.models)
        self.assertIn(f"/{self.pin}/", get.call_args.args[0])

    def test_invalid_pin_path_and_model_fail(self):
        """Reject unsafe paths, unrelated commits, and mismatched model literals."""
        for source in ({"commit": "bad"}, {"file": "../quirk.py"}):
            with self.assertRaisesRegex(ValueError, "invalid Quirk source or device reference"):
                resolve_quirk("sonoff.test", {**self.quirk, "pr": 17, **source}, self.models)
        with patch("catalog_sources.github_api", side_effect=[{"commit": {"sha": self.tip}}, {"status": "diverged"}]):
            with self.assertRaisesRegex(ValueError, "does not belong"):
                resolve_quirk("sonoff.test", {**self.quirk, "branch": "feature"}, self.models)
        with patch("catalog_sources.github_api", return_value={"commit": {"sha": self.pin}}), patch("catalog_sources.download", return_value=b'QuirkBuilder("SONOFF", "Different")'):
            with self.assertRaisesRegex(ValueError, "missing target identities"):
                resolve_quirk("sonoff.test", {**self.quirk, "branch": "feature"}, self.models)

    def test_release_lookup_keeps_last_valid_asset(self):
        """Stable release advances, while transient and missing assets keep a valid baseline."""
        card = {"repository": "owner/card", "asset": "test.js"}
        url = "https://github.com/owner/card/releases/download/v1.2.0/test.js"
        latest = {"id": 42, "tag_name": "v1.2.0", "draft": False, "prerelease": False,
                  "assets": [{"name": "test.js", "browser_download_url": url, "size": 128}]}
        with patch("catalog_sources.github_api", return_value=latest):
            released = resolve_card("test", card, {}, Path())
        self.assertEqual(released["version"], "1.2.0")
        with patch("catalog_sources.github_api", return_value={**latest, "assets": []}):
            self.assertEqual(resolve_card("test", card, released, Path()), released)
        with patch("catalog_sources.github_api", side_effect=OSError("rate limited")):
            self.assertEqual(resolve_card("test", card, released, Path()), released)
            self.assertIsNone(resolve_card("test", card, {}, Path())["release"])
            self.assertIsNone(resolve_card("test", {**card, "asset": "other.js"}, released, Path())["release"])
            # A v3 baseline stores only the resolved URL, not the Release object.
            retained = resolve_card("test", card, {"download_url": url, "version": "1.2.0"}, Path())
        self.assert_diagnostic("WARNING: test: latest release not refreshed (missing or invalid asset test.js)")
        self.assert_diagnostic("WARNING: test: latest release not refreshed (rate limited)")
        self.assertEqual(retained["release"]["url"], url)
        self.assertEqual(retained["version"], "1.2.0")

    def test_local_card_version_comes_from_the_header(self):
        """A first-party card takes its SemVer from the JavaScript header."""
        _devices, _pins, cards = load_sources(REPO_ROOT)
        local = {key: source for key, source in cards.items() if "repository" not in source}
        for key, source in local.items():
            self.assertNotIn("license", source)
            self.assertRegex(source["version"], r"^[0-9]+\.[0-9]+\.[0-9]+$")
            self.assertEqual(resolve_card(key, source, {}, REPO_ROOT)["version"], source["version"])
            script = REPO_ROOT / "dashboard/sonoff" / source.get("asset", f"{key}.js")
            self.assertEqual(parse_card_header(script)["version"], source["version"])
        key = "fixture-card"
        with TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "dashboard/sonoff" / "custom.js"
            path.parent.mkdir(parents=True)
            path.write_bytes(b"// sonoff_version: 9.9.9\nexport {};\n")
            declared = {"asset": "custom.js", "title": "Fixture", "integrations": ["zha"]}
            with self.assertRaisesRegex(ValueError, "SemVer"):
                resolve_card(key, declared, {}, root)
            declared["version"] = "v1"
            with self.assertRaisesRegex(ValueError, "SemVer"):
                resolve_card(key, declared, {}, root)
            declared["version"] = "2.0.0"
            self.assertEqual(resolve_card(key, declared, {}, root)["version"], "2.0.0")

    def test_shared_local_card_and_platform_conflict(self):
        """A shared local card keeps one definition and rejects conflicting platforms."""
        header = (
            "/**\n * @name Shared card\n * @version 1.0.0\n"
            " * @description Shared fixture card.\n */\nexport {};\n"
        )
        with TemporaryDirectory() as directory:
            root = Path(directory)
            module = root / "dashboard/sonoff/shared-card.js"
            module.parent.mkdir(parents=True)
            module.write_text(header, encoding="utf-8")
            write_device_tree(root, {
                "alpha": {"model": "ALPHA", "integrations": ["zha", "mqtt"], "dashboard": {"shared-card": ["zha"]}},
                "beta": {"model": "BETA", "integrations": ["zha", "mqtt"], "dashboard": {"shared-card": ["zha"]}},
            })
            devices, _pins, cards = load_sources(root)
            self.assertEqual(cards["shared-card"]["integrations"], ["zha"])
            self.assertEqual({item["id"]: item["dashboard"] for item in devices},
                             {"alpha": ["shared-card"], "beta": ["shared-card"]})
            write_device_tree(root, {
                "alpha": {"model": "ALPHA", "integrations": ["zha", "mqtt"], "dashboard": {"shared-card": ["zha"]}},
                "beta": {"model": "BETA", "integrations": ["zha", "mqtt"], "dashboard": {"shared-card": ["mqtt"]}},
            })
            with self.assertRaisesRegex(ValueError, "conflicting platforms"):
                load_sources(root)
