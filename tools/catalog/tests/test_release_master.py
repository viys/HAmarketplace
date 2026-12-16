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
    """The Extensions wrapper uses the same master-tip rule as Hub."""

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
        """extensions-vX.Y.Z is accepted only as a label for the current master commit."""
        git(self.repo, "tag", "extensions-v1.4.0")
        git(self.repo, "push", "origin", "refs/tags/extensions-v1.4.0")
        output = self.root / "outputs"
        with redirect_stderr(io.StringIO()):
            refused = main(["--repository", str(self.repo), "--tag", "extensions-v1.4.0",
                            "--candidate", self.base, "--push", "--github-output", str(output)])
        self.assertEqual(refused, 1)
        self.assertFalse(output.exists())
        plan = release_plan(self.repo, "extensions-v1.4.0", self.base)
        self.assertEqual(plan["product"], "extensions")
        self.assertEqual(plan["version"], "1.4.0")
        self.assertEqual(
            git(self.root, "--git-dir", str(self.remote), "rev-parse", "master").stdout.strip(),
            self.base,
        )

    def test_tag_outside_master_is_rejected(self):
        """An Extensions tag on a side commit cannot publish the production site."""
        git(self.repo, "checkout", "-b", "side")
        (self.repo / "content.txt").write_text("side", encoding="utf-8")
        git(self.repo, "add", "--", "content.txt")
        git(self.repo, "commit", "-m", "side")
        sha = git(self.repo, "rev-parse", "HEAD").stdout.strip()
        git(self.repo, "tag", "extensions-v1.4.0")
        git(self.repo, "push", "origin", "refs/tags/extensions-v1.4.0")
        with self.assertRaisesRegex(ValueError, "current master tip"):
            release_plan(self.repo, "extensions-v1.4.0", sha)
