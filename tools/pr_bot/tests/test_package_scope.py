"""Decide Local ZIP packaging from the pull request diff and switch."""

from pathlib import Path
import os
import tempfile
import unittest

from tools.pr_bot.package_scope import decide_package, package_all_enabled
from tools.pr_bot.tests.support import commit, init_repo, write
from tools.pr_bot.gitutil import changed_files


class PackageScopeTests(unittest.TestCase):
    """Keep packaging on for mixed diffs until the switch is turned off."""

    def test_switch_defaults_off_and_accepts_explicit_values(self):
        """The switch stays off unless the workflow enables it."""
        self.assertTrue(package_all_enabled("true"))
        self.assertFalse(package_all_enabled("false"))
        self.assertFalse(package_all_enabled("off"))
        previous = os.environ.pop("PR_PACKAGE_ALL", None)
        try:
            self.assertFalse(package_all_enabled())
        finally:
            if previous is not None:
                os.environ["PR_PACKAGE_ALL"] = previous

    def test_package_all_packages_any_diff(self):
        """An enabled switch packages Hub, docs, and extensions changes."""
        self.assertTrue(decide_package(["docs/development.md"], package_all=True)["package"])
        self.assertTrue(decide_package(["extensions/devices/demo.yaml", "README.md"], package_all=True)["package"])

    def test_strict_mode_requires_an_extensions_only_diff(self):
        """After the switch is off, mixed or non-extensions diffs skip packaging."""
        self.assertEqual(
            decide_package(["extensions/devices/demo.yaml"], package_all=False),
            {
                "package": True,
                "reason": "extensions_only",
                "changed_files": ["extensions/devices/demo.yaml"],
            },
        )
        self.assertEqual(decide_package(["README.md"], package_all=False)["reason"], "no_extensions")
        self.assertEqual(
            decide_package(["extensions/devices/demo.yaml", "docs/development.md"], package_all=False)["reason"],
            "mixed",
        )

    def test_changed_files_reads_the_fixture_diff(self):
        """The Git helper reports the paths that the package decision consumes."""
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        repo = init_repo(Path(temporary.name))
        write(repo, "README.md", "base\n")
        base = commit(repo, "chore: baseline")
        write(repo, "extensions/devices/demo.yaml", "model: TEST-A\n")
        head = commit(repo, "feat: add demo device")
        self.assertEqual(changed_files(repo, base, head), ["extensions/devices/demo.yaml"])
