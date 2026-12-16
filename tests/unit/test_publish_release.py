"""Decide how a Hub tag may touch a GitHub Release without calling GitHub."""

from hashlib import sha256
from pathlib import Path
import tempfile
import unittest

from tools.package.publish_release import check_sums, publication_plan


class PublishReleaseTests(unittest.TestCase):
    """Public release assets stay in place. Drafts can be replaced. Missing releases are created."""

    def test_publication_plan_refuses_to_replace_public_bytes(self):
        """A second attempt publishes nothing when the public files already match."""
        local = {"sonoff_device_hub.zip": "a" * 64, "SHA256SUMS.txt": "b" * 64}
        self.assertEqual(publication_plan(exists=False, draft=False, local=local, remote=None), "create-draft")
        self.assertEqual(publication_plan(exists=True, draft=True, local=local, remote=None), "replace-draft")
        self.assertEqual(
            publication_plan(exists=True, draft=False, local=local, remote=dict(local)),
            "already-published",
        )
        with self.assertRaisesRegex(ValueError, "published release assets"):
            publication_plan(exists=True, draft=False, local=local, remote={"sonoff_device_hub.zip": "c" * 64,
                                                                            "SHA256SUMS.txt": "b" * 64})

    def test_checksum_file_must_describe_the_zip(self):
        """The accepted ZIP and SHA256SUMS.txt have to agree before any release API call."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            payload = b"zip-bytes"
            (root / "sonoff_device_hub.zip").write_bytes(payload)
            digest = sha256(payload).hexdigest()
            (root / "SHA256SUMS.txt").write_text(f"{digest}  sonoff_device_hub.zip\n", encoding="ascii")
            check_sums(root)
            (root / "SHA256SUMS.txt").write_text(f"{'0' * 64}  sonoff_device_hub.zip\n", encoding="ascii")
            with self.assertRaisesRegex(ValueError, "does not match"):
                check_sums(root)
