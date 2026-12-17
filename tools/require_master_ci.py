"""Require the latest master CI for a manual rebuild to have succeeded."""

import os
import re
import sys

from tools.fetch_acceptance import gh_json


def require_master_ci(repository: str, sha: str) -> int:
    """Only accept a completed master CI run from this repository at the exact SHA."""
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("Expected a full commit SHA")
    payload = gh_json(
        f"repos/{repository}/actions/workflows/ci.yml/runs?branch=master&head_sha={sha}&per_page=100"
    )
    # Do not filter by success in the API. An older green run cannot mask a newer failure.
    runs = [
        run for run in payload["workflow_runs"]
        if run.get("event") in {"push", "workflow_dispatch"}
        and run.get("head_branch") == "master" and run.get("head_sha") == sha
        and run.get("path") == ".github/workflows/ci.yml"
        and (run.get("head_repository") or {}).get("full_name") == repository
    ]
    latest = max(runs, key=lambda run: run["run_number"], default=None)
    if not latest or latest.get("status") != "completed" or latest.get("conclusion") != "success":
        raise ValueError(f"Run CI successfully on master at {sha} before rebuilding")
    return latest["id"]


if __name__ == "__main__":
    try:
        run_id = require_master_ci(os.environ["GITHUB_REPOSITORY"], sys.argv[1])
    except ValueError as error:
        sys.exit(str(error))
    print(f"Verified master CI run {run_id}")
