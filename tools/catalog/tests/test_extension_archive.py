"""Test archive assembly without relying on a particular upstream revision."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from jsonschema import ValidationError

from tools.catalog.tests.diagnostics import FIXTURE_ROOT, CatalogTestCase
from tools.package import package_extensions as pkg


class ArchiveCase(CatalogTestCase):
    """Exercise workspace bytes, pinned scripts and release metadata together."""

    source = pkg.gen.REPO_ROOT

    def setUp(self):
        """Use the selected manifests, replacing network bytes with isolated fixtures."""
        super().setUp()
        self.enterContext(patch.object(pkg.gen, "REPO_ROOT", self.source))
        self.enterContext(patch.object(pkg.gen, "BLUEPRINTS_ROOT", self.source / "blueprints"))
        # Include all declared models in the fixture registration.
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cache = self.root / "cache"
        self.enterContext(patch.object(pkg, "CACHE_ROOT", self.cache))
        devices = pkg.gen.load_devices(pkg.gen.REPO_ROOT / "devices/catalog.yaml")
        self.images = {d["id"]: d["image"] for d in devices if "image" in d}
        self.scripts = {}
        for device in devices:
            for key in device["quirks"]:
                for rule in device["match_rules"]:
                    if rule["integration"] == "zha":
                        model = rule["predicates"]["model"]
                        self.scripts.setdefault(key, bytearray()).extend(f'QuirkBuilder("SONOFF", "{model}")\n'.encode())
        self.pin = self.enterContext(patch.object(pkg.sources, "resolve_quirk",
                                                  side_effect=lambda key, *_: ({}, bytes(self.scripts[key]))))
        self.enterContext(patch.object(pkg.gen, "utc_second", return_value="2026-12-18T07:30:42Z"))
        self.asset = self.enterContext(patch.object(pkg.sources, "download", return_value=b"module"))
        cards = pkg.gen.load_cards(pkg.gen.REPO_ROOT / "dashboard/catalog.yaml")
        upstream = {k: v for k, v in cards.items() if "repository" in v}
        self.releases = {}
        for key, source in upstream.items():
            repo = source["repository"]
            asset = source.get("asset", key + ".js")
            url = f"https://github.com/{repo}/releases/download/v1.2.3/{asset}"
            release = self.releases.setdefault(f"repos/{repo}/releases/latest", dict(
                id=1, tag_name="v1.2.3", draft=False, prerelease=False, assets=[],
            ))
            if not any(item["name"] == asset for item in release["assets"]):
                release["assets"].append(dict(name=asset, size=6, browser_download_url=url))
        self.api = self.enterContext(patch.object(pkg.sources, "github_api", side_effect=self.releases.__getitem__))


class ExtensionArchiveTests(ArchiveCase):
    """Exercise cache and failure paths with a controlled set of resources."""

    source = FIXTURE_ROOT
    key = "panel-quirk"
    card = "remote-card"

    def test_cached_build(self):
        """Warm default and offline builds never query GitHub, including releases."""
        expected = pkg.build([])
        # Fail even on metadata-only requests or unexpected override resolution.
        self.pin.side_effect = self.api.side_effect = self.asset.side_effect = AssertionError
        self.assertEqual(pkg.build([]), expected)
        self.assertEqual(pkg.build([], mode="offline"), expected)
        script = self.root / "override.py"
        script.write_bytes(self.scripts[self.key] + b"# edit")
        _, files = pkg.build([f"{self.key}={script}"], mode="offline")
        self.assertEqual(files[f"quirks/{self.key}/quirk.py"], script.read_bytes())
        self.assertEqual(pkg.build([]), expected)

    def test_offline_and_repair(self):
        """Missing or damaged entries fail offline and reload individually online."""
        with self.assertRaisesRegex(ValueError, "offline cache"):
            pkg.build([], mode="offline")
        self.pin.assert_not_called()
        expected = pkg.build([])
        # Damage each cache entry in isolation and verify only its source is fetched.
        for kind in ("dashboard", "quirks"):
            entries = list((self.cache / kind).glob("*.cache"))
            self.assertTrue(entries, kind)
            for entry in entries:
                self.pin.reset_mock()
                self.api.reset_mock()
                self.asset.reset_mock()
                entry.write_bytes(entry.read_bytes() + b"x")
                with self.assertRaisesRegex(ValueError, "offline cache"):
                    pkg.build([], mode="offline")
                self.assertEqual(pkg.build([]), expected)
                self.assertEqual(self.pin.call_count, int(kind == "quirks"))
                self.assertEqual(self.api.call_count, int(kind == "dashboard"))
                self.assertEqual(self.asset.call_count, int(kind == "dashboard"))

    def test_refresh(self):
        """Explicit refresh updates both pins and card releases, retaining good bytes on failure."""
        expected = pkg.build([])
        self.asset.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            pkg.build([], mode="refresh")
        self.assertEqual(pkg.build([], mode="offline"), expected)
        # Change the upstream tag and asset without touching the declaration.
        self.asset.side_effect = None
        self.asset.return_value = b"new js"
        source = pkg.gen.load_cards(self.source / "dashboard/catalog.yaml")[self.card]
        release = self.releases[f"repos/{source['repository']}/releases/latest"]
        release["tag_name"] = "v2.0.0"
        for asset in release["assets"]:
            asset["browser_download_url"] = asset["browser_download_url"].replace("v1.2.3", "v2.0.0")
        self.pin.reset_mock()
        doc, files = pkg.build([], mode="refresh")
        self.assertEqual(self.pin.call_count, len(self.scripts))
        card = doc["dashboard"][self.card]
        self.assertEqual(card["version"], "2.0.0")
        self.assertEqual(files[card["download_url"]], b"new js")
        self.assertEqual(pkg.build([], mode="offline"), (doc, files))

    def test_pin_change(self):
        """Changing one commit invalidates just its own cached registration."""
        pkg.build([])
        self.pin.reset_mock()
        self.api.reset_mock()
        # Preserve all unrelated manifests and use a different valid SHA.
        load = pkg.gen.load_yaml
        manifest = pkg.gen.REPO_ROOT / "quirks/catalog.yaml"
        pins = load(manifest)
        pins[self.key]["commit"] = "a" * 40
        with patch.object(pkg.gen, "load_yaml", side_effect=lambda p: pins if p == manifest else load(p)):
            with self.assertRaisesRegex(ValueError, self.key):
                pkg.build([], mode="offline")
            pkg.build([])
        self.pin.assert_called_once()
        self.api.assert_not_called()

    def test_pair(self):
        """Keep two same-second builds and their exact bytes."""
        # Local override must bypass the remote resolver for this ID.
        script = self.root / "override.py"
        script.write_bytes(self.scripts[self.key] + b"# edit")
        first = pkg.export(self.root, [f"{self.key}={script}"])
        self.assertNotIn(self.key, [call.args[0] for call in self.pin.call_args_list])
        second = pkg.export(self.root, [])
        self.assertEqual(first.name, "sonoff-extensions-local-20261218T073042Z.zip")
        self.assertEqual(second.name, first.stem + "-1.zip")
        with ZipFile(first) as archive:
            self.assertEqual(archive.read(f"quirks/{self.key}/quirk.py"), script.read_bytes())
        with ZipFile(second) as archive:
            raw = archive.read("catalog.json")
            self.assertEqual(raw, (self.root / "catalog.json").read_bytes())
            self.assertIn(b'\n  "blueprints": {\n', raw)
            doc = json.loads(raw)
            pkg.validate_package_catalog(doc)
            panel = next(d for d in doc["devices"] if d["id"] == "fixture-panel")
            with patch.dict(panel, blueprints=list(panel["blueprints"])), self.assertRaises(ValidationError):
                pkg.validate_package_catalog(doc)
            self.assertEqual(doc["built_at"], "2026-12-18T07:30:42Z")
            card = doc["dashboard"][self.card]
            self.assertEqual(card["version"], "1.2.3")
            self.assertEqual(archive.read(card["download_url"]), b"module")
            for bp in doc["blueprints"].values():
                self.assertEqual(archive.read(bp["import_url"]), (pkg.gen.REPO_ROOT / bp["import_url"]).read_bytes())

    def test_rejection(self):
        """Reject bad overrides and never replace an earlier good result on timeout."""
        # Invalid inputs must not reach the network.
        for args in (["unknown=x"], [self.key + "=x"] * 2):
            with self.assertRaisesRegex(ValueError, "unknown, duplicate or incomplete override"):
                pkg.export(self.root, args)
        with self.assertRaises(FileNotFoundError):
            pkg.export(self.root, [f"{self.key}={self.root / 'missing'}"])
        catalog = self.root / "catalog.json"
        catalog.write_bytes(b"previous")
        self.asset.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            pkg.export(self.root, [])
        self.assertEqual(catalog.read_bytes(), b"previous")
        self.assertFalse(list(self.root.glob("*.zip")))

    def test_dynamic_registration_is_rejected(self):
        """Packaging uses the same literal-registration rule as Hub install."""
        raw = b'QuirkBuilder("SONOFF", "X")\nQuirkBuilder(maker, model)\n'
        with self.assertRaisesRegex(ValueError, "dynamic registration"):
            pkg.sources.check_registration(self.key, raw, {("SONOFF", "X")})

    def test_registration_contract(self):
        """Reject unsupported registration shapes before generating a ZIP."""
        # These were previously accepted or caused a tuple index error.
        for raw in (b'mod.QuirkBuilder("SONOFF","X")', b'QuirkBuilder(manufacturer="SONOFF", model="X")',
                    b'b=QuirkBuilder("SONOFF","X"); b.also_applies_to("SONOFF","Y")'):
            with self.subTest(raw=raw), self.assertRaisesRegex(ValueError, "unsupported or dynamic registration"):
                pkg.sources.check_registration(self.key, raw, {("SONOFF", "X")})
        with self.assertRaisesRegex(ValueError, "invalid Quirk size"):
            pkg.sources.check_registration(self.key, b"x" * (pkg.sources.MAX_QUIRK_BYTES + 1), {("SONOFF", "X")})

    def test_cross_quirk_alias(self):
        """An extra registration can conflict even when the declared IDs differ."""
        # Reuse a model registered by a different Quirk.
        alias = "TEST-SENSOR"
        script = self.root / "conflict.py"
        script.write_bytes(self.scripts[self.key].rstrip() + f'.also_applies_to("SONOFF","{alias}")'.encode())
        with self.assertRaisesRegex(ValueError, "duplicate Quirk registration") as error:
            pkg.export(self.root, [f"{self.key}={script}"])
        self.assertIn(alias, str(error.exception))

    def test_blocked(self):
        """Honor both denied tags and hashes when gathering card files."""
        pkg.build([])
        # Simulate a maintainer blocking the otherwise valid fixture.
        cards = pkg.gen.load_cards(pkg.gen.REPO_ROOT / "dashboard/catalog.yaml")
        for field, value in (("blocked_tags", "v1.2.3"), ("blocked_sha256", pkg.sha256(b"module").hexdigest())):
            with patch.object(pkg.gen, "load_cards", return_value=cards), patch.dict(cards[self.card], {field: [value]}):
                with self.assertRaisesRegex(ValueError, self.card):
                    pkg.build([], mode="offline")
                reason = "no allowed release" if field == "blocked_tags" else "blocked asset"
                with self.assertRaisesRegex(ValueError, f"{self.card}: {reason}"):
                    pkg.build([])
        self.assert_diagnostic(f"WARNING: {self.card}: latest release not refreshed (no allowed stable release)")


class WorkspaceArchiveTests(ArchiveCase):
    """Verify the complete working tree independently of synthetic cache tests."""

    def test_declared_assets(self):
        """Compare the actual ZIP with declared resources, including shared artwork."""
        # Derive the expected paths from each manifest, including empty categories.
        preview, _ = pkg.gen.build_from_sources({}, repository="owner/repo")
        with ZipFile(pkg.export(self.root, [])) as archive:
            doc = json.loads(archive.read("catalog.json"))
            pkg.validate_package_catalog(doc)
            self.assertCountEqual((d["id"] for d in doc["devices"]), (d["id"] for d in preview["devices"]))
            for field in ("model", "match_rules", "blueprints", "quirks", "dashboard"):
                self.assertEqual({d["id"]: d.get(field) for d in doc["devices"]},
                                 {d["id"]: d.get(field) for d in preview["devices"]}, field)
            self.assertEqual({d["id"]: d["image"] for d in doc["devices"] if "image" in d}, self.images)
            expected = {"catalog.json", *self.images.values()}
            for path in set(self.images.values()):
                self.assertEqual(archive.read(path), (self.source / path).read_bytes())
            for kind, field in (("blueprints", "import_url"), ("dashboard", "download_url"), ("quirks", "download_url")):
                self.assertEqual(doc[kind].keys(), preview[kind].keys())
                expected.update(entry[field] for entry in doc[kind].values())
            self.assertCountEqual(archive.namelist(), expected)
            for bp in doc["blueprints"].values():
                self.assertEqual(archive.read(bp["import_url"]), (self.source / bp["import_url"]).read_bytes())
            for key, script in self.scripts.items():
                self.assertEqual(archive.read(doc["quirks"][key]["download_url"]), script)
            for key, source in pkg.gen.load_cards(self.source / "dashboard/catalog.yaml").items():
                body = (b"module" if "repository" in source else
                        (self.source / "dashboard/sonoff" / source.get("asset", key + ".js")).read_bytes())
                self.assertEqual(archive.read(doc["dashboard"][key]["download_url"]), body)
            self.assertLessEqual(Path(archive.filename).stat().st_size, 32 * 1024 * 1024)
