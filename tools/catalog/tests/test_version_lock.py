"""Reject a production publish that reuses a version with different bytes."""

import json
import os
from hashlib import sha256
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from generate_catalog import current_digests, main, reject_version_reuse


QUIRK = "quirks/demo/quirk.py"
BLOB = b"print(1)\n"


def catalog():
    """Return a catalog small enough for the version lock and not for schema validation."""
    return {
        "schema_version": 1,
        "devices": [{"id": "demo"}],
        "blueprints": {},
        "dashboard": {},
        "quirks": {"demo": {"version": "1.0.0", "download_url": "https://pages.example/" + QUIRK}},
    }


class VersionLockTests(TestCase):
    """The recorded production digest refuses changed bytes at the same version."""

    def test_same_version_with_a_different_hash_is_rejected(self):
        """A version bump is allowed. Reusing the version with new bytes is not."""
        current = current_digests(catalog(), {QUIRK: BLOB})
        self.assertEqual(current["quirks"]["demo"]["sha256"], sha256(BLOB).hexdigest())
        reject_version_reuse({}, current)
        bumped = {"quirks": {"demo": {"version": "1.1.0", "sha256": "0" * 64}}}
        reject_version_reuse(current, bumped)
        changed = {"quirks": {"demo": {"version": "1.0.0", "sha256": "0" * 64}}}
        with self.assertRaisesRegex(ValueError, "different content"):
            reject_version_reuse(current, changed)

    def test_recorded_digest_blocks_without_reading_the_pages_file(self):
        """A different sha256 for the same version stops the snapshot before any file is written."""
        published = catalog()
        recorded = {"quirks": {"demo": {"version": "1.0.0", "sha256": "0" * 64}}}
        with TemporaryDirectory() as directory:
            output = Path(directory) / "catalog.json"
            args = [
                "generate_catalog", "--repository", "owner/repo", "--output", str(output),
                "--published-url", "https://pages.example/catalog.json",
                "--initialize", "--acceptance", "--enforce-version-lock", "--host-on-pages",
            ]

            def download(url, headers=None):
                if url.endswith("/resource-digests.json"):
                    return json.dumps(recorded).encode()
                raise AssertionError(url)

            with patch.object(sys, "argv", args), patch.dict(os.environ, {}, clear=False), patch(
                "generate_catalog.read_baseline", return_value=(published, False),
            ), patch("generate_catalog.build_from_sources", return_value=(published, {QUIRK: BLOB})), patch(
                "generate_catalog.validate_catalog",
            ), patch("generate_catalog.download", download):
                self.assertEqual(main(), 1)
            self.assertFalse(output.exists())

    def test_first_production_snapshot_records_the_digest(self):
        """A missing digest starts the lock and records the sha256 of the new snapshot."""
        with TemporaryDirectory() as directory:
            output = Path(directory) / "catalog.json"
            args = [
                "generate_catalog", "--repository", "owner/repo", "--output", str(output),
                "--published-url", "https://pages.example/catalog.json",
                "--initialize", "--acceptance", "--enforce-version-lock", "--host-on-pages",
            ]

            def download(url, headers=None):
                raise HTTPError(url, 404, "missing", hdrs=None, fp=None)

            with patch.object(sys, "argv", args), patch(
                "generate_catalog.read_baseline", return_value=({}, False),
            ), patch("generate_catalog.build_from_sources", return_value=(catalog(), {QUIRK: BLOB})), patch(
                "generate_catalog.validate_catalog",
            ), patch("generate_catalog.download", download):
                self.assertEqual(main(), 0)
            self.assertEqual((output.parent / "changed.txt").read_text(encoding="ascii"), "true\n")
            digest = json.loads((output.parent / "resource-digests.json").read_text(encoding="utf-8"))
            self.assertEqual(digest["quirks"]["demo"]["sha256"], sha256(BLOB).hexdigest())
            self.assertEqual((output.parent / QUIRK).read_bytes(), BLOB)
