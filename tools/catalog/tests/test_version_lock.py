"""Reject a production publish that reuses a version with different bytes."""

import json
from hashlib import sha256
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tools.catalog.tests.diagnostics import CatalogTestCase

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from generate_catalog import current_digests, main, reject_version_reuse


QUIRK = "quirks/demo/quirk.py"
BLOB = b"print(1)\n"


def catalog():
    """Return a valid production baseline with one pinned Quirk."""
    return {
        "schema_version": 1,
        "devices": [{
            "id": "demo", "manufacturer": "SONOFF", "model": ["DEMO"],
            "match_rules": [{"id": "demo-zha", "integration": "zha",
                             "predicates": {"manufacturer": "SONOFF", "model": "DEMO"}}],
            "blueprints": {}, "quirks": ["demo"],
        }],
        "blueprints": {},
        "dashboard": {},
        "quirks": {"demo": {"version": "1.0.0", "download_url": "https://pages.example/" + QUIRK}},
    }


class VersionLockTests(CatalogTestCase):
    """The recorded production digest refuses changed bytes at the same version."""

    def test_same_version_with_a_different_hash_is_rejected(self):
        """A version bump is allowed. Reusing the version with new bytes is not."""
        current = current_digests(catalog(), {QUIRK: BLOB}, "https://pages.example")
        self.assertEqual(current["quirks"]["demo"]["sha256"], sha256(BLOB).hexdigest())
        reject_version_reuse({}, current)
        bumped = {"quirks": {"demo": {"version": "1.1.0", "sha256": "0" * 64}}}
        reject_version_reuse(current, bumped)
        changed = {"quirks": {"demo": {"version": "1.0.0", "sha256": "0" * 64}}}
        with self.assertRaisesRegex(ValueError, "different content"):
            reject_version_reuse(current, changed)

    def test_tampered_baseline_blocks_before_staging(self):
        """A different sha256 for the same version stops the snapshot before any file is written."""
        published = catalog()
        # Keep every group intact so only the recorded hash differs.
        recorded = current_digests(published, {QUIRK: BLOB}, "https://pages.example")
        recorded["quirks"]["demo"]["sha256"] = "0" * 64
        with TemporaryDirectory() as directory:
            output = Path(directory) / "catalog.json"
            args = [
                "generate_catalog", "--repository", "owner/repo", "--output", str(output),
                "--published-url", "https://pages.example/catalog.json",
                "--initialize", "--acceptance", "--enforce-version-lock", "--host-on-pages",
            ]

            files = {"catalog.json": json.dumps(published).encode(), QUIRK: BLOB,
                     "resource-digests.json": json.dumps(recorded).encode()}
            with patch.object(sys, "argv", args), patch("generate_catalog.preserve_prefix", return_value=files), patch(
                "generate_catalog.build_from_sources",
            ) as build:
                self.assert_cli_error("production baseline digest mismatch", main)
                build.assert_not_called()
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

            with patch.object(sys, "argv", args), patch(
                "generate_catalog.preserve_prefix", return_value=None,
            ), patch("generate_catalog.build_from_sources", return_value=(catalog(), {QUIRK: BLOB})):
                args.remove("--initialize")
                self.assert_cli_error("production baseline missing, explicit initialization required", main)
                args.append("--initialize")
                self.assertEqual(main(), 0)
            self.assertEqual((output.parent / "changed.txt").read_text(encoding="ascii"), "true\n")
            digest = json.loads((output.parent / "resource-digests.json").read_text(encoding="utf-8"))
            self.assertEqual(digest["quirks"]["demo"]["sha256"], sha256(BLOB).hexdigest())
            self.assertEqual((output.parent / QUIRK).read_bytes(), BLOB)
