"""Select an accepted artifact without contacting GitHub."""

import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from tools.require_master_ci import require_master_ci
from tools.fetch_acceptance import choose_artifact, require_acceptance, safe_extract


class FetchAcceptanceTests(unittest.TestCase):
    """A tag publish can use only a successful artifact for that commit and product."""

    @patch("tools.require_master_ci.gh_json")
    def test_manual_rebuild_requires_latest_master_ci(self, api):
        """Reject stale successes, wrong sources and missing checks for either product."""
        repo, sha = "owner/project", "a" * 40
        good = dict(id=10, run_number=1, event="push", path=".github/workflows/ci.yml",
                    head_repository={"full_name": repo}, head_branch="master", head_sha=sha,
                    status="completed", conclusion="success")
        for event in ("push", "workflow_dispatch"):
            api.return_value = {"workflow_runs": [dict(good, event=event)]}
            self.assertEqual(require_master_ci(repo, sha), 10)
        api.assert_called_with(f"repos/{repo}/actions/workflows/ci.yml/runs?branch=master&head_sha={sha}&per_page=100")
        for runs in ([], [dict(good, head_sha="b" * 40)], [dict(good, event="pull_request")],
                     [dict(good, head_repository={"full_name": "fork/project"})],
                     [dict(good, head_branch="topic")], [dict(good, path=".github/workflows/release-hub.yml")],
                     [good, dict(good, run_number=2, conclusion="failure")],
                     [dict(good, run_number=2, status="in_progress", conclusion=None), good]):
            with self.subTest(runs=runs), self.assertRaises(ValueError):
                api.return_value = {"workflow_runs": runs}
                require_master_ci(repo, sha)

    def test_choose_artifact_skips_expired_and_failed_runs(self):
        """The newest successful run of the expected workflow wins."""
        artifacts = [
            {"id": 1, "name": "hub-package-abc", "expired": True, "workflow_run": {"id": 10}},
            {"id": 2, "name": "hub-package-abc", "expired": False, "workflow_run": {"id": 11}},
            {"id": 3, "name": "hub-package-abc", "expired": False, "workflow_run": {"id": 12}},
            {"id": 4, "name": "other", "expired": False, "workflow_run": {"id": 13}},
        ]
        runs = {
            11: {"conclusion": "failure", "path": ".github/workflows/accept-hub.yml"},
            12: {"conclusion": "success", "path": ".github/workflows/accept-hub.yml"},
            13: {"conclusion": "success", "path": ".github/workflows/accept-hub.yml"},
        }
        chosen = choose_artifact(artifacts, runs, "hub-package-abc", ".github/workflows/accept-hub.yml")
        self.assertEqual(chosen["id"], 3)
        with self.assertRaisesRegex(ValueError, "no accepted"):
            choose_artifact(artifacts, runs, "missing", ".github/workflows/accept-hub.yml")

    def test_acceptance_record_must_match_the_tag(self):
        """An artifact built for another commit or product is not reusable."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "acceptance.json").write_text(
                json.dumps({"product": "hub", "sha": "a" * 40, "version": "1.2.3"}) + "\n",
                encoding="utf-8",
            )
            self.assertEqual(require_acceptance(root, "a" * 40, "hub")["version"], "1.2.3")
            with self.assertRaisesRegex(ValueError, "does not match"):
                require_acceptance(root, "b" * 40, "hub")
            with self.assertRaisesRegex(ValueError, "does not match"):
                require_acceptance(root, "a" * 40, "extensions")

    def test_extract_rejects_paths_that_leave_the_destination(self):
        """Artifact members stay inside the directory the tag job asked for."""
        buffer = io.BytesIO()
        with ZipFile(buffer, "w") as archive:
            archive.writestr("acceptance.json", b"{}\n")
            archive.writestr("../outside.txt", b"nope")
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, "unsafe artifact path"):
                safe_extract(buffer.getvalue(), Path(directory))
        buffer = io.BytesIO()
        with ZipFile(buffer, "w") as archive:
            archive.writestr("acceptance.json", b"{}\n")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            safe_extract(buffer.getvalue(), root)
            self.assertEqual((root / "acceptance.json").read_bytes(), b"{}\n")
