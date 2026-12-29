"""Exercise managed Blueprint paths and no-clobber file writes on a disposable filesystem."""

from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from custom_components.sonoff_device_hub.blueprints.blueprint_target import BlueprintTarget, TargetError


class BlueprintTargetTests(unittest.TestCase):
    """Keep foreign files and paths outside the Blueprint transaction."""

    def test_round_trip(self) -> None:
        """Install, compare, update and remove the same fixed target."""
        with TemporaryDirectory() as scratch:
            target = BlueprintTarget(Path(scratch), "test_sonoff_c2_synthetic")
            self.assertIsNone(target.read())
            target.write(b"v1", expected_sha256=None)
            self.assertEqual(target.read(), b"v1")
            with self.assertRaisesRegex(TargetError, "^ownership_conflict$"):
                target.write(b"unowned install", expected_sha256=None)
            with self.assertRaisesRegex(TargetError, "^plan_changed$"):
                target.write(b"stale update", expected_sha256="0" * 64)
            target.write(b"v2", expected_sha256=sha256(b"v1").hexdigest())
            self.assertEqual(target.read(), b"v2")
            with self.assertRaisesRegex(TargetError, "^plan_changed$"):
                target.write(None, expected_sha256=sha256(b"v1").hexdigest())
            target.write(None, expected_sha256=sha256(b"v2").hexdigest())
            self.assertIsNone(target.read())
            folder = Path(scratch) / "blueprints" / "automation" / "sonoff_device_hub"
            self.assertEqual(list(folder.iterdir()), [])

    def test_reject_links_and_arbitrary_paths(self) -> None:
        """Never read or change a path through a symlink, or an arbitrary ID."""
        with TemporaryDirectory() as scratch:
            root = Path(scratch)
            external = root / "outside"
            external.mkdir()
            with self.assertRaisesRegex(TargetError, "^invalid_request$"):
                BlueprintTarget(root, "../outside")
            target = BlueprintTarget(root, "test_sonoff_c2_synthetic")
            (root / "blueprints").symlink_to(external, target_is_directory=True)
            with self.assertRaisesRegex(TargetError, "^target_unavailable$"):
                target.write(b"no", expected_sha256=None)
            self.assertEqual(list(external.iterdir()), [])
            (root / "blueprints").unlink()
            folder = root / "blueprints" / "automation" / "sonoff_device_hub"
            folder.mkdir(parents=True)
            foreign = external / "user.yaml"
            foreign.write_bytes(b"user")
            (folder / target.filename).symlink_to(foreign)
            with self.assertRaisesRegex(TargetError, "^target_unavailable$"):
                target.read()
            with self.assertRaisesRegex(TargetError, "^target_unavailable$"):
                target.write(b"no", expected_sha256=sha256(b"user").hexdigest())
            self.assertEqual(foreign.read_bytes(), b"user")


if __name__ == "__main__":
    unittest.main(verbosity=2)
