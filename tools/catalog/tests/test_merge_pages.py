"""Keep one Pages prefix stable while the other prefix is published."""

import json
import os
from hashlib import sha256
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.error import HTTPError

from tools.catalog.tests.diagnostics import CatalogTestCase

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import generate_catalog as generator
from merge_pages import PublishedMismatch, main, merge, rollback, verify_published


RELATIVE = "quirks/demo-quirk/1.0.0/quirk.py"
PRODUCTION = "https://pages.example/catalog.json"
PREVIEW = "https://pages.example/preview/catalog.json"


def http_error(url, code):
    """Build the urllib error raised by a live Pages read."""
    return HTTPError(url, code, "error", hdrs=None, fp=None)


def write_snapshot(root: Path, body: bytes, *, changed="true", previous: bytes | None = None) -> None:
    """Write the minimum snapshot a prefix publish needs."""
    root.mkdir(parents=True, exist_ok=True)
    catalog = {"schema_version": 1, "quirks": {"demo-quirk": {"version": "1.0.0", "download_url": "https://pages.example/" + RELATIVE}}}
    (root / "catalog.json").write_text(json.dumps(catalog), encoding="utf-8")
    target = root / RELATIVE
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(body)
    (root / "changed.txt").write_text(changed + "\n", encoding="ascii")
    (root / "acceptance.json").write_text("{}\n", encoding="utf-8")
    nested = root / "preview" / "catalog.json"
    nested.parent.mkdir(parents=True, exist_ok=True)
    nested.write_bytes(b"hidden-preview")
    if previous is not None:
        (root / "catalog.previous.json").write_bytes(previous)


