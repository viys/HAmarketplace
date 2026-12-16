"""Prove a dev Pages publish cannot replace master files, or the reverse."""

import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from assemble_pages import _copy_tree, assemble, main

RELATIVE = "quirks/swv2c-quirk/1.0.0/quirk.py"
COMMIT = "a" * 40
RAW = f"https://raw.githubusercontent.com/zigpy/zha-device-handlers/{COMMIT}/zhaquirks/sonoff/sonoff_swv2c.py"


def write_catalog(directory: Path, url: str, body: bytes | None = None) -> None:
    """Write one ref's catalog and, when supplied, its built quirk file."""
    directory.mkdir(parents=True, exist_ok=True)
    document = {"schema_version": 1, "quirks": {"swv2c-quirk": {"version": "1.0.0", "download_url": url}}}
    (directory / "catalog.json").write_text(json.dumps(document), encoding="utf-8")
    if body is None:
        return
    target = directory / RELATIVE
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(body)


def write_sources(directory: Path) -> None:
    """Write the master authoring pin used to restore a missing production quirk."""
    quirks = directory / "quirks"
    quirks.mkdir(parents=True)
    (quirks / "catalog.yaml").write_text(
        "swv2c-quirk:\n"
        "  version: 1.0.0\n"
        "  repository: zigpy/zha-device-handlers\n"
        f"  commit: {COMMIT}\n"
        "  file: zhaquirks/sonoff/sonoff_swv2c.py\n",
        encoding="utf-8",
    )
    (directory / "LICENSE").write_bytes(b"license\n")


