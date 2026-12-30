"""Render a maintainer comment from fictional CI artifacts."""

import unittest

from tools.pr_bot.render_comment import MARKER, render_comment


class RenderCommentTests(unittest.TestCase):
    """Keep the comment limited to the package link and coverage reports."""

    def test_comment_includes_package_link_and_coverage_reports(self):
        """A packaged pull request keeps the timestamped ZIP name and both coverage reports."""
        body = render_comment(
            head="a" * 40,
            run_url="https://github.com/example/hub/actions/runs/1",
            blueprint={
                "tests_passed": True,
                "tests_run": 4,
                "coverage_passed": True,
                "gates": [{"name": "overall_actions", "covered": 9, "total": 10, "percentage": 90.0, "passed": True}],
            },
            dashboard={
                "coverage_passed": False,
                "gates": [{"name": "changed_lines", "total": 0, "percentage": None, "passed": True}],
            },
            blueprint_summary="# Simulated blueprint coverage\n\n| Gate | Result |\n| --- | --- |\n",
            dashboard_summary="# Dashboard JS coverage\n",
            package={
                "packaged": True,
                "reason": "package_all",
                "filename": "sonoff-extensions-local-20261229T100700Z.zip",
                "sha256": "abc",
            },
            package_url="https://github.com/example/hub/actions/runs/1/artifacts/2",
            blueprint_url="https://github.com/example/hub/actions/runs/1/artifacts/3",
            dashboard_url="https://github.com/example/hub/actions/runs/1/artifacts/4",
        )
        self.assertTrue(body.startswith(MARKER))
        self.assertIn("sonoff-extensions-local-20261229T100700Z.zip", body)
        self.assertIn("overall_actions: 9/10 90.0% PASS", body)
        self.assertIn("changed_lines: N/A", body)
        self.assertIn("# Simulated blueprint coverage", body)
        self.assertIn("# Dashboard JS coverage", body)
        self.assertNotIn("Conventions", body)
        self.assertNotIn("### CI", body)

    def test_comment_rejects_an_unsafe_package_filename(self):
        """A crafted artifact filename cannot become the download link text."""
        body = render_comment(
            head="c" * 40,
            run_url="https://github.com/example/hub/actions/runs/3",
            blueprint=None,
            dashboard=None,
            blueprint_summary=None,
            dashboard_summary=None,
            package={
                "packaged": True,
                "reason": "package_all",
                "filename": "evil](https://example.invalid)",
                "sha256": "abc",
            },
            package_url="https://github.com/example/hub/actions/runs/3/artifacts/5",
            blueprint_url=None,
            dashboard_url=None,
        )
        self.assertIn("[extensions ZIP]", body)
        self.assertNotIn("evil](https://example.invalid)", body)

    def test_skipped_package_explains_the_strict_scope(self):
        """A mixed diff after the switch is off does not invent a download link."""
        body = render_comment(
            head="b" * 40,
            run_url="https://github.com/example/hub/actions/runs/2",
            blueprint=None,
            dashboard=None,
            blueprint_summary=None,
            dashboard_summary=None,
            package={"packaged": False, "reason": "mixed"},
            package_url=None,
            blueprint_url=None,
            dashboard_url=None,
        )
        self.assertIn("changes extensions/ and other paths", body)
        self.assertNotIn("Download:", body)
        self.assertIn("Coverage report unavailable.", body)