class MergePagesTests(CatalogTestCase):
    """A preview deploy must not replace production, and the reverse is also true."""

    def test_preview_update_keeps_production_and_drops_ci_metadata(self):
        """Live production bytes stay at the site root. Acceptance files are not published."""
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source, public = root / "snapshot", root / "public"
            write_snapshot(source, b"from-preview")
            artwork = "devices/images/demo.png"
            png = next((generator.REPO_ROOT / "devices/images").glob("*.png")).read_bytes()
            live_catalog = json.dumps({
                "schema_version": 1,
                "devices": [{"image": "https://pages.example/" + artwork}] * 2,
                "quirks": {"demo-quirk": {
                    "version": "1.0.0",
                    "download_url": "https://pages.example/" + RELATIVE,
                }},
            }).encode()
            pages = {
                PRODUCTION: live_catalog,
                "https://pages.example/" + artwork: png,
                "https://pages.example/" + RELATIVE: b"live-production",
            }

            def download(url, headers=None):
                if url not in pages:
                    raise http_error(url, 404)
                return pages[url]

            with patch("merge_pages.download", download):
                changed = merge(update="preview", source=source, production_url=PRODUCTION,
                                preview_url=PREVIEW, destination=public)
            self.assertTrue(changed)
            self.assertEqual((public / "catalog.json").read_bytes(), live_catalog)
            self.assertEqual((public / artwork).read_bytes(), png)
            self.assertFalse((public / "preview" / artwork).exists())
            self.assertEqual((public / RELATIVE).read_bytes(), b"live-production")
            self.assertEqual((public / "preview" / RELATIVE).read_bytes(), b"from-preview")
            self.assertFalse((public / "acceptance.json").exists())
            self.assertFalse((public / "preview" / "acceptance.json").exists())
            self.assertNotEqual((public / "preview" / "catalog.json").read_bytes(), b"hidden-preview")

    def test_missing_production_does_not_invent_a_root_catalog(self):
        """A 404 on the other prefix leaves that prefix absent."""
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source, public = root / "snapshot", root / "public"
            write_snapshot(source, b"from-preview")

            def download(url, headers=None):
                raise http_error(url, 404)

            with patch("merge_pages.download", download):
                merge(update="preview", source=source, production_url=PRODUCTION,
                      preview_url=PREVIEW, destination=public)
                with self.assertRaisesRegex(ValueError, "other Pages prefix"):
                    merge(update="preview", source=source, production_url=PRODUCTION,
                          preview_url=PREVIEW, destination=public, require_counterpart=True)
            self.assertFalse((public / "catalog.json").exists())
            self.assertTrue((public / "preview" / "catalog.json").is_file())

    def test_unreadable_production_does_not_write_the_site(self):
        """A failed read must not leave a partial tree for Pages to deploy."""
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source, public = root / "snapshot", root / "public"
            write_snapshot(source, b"from-preview")

            def download(url, headers=None):
                raise http_error(url, 500)

            with patch("merge_pages.download", download):
                with self.assertRaisesRegex(ValueError, f"could not read {PRODUCTION}"):
                    merge(update="preview", source=source, production_url=PRODUCTION,
                          preview_url=PREVIEW, destination=public)
            self.assertFalse(public.exists())

    def test_unchanged_snapshot_is_not_deployed(self):
        """A master build that matches the live catalog does not replace the site."""
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source, public = root / "snapshot", root / "public"
            write_snapshot(source, b"same", changed="false")
            changed = merge(update="production", source=source, production_url=PRODUCTION,
                            preview_url=PREVIEW, destination=public)
            self.assertFalse(changed)
            self.assertFalse(public.exists())

    def test_production_only_deployment(self):
        """Publish, verify and restore Production without any Preview requests."""
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source, public = root / "snapshot", root / "public"
            previous = b'{"schema_version":1,"quirks":{}}'
            write_snapshot(source, b"new", previous=previous)
            args = ["--source", str(source), "--destination", str(public), "--production-url", PRODUCTION]
            # Only the live production catalog exists before deployment.
            def production_download(url):
                """Reject Preview reads even when a missing catalog would be tolerated."""
                # Simulate a production site without optional metadata.
                self.assertNotIn("/preview/", url)
                if url != PRODUCTION:
                    raise http_error(url, 404)
                return previous

            with patch("merge_pages.download", side_effect=production_download):
                self.assertEqual(main(["--update", "production", *args]), 0)
            self.assertFalse((public / "preview").exists())
            self.assertFalse((source / "previous-site/preview").exists())
            self.assertEqual((public / RELATIVE).read_bytes(), b"new")
            with patch("merge_pages.download", side_effect=[(public / "catalog.json").read_bytes(), b"new"]):
                verify_published(PRODUCTION, source)
            with patch("merge_pages.download", side_effect=AssertionError("offline restore")):
                self.assertEqual(main(["--rollback", "production", *args]), 0)
            self.assertEqual((public / "catalog.json").read_bytes(), previous)
            self.assertFalse((public / "preview").exists())

    def test_production_rollback_restores_the_previous_catalog_and_keeps_preview(self):
        """Restore uses the previous snapshot and does not drop the live preview prefix."""
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source, public = root / "snapshot", root / "public"
            previous = b'{"schema_version":1,"quirks":{}}'
            write_snapshot(source, b"new", previous=previous)
            pages = {PREVIEW: b'{"schema_version":1,"devices":[]}', PRODUCTION: previous,
                     PRODUCTION.removesuffix("catalog.json") + "LICENSE": b"old license"}

            def download(url, headers=None):
                """Supply the pre-deployment site and its optional files."""
                if url not in pages:
                    raise http_error(url, 404)
                return pages[url]

            with patch("merge_pages.download", download):
                merge(update="production", source=source, production_url=PRODUCTION,
                      preview_url=PREVIEW, destination=root / "deploy")
            with patch("merge_pages.download", side_effect=AssertionError("offline restore")):
                rollback(update="production", source=source, production_url=PRODUCTION,
                         preview_url=PREVIEW, destination=public)
            self.assertEqual((public / "catalog.json").read_bytes(), previous)
            self.assertFalse((public / "catalog.previous.json").exists())
            self.assertFalse((public / RELATIVE).exists())
            self.assertEqual((public / "LICENSE").read_bytes(), b"old license")
            self.assertEqual((public / "preview" / "catalog.json").read_bytes(), pages[PREVIEW])
            # A production-only rollback ignores Preview even in a dual-prefix backup.
            rollback(update="production", source=source, production_url=PRODUCTION,
                     preview_url=None, destination=public)
            self.assertEqual((public / "catalog.json").read_bytes(), previous)
            self.assertFalse((public / "preview").exists())

    def test_verify_requires_the_live_catalog_to_match(self):
        """An online mismatch is a failed publish."""
        with TemporaryDirectory() as directory:
            source = Path(directory)
            write_snapshot(source, b"served")

            def download(url, headers=None):
                if url.endswith("/catalog.json"):
                    return b"different"
                return b"served"

            with patch("merge_pages.download", download):
                with self.assertRaisesRegex(ValueError, "does not match"):
                    verify_published(PRODUCTION, source)

    def test_preview_update_keeps_hosted_blueprint_and_dashboard_files(self):
        """A preview deploy copies production files whose catalog URLs stay on that prefix."""
        blueprint = "blueprints/automation/sonoff/door.yaml"
        card = "dashboard/sonoff/card.js"
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source, public = root / "snapshot", root / "public"
            write_snapshot(source, b"from-preview")
            live_catalog = json.dumps({
                "schema_version": 1,
                "blueprints": {"door": {"version": "1.0.0", "import_url": "https://pages.example/" + blueprint}},
                "quirks": {},
                "dashboard": {"card": {"version": "1.0.0", "download_url": "https://pages.example/" + card}},
            }).encode()
            pages = {
                PRODUCTION: live_catalog,
                "https://pages.example/" + blueprint: b"blueprint\n",
                "https://pages.example/" + card: b"card\n",
            }

            def download(url, headers=None):
                if url not in pages:
                    raise http_error(url, 404)
                return pages[url]

            with patch("merge_pages.download", download):
                merge(update="preview", source=source, production_url=PRODUCTION,
                      preview_url=PREVIEW, destination=public)
            self.assertEqual((public / blueprint).read_bytes(), b"blueprint\n")
            self.assertEqual((public / card).read_bytes(), b"card\n")
            self.assertFalse((public / "preview" / blueprint).exists())

    def test_production_update_does_not_require_preview_repository_links(self):
        """Preview blueprint, quirk, and dashboard links stay in the repository and are not Pages files."""
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source, public = root / "snapshot", root / "public"
            write_snapshot(source, b"from-production")
            preview_catalog = json.dumps({
                "schema_version": 1,
                "blueprints": {"door": {
                    "version": "1.0.0",
                    "import_url": "https://github.com/owner/repo/blob/master/extensions/blueprints/automation/sonoff/door.yaml",
                }},
                "quirks": {"demo-quirk": {
                    "version": "1.0.0",
                    "download_url": "https://raw.githubusercontent.com/owner/up/" + "a" * 40 + "/file.py",
                }},
                "dashboard": {"card": {
                    "version": "1.0.0",
                    "download_url": "https://raw.githubusercontent.com/owner/repo/master/extensions/dashboard/sonoff/card.js",
                }},
            }).encode()

            def download(url, headers=None):
                if url == PREVIEW:
                    return preview_catalog
                raise http_error(url, 404)

            with patch("merge_pages.download", download):
                merge(update="production", source=source, production_url=PRODUCTION,
                      preview_url=PREVIEW, destination=public)
            self.assertEqual((public / "preview" / "catalog.json").read_bytes(), preview_catalog)
            self.assertFalse((public / "preview" / RELATIVE).exists())
            self.assertEqual((public / RELATIVE).read_bytes(), b"from-production")

    def test_rollback_restores_deleted_renamed_and_overwritten_resources(self):
        """The saved inventory includes retired paths and excludes new ones."""
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source, public = root / "snapshot", root / "public"
            write_snapshot(source, b"new")
            base = PRODUCTION.removesuffix("catalog.json")
            old = {"schema_version": 1, "quirks": {
                key: {"download_url": base + path} for key, path in (
                    ("changed", RELATIVE), ("removed", "quirks/removed/quirk.py"),
                    ("renamed", "quirks/before/quirk.py"))}}
            current = json.loads((source / "catalog.json").read_bytes())
            current["quirks"]["renamed"] = {"download_url": base + "quirks/after/quirk.py"}
            (source / "catalog.json").write_text(json.dumps(current))
            (source / "quirks/after").mkdir()
            (source / "quirks/after/quirk.py").write_bytes(b"after")
            production = {"catalog.json": json.dumps(old).encode(), RELATIVE: b"original",
                          "quirks/removed/quirk.py": b"removed", "quirks/before/quirk.py": b"before"}
            production["resource-digests.json"] = json.dumps({"quirks": {
                key: {"sha256": sha256(production[item["download_url"].removeprefix(base)]).hexdigest()}
                for key, item in old["quirks"].items()}}).encode()
            args = dict(update="production", source=source, production_url=PRODUCTION, preview_url=PREVIEW)
            with patch("merge_pages.preserve_prefix", side_effect=[production, None]):
                merge(**args, destination=root / "deploy")
            rollback(**args, destination=public)
            self.assertEqual({f.relative_to(public).as_posix(): f.read_bytes()
                              for f in public.rglob("*") if f.is_file()}, production)
            self.assertFalse((root / "deploy/previous-site").exists())
            self.assertFalse((root / "deploy/rollback.json").exists())
            saved = source / "previous-site" / RELATIVE
            saved.write_bytes(b"tampered")
            with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                rollback(**args, destination=root / "bad")
            saved.unlink()
            with self.assertRaisesRegex(ValueError, "invalid rollback file"):
                rollback(**args, destination=root / "bad")
            self.assertFalse((root / "bad").exists())

    def test_incomplete_candidate_or_live_tree_blocks_deployment(self):
        """Check hosted paths before writing either deployment artifact."""
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "snapshot"
            write_snapshot(source, b"new")
            args = dict(update="production", source=source, production_url=PRODUCTION,
                        preview_url=PREVIEW, destination=root / "public")
            old = {"catalog.json": (source / "catalog.json").read_bytes()}
            with patch("merge_pages.preserve_prefix", side_effect=[old, None]):
                with self.assertRaisesRegex(ValueError, "incomplete site"):
                    merge(**args)
            (source / RELATIVE).unlink()
            with self.assertRaisesRegex(ValueError, "incomplete site"):
                merge(**args)
            self.assertFalse((root / "public").exists())

    def test_only_confirmed_mismatch_authorizes_rollback(self):
        """Retry propagation and distinguish unavailable infrastructure from bad bytes."""
        with TemporaryDirectory() as directory:
            source = Path(directory)
            write_snapshot(source, b"served")
            out = source / "output"
            args = ["--verify", "--source", directory, "--url", PRODUCTION, "--attempts", "2"]
            catalog = (source / "catalog.json").read_bytes()
            mismatch = "published catalog does not match the accepted snapshot"
            missing = f"missing published file: {PRODUCTION}"
            unavailable = "could not verify published site: "
            for replies, error, restore in [
                ([b"old", b"bad"], mismatch, True),
                ([http_error(PRODUCTION, 404), http_error(PRODUCTION, 404)], missing, True),
                ([catalog, b"bad", catalog, b"bad"], f"published file does not match the accepted snapshot: {RELATIVE}", True),
                ([b"old", catalog, b"served"], None, False),
                ([b"old", TimeoutError()], unavailable + f"could not read {PRODUCTION}", False),
                ([TimeoutError(), http_error(PRODUCTION, 404)], unavailable + missing, False),
                ([OSError(), http_error(PRODUCTION, 503)], unavailable + f"could not read {PRODUCTION}", False),
            ]:
                with self.subTest(replies=replies), patch.dict(os.environ, {"GITHUB_OUTPUT": str(out)}), \
                        patch("merge_pages.download", side_effect=replies), patch("merge_pages.time.sleep"):
                    out.write_text("")
                    (source / "rollback.json").write_text("{}")
                    if error:
                        self.assert_cli_error(error, main, args)
                    else:
                        self.assertEqual(main(args), 0)
                    self.assertEqual(out.read_text(), "restore=true\n" if restore else "")
            # A first publish has no previous site and must not attempt a rollback.
            (source / "rollback.json").unlink()
            out.write_text("")
            with patch.dict(os.environ, {"GITHUB_OUTPUT": str(out)}), patch("merge_pages.download", return_value=b"bad"):
                self.assert_cli_error(mismatch, main, [*args[:-1], "1"])
            self.assertEqual(out.read_text(), "")


