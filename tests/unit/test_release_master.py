"""Exercise tag checks against disposable local Git remotes."""

from contextlib import redirect_stderr, redirect_stdout
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools.package.release_master import git, main, release_plan


class ReleaseMasterTests(unittest.TestCase):
    """Accept a tag only when it already names the current master commit."""

    def setUp(self):
        """Create a bare origin and one repository whose master tip can be tagged."""
        # Windows can drop empty Git config values when earlier tests restore os.environ.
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
        self.base = self.commit("baseline")
        git(self.repo, "push", "origin", "master")

    def commit(self, text):
        """Create one ordinary commit and return its exact object ID."""
        (self.repo / "content.txt").write_text(text, encoding="utf-8")
        git(self.repo, "add", "--", "content.txt")
        git(self.repo, "commit", "-m", text)
        return git(self.repo, "rev-parse", "HEAD").stdout.strip()

    def remote_master(self):
        """Read the bare origin's master tip."""
        return git(self.root, "--git-dir", str(self.remote), "rev-parse", "master").stdout.strip()

    def tag_master(self, name="v1.0.0", annotated=False):
        """Point a stable tag at the current master tip and publish that tag."""
        git(self.repo, "checkout", "master")
        if annotated:
            git(self.repo, "tag", "-a", name, "-m", name)
        else:
            git(self.repo, "tag", name)
        git(self.repo, "push", "origin", f"refs/tags/{name}")
        return self.remote_master()

    def test_plan_reports_the_product_and_leaves_master_unmoved(self):
        """A Hub tag on master is accepted and does not create a new commit."""
        sha = self.tag_master()
        output = self.root / "outputs"
        with redirect_stdout(io.StringIO()):
            result = main(["--repository", str(self.repo), "--tag", "v1.0.0", "--candidate", sha,
                           "--expected-master", sha, "--require-product", "hub",
                           "--github-output", str(output)])
        self.assertEqual(result, 0)
        self.assertEqual(self.remote_master(), sha)
        text = output.read_text(encoding="utf-8")
        self.assertIn(f"candidate={sha}\n", text)
        self.assertIn("product=hub\n", text)
        self.assertIn("version=1.0.0\n", text)

    def test_legacy_tag_cannot_publish(self):
        """A legacy tag does not interfere with the Hub release."""
        sha = self.tag_master("v1.2.3")
        self.tag_master("extensions-v2.0.0")
        hub = release_plan(self.repo, "v1.2.3", sha)
        with self.assertRaisesRegex(ValueError, "stable version"):
            release_plan(self.repo, "extensions-v2.0.0", sha)
        self.assertEqual((hub["product"], hub["version"]), ("hub", "1.2.3"))
        self.assertEqual(self.remote_master(), sha)

    def test_annotated_tag_resolves_to_the_commit(self):
        """Annotated tag objects must not be mistaken for their commit IDs."""
        sha = self.tag_master(annotated=True)
        self.assertEqual(release_plan(self.repo, "v1.0.0", sha)["candidate"], sha)

    def test_push_does_not_move_master(self):
        """The old fast-forward switch is rejected and writes no CI outputs."""
        sha = self.tag_master()
        output = self.root / "outputs"
        with redirect_stderr(io.StringIO()) as log:
            result = main(["--repository", str(self.repo), "--tag", "v1.0.0", "--candidate", sha,
                           "--expected-master", sha, "--push", "--github-output", str(output)])
        self.assertEqual(result, 1)
        self.assertIn("release tags do not move branches", log.getvalue())
        self.assertFalse(output.exists())
        self.assertEqual(self.remote_master(), sha)

    def test_tag_must_be_the_current_master_tip(self):
        """A tag on another branch cannot publish."""
        git(self.repo, "checkout", "-b", "side")
        sha = self.commit("side")
        git(self.repo, "tag", "v1.0.0")
        git(self.repo, "push", "origin", "refs/tags/v1.0.0")
        with self.assertRaisesRegex(ValueError, "current master tip"):
            release_plan(self.repo, "v1.0.0", sha)

    def test_deleted_tag_is_rejected(self):
        """Removing the remote tag keeps the existing release from being refreshed."""
        sha = self.tag_master()
        git(self.repo, "push", "origin", ":refs/tags/v1.0.0")
        with self.assertRaisesRegex(ValueError, "remote tag"):
            release_plan(self.repo, "v1.0.0", sha)

    def test_moved_tag_is_rejected(self):
        """A tag moved onto another commit no longer matches the validated master tip."""
        sha = self.tag_master()
        git(self.repo, "checkout", "-b", "side")
        self.commit("elsewhere")
        git(self.repo, "tag", "--force", "v1.0.0")
        git(self.repo, "push", "--force", "origin", "refs/tags/v1.0.0")
        with self.assertRaisesRegex(ValueError, "remote tag"):
            release_plan(self.repo, "v1.0.0", sha)

    def test_changed_baseline_stops_a_previously_checked_release(self):
        """Require another validation pass when master moves during the release."""
        sha = self.tag_master()
        self.commit("later")
        git(self.repo, "push", "origin", "master")
        with self.assertRaisesRegex(ValueError, "master changed"):
            release_plan(self.repo, "v1.0.0", sha, sha)

    def test_invalid_tag_and_candidate_are_rejected_before_git(self):
        """Only stable semantic versions and full commit SHAs are accepted."""
        for tag in ("v1.0.0-rc.1", "v01.0.0", "v1.0", "latest", "extensions-v1.2", "extensions-v01.0.0"):
            with self.subTest(tag=tag), self.assertRaisesRegex(ValueError, "stable version"):
                release_plan(self.repo, tag, self.base)
        with self.assertRaisesRegex(ValueError, "full commit SHA"):
            release_plan(self.repo, "v1.0.0", "HEAD")

    def test_wrong_product_and_invalid_tag_do_not_write_outputs(self):
        """Failed plans cannot make a later publish job look ready."""
        sha = self.tag_master("extensions-v1.0.0")
        output = self.root / "outputs"
        with redirect_stderr(io.StringIO()) as log:
            result = main(["--repository", str(self.repo), "--tag", "extensions-v1.0.0",
                           "--candidate", sha, "--require-product", "hub", "--github-output", str(output)])
        self.assertEqual(result, 1)
        self.assertIn("Use a stable version tag", log.getvalue())
        self.assertFalse(output.exists())
        with redirect_stderr(io.StringIO()) as log:
            result = main(["--repository", str(self.repo), "--tag", "v1.0.0-rc.1",
                           "--candidate", self.base, "--github-output", str(output)])
        self.assertEqual(result, 1)
        self.assertIn("Use a stable version tag", log.getvalue())
        self.assertFalse(output.exists())
