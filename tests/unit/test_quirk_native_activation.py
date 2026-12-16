"""Exercise the actual pinned ZHA loader with a locally authored inert quirk."""

from hashlib import sha256
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from zha.quirks import DEVICE_REGISTRY, QUIRK_REGISTRY_ENTRY_ATTR
from zhaquirks import setup
from zigpy.device import ZigbeeDevice
from zigpy.types import EUI64, NWK

from custom_components.sonoff_device_hub.quirks.quirk_file import QuirkFile
from custom_components.sonoff_device_hub.quirks.quirk_preflight import QuirkPreflightError, QuirkTarget, verify_reviewed_quirk


MANUFACTURER = "SONOFF"
MODEL = "HUB-C3-TEST-QUIRK"


class NativeActivationTests(unittest.IsolatedAsyncioTestCase):
    """Require actual registration, native purge and version identity at load time."""

    def test_foreign_source_is_preserved(self):
        """An existing or modified file at the managed name is never overwritten."""
        with TemporaryDirectory() as scratch:
            directory = Path(scratch)
            content = b"# inert\n"
            artifact = QuirkFile(
                directory, "test-sonoff.c3-inert", sha256(content).hexdigest(), version="1.0.0",
            )
            artifact.path.write_bytes(b"# foreign owner\n")
            with self.assertRaisesRegex(QuirkPreflightError, "^ownership_conflict$"):
                artifact.publish(content)
            with self.assertRaisesRegex(QuirkPreflightError, "^ownership_conflict$"):
                artifact.retire()
            self.assertEqual(artifact.path.read_bytes(), b"# foreign owner\n")

    async def test_native_replaces_and_purges(self):
        """The pinned loader replaces a reviewed fixture and removes its old registry entry."""
        def target():
            """Construct a fresh native device with no radio and one cluster to replace."""
            device = ZigbeeDevice(Mock(), EUI64.convert("00:00:00:00:00:00:00:01"), NWK(0x1234))
            device.model = MODEL
            device.manufacturer = MANUFACTURER
            endpoint = device.add_endpoint(1)
            endpoint.profile_id = 260
            endpoint.device_type = 0
            endpoint.add_input_cluster(0xFC11)
            return device

        identity = QuirkTarget(MANUFACTURER, MODEL, frozenset(), ())
        with TemporaryDirectory() as scratch:
            directory = Path(scratch)
            previous = None
            for release in (1, 2):
                content = f"""HUB_TEST_REVISION = {release}
from zhaquirks.builder import QuirkBuilder
from zhaquirks.clusters import CustomCluster
class FixtureRevision{release}(CustomCluster):
    cluster_id = 0xFC11
    ep_attribute = "hub_c3_test"

QuirkBuilder({MANUFACTURER!r}, {MODEL!r}).replaces(FixtureRevision{release}).add_to_registry()
""".encode()
                digest = sha256(content).hexdigest()
                verify_reviewed_quirk(content, size=len(content), artifact_digest=digest, reviewed_digest=digest, target=identity)
                # Immutable module names avoid stale compiled code with same-size rapid updates.
                artifact = QuirkFile(directory, "test-sonoff.c3-inert", digest, version=f"1.0.{release}")
                if previous is not None:
                    previous.retire()
                artifact.publish(content)
                self.assertEqual(artifact.read(), content)
                setup(str(directory))
                fresh = target()
                registered = DEVICE_REGISTRY.match_entry(fresh)
                self.assertIsNotNone(registered)
                self.assertEqual(Path(registered.source.file), artifact.path)
                self.assertFalse(hasattr(fresh, QUIRK_REGISTRY_ENTRY_ATTR))
                resolved = DEVICE_REGISTRY.resolve(fresh)
                self.assertIs(getattr(resolved, QUIRK_REGISTRY_ENTRY_ATTR), registered)
                self.assertEqual(type(resolved.endpoints[1].in_clusters[0xFC11]).__name__, f"FixtureRevision{release}")
                self.assertEqual(sys.modules[artifact.path.stem].HUB_TEST_REVISION, release)
                previous = artifact
            previous.retire()
            setup(str(directory))
            self.assertFalse(hasattr(DEVICE_REGISTRY.resolve(target()), QUIRK_REGISTRY_ENTRY_ATTR))