class ProductionSiteTests(CatalogTestCase):
    """Rehearse a full publication against isolated on-disk Pages prefixes."""

    def test_legacy_binding_identity(self):
        """Reject stale identity rules before copying platforms to an old device."""
        key = "demo"
        manifest = {"panel": {"model": "PANEL", "integrations": ["zha", "mqtt"], "blueprints": {key: ["zha"]}}}
        self.enterContext(patch.object(generator, "load_yaml", return_value=manifest))
        source, = generator.load_devices(Path("devices.yaml"))
        # Keep the ID and file stable while changing one part of the legacy identity.
        zha, mqtt = source["match_rules"]
        other = dict(mqtt, predicates=dict(mqtt["predicates"], model_id="OTHER-MODEL"))
        for field, value in (("manufacturer", "OTHER"), ("model", "OTHER"),
                             ("match_rules", [zha, other]), ("match_rules", [zha])):
            legacy = dict(source, blueprints=[key])
            legacy[field] = value
            previous = {"devices": [legacy], "blueprints": {key: {}}}
            with self.subTest(field=field, value=value), self.assertRaisesRegex(ValueError, f"panel.*{field}"):
                generator.migrate_blueprint_bindings(previous, {})
            self.assertEqual(legacy["blueprints"], [key])

    def test_selective_publish_and_recovery(self):
        """Publish, verify, retry and restore using real schema and file checks."""
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "LICENSE").write_bytes(b"license")
            sources, site = root / "extensions", root / "live"
            base = "https://owner.github.io/repo/"
            urls = dict(production_url=base + "catalog.json", preview_url=base + "preview/catalog.json")
            for directory in ("devices", "blueprints/automation/sonoff", "quirks", "dashboard/sonoff"):
                (sources / directory).mkdir(parents=True)
            blueprint = "blueprints/automation/sonoff/demo.yaml"
            script = "quirks/demo/quirk.py"
            module = "dashboard/sonoff/demo.js"
            devices = sources / "devices/catalog.yaml"
            pins = sources / "quirks/catalog.yaml"
            cards = sources / "dashboard/catalog.yaml"
            devices.write_text("demo: {model: DEMO, integrations: [zha, mqtt], blueprints: {demo: [zha]}, quirks: [demo], dashboard: [demo]}")
            pins.write_text("demo: {version: 1.0.0}")
            cards.write_text("upstream: {}\nsonoff: {demo: {version: 1.0.0, title: Demo, integrations: [zha]}}")
            (sources / blueprint).write_text('blueprint: {description: "version: 1.0.0"}')
            (sources / module).write_bytes(b"old js")
            preview = b'{"schema_version":1,"devices":[]}'
            preview_source = root / "preview-snapshot"
            preview_source.mkdir()
            (preview_source / "catalog.json").write_bytes(preview)
            (preview_source / "changed.txt").write_text("true")

            def download(url, headers=None):
                """Serve the currently deployed temporary directory."""
                path = site / url.removeprefix(base)
                if not path.is_file():
                    raise http_error(url, 404)
                return path.read_bytes()

            def build(name, *flags):
                """Stage one clean snapshot with production CLI arguments."""
                args = ["generate_catalog", "--repository", "owner/repo", "--host-on-pages",
                        "--published-url", urls["production_url"], "--enforce-version-lock",
                        "--acceptance", "--output", str(root / name / "catalog.json"), *flags]
                with patch.object(sys, "argv", args):
                    return generator.main()

            with patch("merge_pages.download", download), patch.object(generator, "REPO_ROOT", sources), patch.object(
                generator, "BLUEPRINTS_ROOT", sources / "blueprints",
            ), patch.object(generator, "verify_remote_file"), patch.object(
                generator, "resolve_quirk", return_value=({"version": "1.0.0"}, b'QuirkBuilder("SONOFF", "DEMO")'),
            ) as resolve:
                # An empty site requires explicit bootstrap, first preview and then production.
                with self.assertRaisesRegex(ValueError, "other Pages prefix"):
                    merge(update="preview", source=preview_source, destination=site, require_counterpart=True, **urls)
                merge(update="preview", source=preview_source, destination=site, **urls)
                self.assert_cli_error("production baseline missing, explicit initialization required", build, "uninitialized")
                self.assertEqual(build("first", "--initialize"), 0)
                self.assert_diagnostic("WARNING: demo/demo blueprint.input uncertain integration")
                merge(update="production", source=root / "first", destination=root / "one",
                      require_counterpart=True, **urls)
                self.assertEqual((root / "one/preview/catalog.json").read_bytes(), preview)
                site = root / "one"
                original = {p.relative_to(site): p.read_bytes() for p in site.rglob("*") if p.is_file()}
                # Rehearse the legacy cutover and rollback against a complete Pages tree.
                legacy = json.loads((site / "catalog.json").read_bytes())
                legacy["devices"][0]["model"] = legacy["devices"][0]["model"][0]
                legacy["devices"][0]["blueprints"] = ["missing"]
                (site / "catalog.json").write_text(json.dumps(legacy))
                self.assert_cli_error("unverified legacy binding demo/missing", build, "unknown")
                legacy["devices"][0]["blueprints"] = ["demo"]
                (site / "catalog.json").write_text(json.dumps(legacy))
                self.assertEqual(build("migration"), 0)
                migrated = root / "migration"
                self.assertEqual(json.loads((migrated / "catalog.previous.json").read_bytes()), legacy)
                self.assertEqual(json.loads((migrated / "catalog.json").read_bytes())["blueprints"],
                                 legacy["blueprints"])
                self.assertEqual((migrated / "resource-digests.json").read_bytes(),
                                 original[Path("resource-digests.json")])
                merge(update="production", source=migrated, destination=root / "cutover", **urls)
                site = root / "cutover"
                rollback(update="production", source=migrated, destination=root / "legacy", **urls)
                self.assertEqual(json.loads((root / "legacy/catalog.json").read_bytes()), legacy)
                site = root / "one"
                (site / "catalog.json").write_bytes(original[Path("catalog.json")])
                # Only a verified metadata change can alter the same published version.
                devices.write_text(devices.read_text().replace("demo: [zha]", "demo: [zha, mqtt]"))
                self.assertEqual(build("corrected"), 0)
                corrected = json.loads((root / "corrected/catalog.json").read_bytes())
                self.assertEqual(corrected["devices"][0]["blueprints"], {"demo": ["zha", "mqtt"]})
                self.assertEqual((root / "corrected/changed.txt").read_text().strip(), "true")
                self.assertEqual((root / "corrected/resource-digests.json").read_bytes(),
                                 original[Path("resource-digests.json")])
                (sources / blueprint).write_text('blueprint: {description: "version: 1.0.0"}\n# edit')
                self.assertEqual(build("held"), 0)
                self.assert_diagnostic("WARNING: demo differs from production, retaining platform bindings")
                self.assertEqual((root / "held/changed.txt").read_text().strip(), "false")
                # Upgrade the blueprint, retain a changed pin and retire the card.
                (sources / blueprint).write_text('blueprint: {description: "version: 1.0.1"}')
                pins.write_text("demo: {version: 1.0.0, branch: changed}")
                devices.write_text("demo: {model: DEMO, integrations: [zha, mqtt], blueprints: {demo: [zha]}, quirks: [demo]}")
                cards.write_text("upstream: {}\nsonoff: {}")
                self.assertEqual(build("mixed"), 0)
                resolve.assert_called_once()
                snap = root / "mixed"
                self.assertTrue(merge(update="production", source=snap, destination=root / "two", **urls))
                site = root / "two"
                verify_published(urls["production_url"], snap)
                self.assertFalse((site / module).exists())
                self.assertEqual((site / script).read_bytes(), b'QuirkBuilder("SONOFF", "DEMO")')
                self.assertIn(b"1.0.1", (site / blueprint).read_bytes())
                self.assertEqual((site / "preview/catalog.json").read_bytes(), preview)
                self.assertEqual(json.loads((site / "resource-digests.json").read_bytes())["dashboard"], {})
                self.assertEqual(build("retry"), 0)
                self.assertFalse(merge(update="production", source=root / "retry", destination=root / "noop", **urls))
                (site / blueprint).write_bytes(b"corrupt")
                with self.assertRaisesRegex(PublishedMismatch, "published file does not match.*demo.yaml"):
                    verify_published(urls["production_url"], snap)
                self.assert_cli_error("production baseline digest mismatch", build, "corrupt")
                rollback(update="production", source=snap, destination=root / "restore", **urls)
                site = root / "restore"
                self.assertEqual(original, {p.relative_to(site): p.read_bytes() for p in site.rglob("*") if p.is_file()})
                self.assertEqual(build("retry-after-rollback"), 0)
                self.assertEqual((root / "retry-after-rollback/changed.txt").read_text().strip(), "true")
                pins.write_text("[invalid")
                self.assert_cli_error("while parsing a flow sequence", build, "invalid")
                pins.write_text("demo: {version: 1.0.0}")
                (sources / blueprint).unlink()
                self.assert_cli_error("missing blueprint: automation/sonoff/demo.yaml", build, "missing")
