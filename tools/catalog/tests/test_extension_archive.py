"""Test archive assembly without relying on a particular upstream revision."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from tools.package import package_extensions as pkg


class ExtensionArchiveTests(TestCase):
    """Exercise workspace bytes, pinned scripts and release metadata together."""

    def setUp(self):
        """Use real manifests, replacing network bytes with isolated fixtures."""
        # Include all declared models in the fixture registration.
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        devices = pkg.gen.load_devices(pkg.gen.REPO_ROOT / "devices/catalog.yaml")
        self.raw = "".join(f"QuirkBuilder({r['predicates']['manufacturer']!r}, {r['predicates']['model']!r})\n"
                           for d in devices for r in d["match_rules"] if r["integration"] == "zha").encode()
        self.pin = self.enterContext(patch.object(pkg.sources, "resolve_quirk", return_value=({}, self.raw)))
        self.enterContext(patch.object(pkg.gen, "utc_second", return_value="2026-12-18T07:30:42Z"))
        self.asset = self.enterContext(patch.object(pkg.sources, "download", return_value=b"module"))
        cards = pkg.gen.load_cards(pkg.gen.REPO_ROOT / "dashboard/catalog.yaml")
        key, source = next((k, v) for k, v in cards.items() if "repository" in v)
        asset = source.get("asset", key + ".js")
        url = f"https://github.com/{source['repository']}/releases/download/v1.2.3/{asset}"
        self.release = dict(id=1, tag_name="v1.2.3", draft=False, prerelease=False,
                            assets=[dict(name=asset, size=6, browser_download_url=url)])
        self.enterContext(patch.object(pkg.sources, "github_api", return_value=self.release))
        self.card = key
        self.key = next(iter(pkg.gen.load_yaml(pkg.gen.REPO_ROOT / "quirks/catalog.yaml")))

    def test_pair(self):
        """Keep two same-second builds and their exact bytes."""
        # Local override must bypass the remote resolver for this ID.
        script = self.root / "override.py"
        script.write_bytes(self.raw + b"# edit")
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
            doc = json.loads(raw)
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
            with self.assertRaises(ValueError):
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

    def test_blocked(self):
        """Honor both denied tags and hashes when gathering card files."""
        # Simulate a maintainer blocking the otherwise valid fixture.
        cards = pkg.gen.load_cards(pkg.gen.REPO_ROOT / "dashboard/catalog.yaml")
        for field, value in (("blocked_tags", "v1.2.3"), ("blocked_sha256", pkg.sha256(b"module").hexdigest())):
            with patch.object(pkg.gen, "load_cards", return_value=cards), patch.dict(cards[self.card], {field: [value]}):
                with self.assertRaises(ValueError):
                    pkg.build([])