class AssemblePagesTests(TestCase):
    """Keep each ref inside the prefix it owns."""

    def test_changed_ref_does_not_replace_the_other_prefix(self):
        """Master output cannot become /preview, and dev output cannot become the site root."""
        with TemporaryDirectory() as directory:
            root = Path(directory)
            prod, preview, destination = root / "prod", root / "preview-src", root / "public"
            write_catalog(prod, "https://pages.example/quirks/swv2c-quirk/1.0.0/quirk.py", b"from-master")
            evil = prod / "preview" / RELATIVE
            evil.parent.mkdir(parents=True)
            evil.write_bytes(b"evil")
            write_catalog(preview, "https://pages.example/preview/quirks/swv2c-quirk/1.0.0/quirk.py", b"from-dev")
            pages = {
                "https://pages.example/preview/quirks/swv2c-quirk/1.0.0/quirk.py": b"live-preview",
            }

            def download(url, headers=None):
                if url not in pages:
                    raise OSError(url)
                return pages[url]

            with patch("assemble_pages.download", download):
                changed = assemble(
                    prod_dir=prod, prod_url="https://pages.example/catalog.json", prod_changed=True,
                    prod_sources=root / "unused-prod", preview_dir=preview,
                    preview_url="https://pages.example/preview/catalog.json", preview_changed=False,
                    preview_sources=root / "unused-preview", destination=destination,
                )
            self.assertTrue(changed)
            self.assertEqual((destination / RELATIVE).read_bytes(), b"from-master")
            self.assertEqual((destination / "preview" / RELATIVE).read_bytes(), b"live-preview")
            self.assertNotIn(b"evil", (destination / "preview" / RELATIVE).read_bytes())

    def test_master_copy_does_not_touch_an_existing_preview_prefix(self):
        """Copying the site root leaves a preview file that is already in place."""
        with TemporaryDirectory() as directory:
            root = Path(directory)
            src, dest = root / "src", root / "dest"
            write_catalog(src, "https://pages.example/quirks/swv2c-quirk/1.0.0/quirk.py", b"from-master")
            kept = dest / "preview" / "secret"
            kept.parent.mkdir(parents=True)
            kept.write_bytes(b"keep")
            _copy_tree(src, dest, frozenset({"preview"}))
            self.assertEqual(kept.read_bytes(), b"keep")
            self.assertEqual((dest / RELATIVE).read_bytes(), b"from-master")

    def test_missing_files_are_restored_from_that_refs_sources(self):
        """A 404 on master is filled from master sources and does not rewrite a healthy preview."""
        with TemporaryDirectory() as directory:
            root = Path(directory)
            prod, preview = root / "prod", root / "preview-src"
            prod_sources, preview_sources = root / "master", root / "dev"
            write_catalog(prod, "https://pages.example/quirks/swv2c-quirk/1.0.0/quirk.py")
            write_catalog(preview, "https://pages.example/preview/quirks/swv2c-quirk/1.0.0/quirk.py")
            write_sources(prod_sources)
            pages = {
                "https://pages.example/preview/quirks/swv2c-quirk/1.0.0/quirk.py": b"live-preview",
                RAW: b"restored-master",
            }

            def download(url, headers=None):
                if url not in pages:
                    raise OSError(url)
                return pages[url]

            with patch("assemble_pages.download", download):
                changed = assemble(
                    prod_dir=prod, prod_url="https://pages.example/catalog.json", prod_changed=False,
                    prod_sources=prod_sources, preview_dir=preview,
                    preview_url="https://pages.example/preview/catalog.json", preview_changed=False,
                    preview_sources=preview_sources, destination=root / "public",
                )
            public = root / "public"
            self.assertTrue(changed)
            self.assertEqual((public / RELATIVE).read_bytes(), b"restored-master")
            self.assertEqual((public / "LICENSE").read_bytes(), b"license\n")
            self.assertEqual((public / "preview" / RELATIVE).read_bytes(), b"live-preview")

    def test_unchanged_complete_trees_are_not_deployed(self):
        """Skip the site upload when both prefixes already serve their quirk files."""
        with TemporaryDirectory() as directory:
            root = Path(directory)
            prod, preview, public = root / "prod", root / "preview-src", root / "public"
            write_catalog(prod, "https://pages.example/quirks/swv2c-quirk/1.0.0/quirk.py", b"master")
            write_catalog(preview, "https://pages.example/preview/quirks/swv2c-quirk/1.0.0/quirk.py", b"dev")
            flag = root / "github.out"
            pages = {
                "https://pages.example/quirks/swv2c-quirk/1.0.0/quirk.py": b"live-master",
                "https://pages.example/preview/quirks/swv2c-quirk/1.0.0/quirk.py": b"live-preview",
            }

            def download(url, headers=None):
                if url not in pages:
                    raise OSError(url)
                return pages[url]

            argv = [
                "assemble_pages",
                "--prod-dir", str(prod), "--prod-url", "https://pages.example/catalog.json",
                "--prod-changed", "false", "--prod-sources", str(root / "master"),
                "--preview-dir", str(preview), "--preview-url", "https://pages.example/preview/catalog.json",
                "--preview-changed", "false", "--preview-sources", str(root / "dev"),
                "--destination", str(public),
            ]
            with patch.object(sys, "argv", argv), patch.dict(os.environ, {"GITHUB_OUTPUT": str(flag)}), patch(
                "assemble_pages.download", download,
            ):
                self.assertEqual(main(), 0)
            self.assertEqual(flag.read_text(encoding="utf-8"), "changed=false\n")
            self.assertFalse((public / "catalog.json").exists())

    def test_incomplete_tree_is_not_published(self):
        """Fail instead of uploading a prefix that is still missing its quirk file."""
        with TemporaryDirectory() as directory:
            root = Path(directory)
            prod, preview = root / "prod", root / "preview-src"
            write_catalog(prod, "https://pages.example/quirks/swv2c-quirk/1.0.0/quirk.py")
            write_catalog(preview, "https://pages.example/preview/quirks/swv2c-quirk/1.0.0/quirk.py", b"from-dev")
            sources = root / "master"
            write_sources(sources)
            (sources / "quirks" / "catalog.yaml").write_text("other-quirk:\n  version: 1.0.0\n", encoding="utf-8")
            with patch("assemble_pages.download", side_effect=OSError("missing")), self.assertRaises(ValueError):
                assemble(
                    prod_dir=prod, prod_url="https://pages.example/catalog.json", prod_changed=True,
                    prod_sources=sources, preview_dir=preview,
                    preview_url="https://pages.example/preview/catalog.json", preview_changed=True,
                    preview_sources=root / "dev", destination=root / "public",
                )
