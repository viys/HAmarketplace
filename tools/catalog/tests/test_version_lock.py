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


QUIRK = "quirks/demo/1.0.0/quirk.py"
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
    """The production digest and the live Quirk path both refuse changed bytes."""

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

    def test_live_quirk_bytes_block_the_snapshot(self):
        """Pages that already serve a Quirk path cannot have those bytes replaced."""
        with TemporaryDirectory() as directory:
            output = Path(directory) / "catalog.json"
            args = [
                "generate_catalog", "--repository", "owner/repo", "--output", str(output),
                "--published-url", "https://pages.example/catalog.json",
                "--initialize", "--acceptance", "--enforce-version-lock",
            ]

            def download(url, headers=None):
                if url.endswith("/resource-digests.json"):
                    raise HTTPError(url, 404, "missing", hdrs=None, fp=None)
                if url.endswith("/quirk.py"):
                    return b"already-published"
                raise HTTPError(url, 404, "missing", hdrs=None, fp=None)

            with patch.object(sys, "argv", args), patch.dict(os.environ, {}, clear=False), patch(
                "generate_catalog.read_baseline", return_value=({}, False),
            ), patch("generate_catalog.build_from_sources", return_value=(catalog(), {QUIRK: BLOB})), patch(
                "generate_catalog.validate_catalog",
            ), patch("generate_catalog.download", download):
                self.assertEqual(main(), 1)
            self.assertFalse(output.exists())

    def test_first_production_snapshot_records_the_digest(self):
        """A 404 digest and a 404 Quirk path start the lock instead of blocking it."""
        with TemporaryDirectory() as directory:
            output = Path(directory) / "catalog.json"
            args = [
                "generate_catalog", "--repository", "owner/repo", "--output", str(output),
                "--published-url", "https://pages.example/catalog.json",
                "--initialize", "--acceptance", "--enforce-version-lock",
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
