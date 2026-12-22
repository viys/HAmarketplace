"""Exercise the Extensions release wrapper against a disposable local remote."""

from contextlib import redirect_stderr
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools.release_master import git, main, release_plan


class ExtensionsReleaseTests(unittest.TestCase):
    """Only Hub tags may use the shared release wrapper."""

    def setUp(self):
        """Create a bare origin and one repository whose master tip can be tagged."""
        self.enterContext(patch.dict(os.environ, {"GIT_CONFIG_COUNT": "0"}))
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.remote = self.root / "origin.git"
        self.repo = self.root / "work"
        git(self.root, "init", "--bare", str(self.remote))
        git(self.root, "clone", str(self.remote), str(self.repo))
        git(self.repo, "config", "user.name", "Release Test")
        git(self.repo, "config", "user.email", "release@example.invalid")
        git(self.repo, "checkout", "-b", "master")
        (self.repo / "content.txt").write_text("baseline", encoding="utf-8")
        git(self.repo, "add", "--", "content.txt")
        git(self.repo, "commit", "-m", "baseline")
        git(self.repo, "push", "origin", "master")
        self.base = git(self.repo, "rev-parse", "HEAD").stdout.strip()

    def test_extensions_tag_on_master_does_not_move_the_branch(self):
        """Even a valid master commit cannot publish via a retired tag."""
        git(self.repo, "tag", "extensions-v1.4.0")
        git(self.repo, "push", "origin", "refs/tags/extensions-v1.4.0")
        output = self.root / "outputs"
        with redirect_stderr(io.StringIO()) as log:
            refused = main(["--repository", str(self.repo), "--tag", "extensions-v1.4.0",
                            "--candidate", self.base, "--github-output", str(output)])
        self.assertEqual(refused, 1)
        self.assertIn("Use a stable version tag", log.getvalue())
        self.assertFalse(output.exists())
        with self.assertRaisesRegex(ValueError, "stable version"):
            release_plan(self.repo, "extensions-v1.4.0", self.base)
        self.assertEqual(
            git(self.root, "--git-dir", str(self.remote), "rev-parse", "master").stdout.strip(),
            self.base,
        )

    def test_tag_outside_master_is_rejected(self):
        """A valid Hub tag on a side commit must fail the master-tip check."""
        git(self.repo, "checkout", "-b", "side")
        (self.repo / "content.txt").write_text("side", encoding="utf-8")
        git(self.repo, "add", "--", "content.txt")
        git(self.repo, "commit", "-m", "side")
        sha = git(self.repo, "rev-parse", "HEAD").stdout.strip()
        git(self.repo, "tag", "v1.4.0")
        git(self.repo, "push", "origin", "refs/tags/v1.4.0")
        with self.assertRaisesRegex(ValueError, "current master tip"):
            release_plan(self.repo, "v1.4.0", sha)
