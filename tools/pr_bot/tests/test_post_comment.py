"""Find pull requests and artifact links from GitHub API payloads."""

import unittest
from unittest.mock import patch

from tools.pr_bot.github_api import paginate_wrapped
from tools.pr_bot.post_comment import artifact_download_url, find_pull_request


class PostCommentLookupTests(unittest.TestCase):
    """Keep download links and fork pull request lookup working."""

    def test_wrapped_artifact_pages_are_collected(self):
        """List workflow run artifacts returns an object, not a bare array."""
        first = [{"id": index, "name": f"artifact-{index}"} for index in range(100)]
        pages = {
            1: {"total_count": 101, "artifacts": first},
            2: {"total_count": 101, "artifacts": [{"id": 100, "name": "extensions-package"}]},
        }

        def fake_request(method, route, payload=None):
            page = int(route.rsplit("page=", 1)[1])
            return pages[page]

        with patch("tools.pr_bot.github_api.github_request", side_effect=fake_request):
            artifacts = paginate_wrapped("repos/example/hub/actions/runs/1/artifacts", "artifacts")
        self.assertEqual(len(artifacts), 101)
        self.assertEqual(artifacts[-1]["name"], "extensions-package")

    def test_artifact_download_url_reads_the_named_run_artifact(self):
        """The comment link uses the artifact id from the wrapped run listing."""
        payload = {
            "total_count": 2,
            "artifacts": [
                {"id": 7, "name": "dashboard-coverage", "expired": False},
                {"id": 8, "name": "extensions-package", "expired": False},
            ],
        }
        with patch("tools.pr_bot.github_api.github_request", return_value=payload):
            url = artifact_download_url("example/hub", "99", "extensions-package")
        self.assertEqual(url, "https://github.com/example/hub/actions/runs/99/artifacts/8")

    def test_open_pull_list_finds_a_fork_head(self):
        """Fork pull requests are matched from the base repository open pull list."""
        pulls = [
            {
                "number": 4,
                "state": "open",
                "head": {"sha": "a" * 40, "repo": {"full_name": "example/hub"}},
            },
            {
                "number": 9,
                "state": "open",
                "head": {"sha": "b" * 40, "repo": {"full_name": "contributor/hub"}},
            },
        ]
        with patch("tools.pr_bot.post_comment.paginate", return_value=pulls) as listed:
            found = find_pull_request("example/hub", "b" * 40)
            missing = find_pull_request("example/hub", "c" * 40)
        listed.assert_called_with("repos/example/hub/pulls?state=open")
        self.assertEqual(found["number"], 9)
        self.assertIsNone(missing)
