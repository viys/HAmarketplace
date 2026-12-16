"""Keep one Pages prefix stable while the other prefix is published."""

import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from merge_pages import merge, rollback, verify_published


RELATIVE = "quirks/swv2c-quirk/1.0.0/quirk.py"
PRODUCTION = "https://pages.example/catalog.json"
PREVIEW = "https://pages.example/preview/catalog.json"


def http_error(url, code):
    """Build the urllib error raised by a live Pages read."""
    return HTTPError(url, code, "error", hdrs=None, fp=None)


def write_snapshot(root: Path, body: bytes, *, changed="true", previous: bytes | None = None) -> None:
    """Write the minimum snapshot a prefix publish needs."""
    root.mkdir(parents=True, exist_ok=True)
    catalog = {"schema_version": 1, "quirks": {"swv2c-quirk": {"version": "1.0.0", "download_url": "https://pages.example/" + RELATIVE}}}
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


class MergePagesTests(TestCase):
    """A preview deploy must not replace production, and the reverse is also true."""

    def test_preview_update_keeps_production_and_drops_ci_metadata(self):
        """Live production bytes stay at the site root. Acceptance files are not published."""
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source, public = root / "snapshot", root / "public"
            write_snapshot(source, b"from-preview")
            live_catalog = json.dumps({
                "schema_version": 1,
                "quirks": {"swv2c-quirk": {
                    "version": "1.0.0",
                    "download_url": "https://pages.example/" + RELATIVE,
                }},
            }).encode()
            pages = {
                PRODUCTION: live_catalog,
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
                with self.assertRaises(ValueError):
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

    def test_production_rollback_restores_the_previous_catalog_and_keeps_preview(self):
        """Restore uses the previous snapshot and does not drop the live preview prefix."""
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source, public = root / "snapshot", root / "public"
            previous = b'{"schema_version":1,"quirks":{}}'
            write_snapshot(source, b"new", previous=previous)
            pages = {PREVIEW: b'{"schema_version":1,"quirks":{}}'}

            def download(url, headers=None):
                if url not in pages:
                    raise http_error(url, 404)
                return pages[url]

            with patch("merge_pages.download", download):
                rollback(update="production", source=source, production_url=PRODUCTION,
                         preview_url=PREVIEW, destination=public)
            self.assertEqual((public / "catalog.json").read_bytes(), previous)
            self.assertFalse((public / "catalog.previous.json").exists())
            self.assertEqual((public / "preview" / "catalog.json").read_bytes(), pages[PREVIEW])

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
                "quirks": {"swv2c-quirk": {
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

    def test_rollback_restores_the_previous_file_bytes(self):
        """Rollback serves the bytes saved before the fixed path was overwritten."""
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source, public = root / "snapshot", root / "public"
            previous = b'{"schema_version":1,"quirks":{}}'
            write_snapshot(source, b"new", previous=previous)
            saved = source / "previous-hosted" / RELATIVE
            saved.parent.mkdir(parents=True)
            saved.write_bytes(b"old")

            def download(url, headers=None):
                raise http_error(url, 404)

            with patch("merge_pages.download", download):
                rollback(update="production", source=source, production_url=PRODUCTION,
                         preview_url=PREVIEW, destination=public)
            self.assertEqual((public / "catalog.json").read_bytes(), previous)
            self.assertEqual((public / RELATIVE).read_bytes(), b"old")
            self.assertFalse((public / "previous-hosted").exists())
