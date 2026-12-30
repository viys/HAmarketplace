"""Find the pull request for a completed CI run and update the review comment."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys

from tools.pr_bot.github_api import github_request, paginate, paginate_wrapped
from tools.pr_bot.render_comment import MARKER, first_existing, load_json, load_text, render_comment


def find_pull_request(repo: str, head_sha: str) -> dict | None:
    """Locate the open pull request whose head is the CI commit, including fork heads."""
    # commits/{sha}/pulls misses fork heads; the open pull list includes them.
    pulls = paginate(f"repos/{repo}/pulls?state=open")
    matches = [
        item for item in pulls
        if isinstance(item, dict) and item.get("head", {}).get("sha") == head_sha
    ]
    return matches[0] if matches else None


def artifact_download_url(repo: str, run_id: str, name: str) -> str | None:
    """Return the GitHub artifact page for one named artifact from this CI run."""
    artifacts = paginate_wrapped(f"repos/{repo}/actions/runs/{run_id}/artifacts", "artifacts")
    match = next((item for item in artifacts if item.get("name") == name and not item.get("expired")), None)
    if not match:
        return None
    return f"https://github.com/{repo}/actions/runs/{run_id}/artifacts/{match['id']}"


def upsert_comment(repo: str, number: int, body: str) -> None:
    """Create or replace the single bot comment identified by the HTML marker."""
    comments = paginate(f"repos/{repo}/issues/{number}/comments")
    previous = next(
        (
            item for item in comments
            if item.get("user", {}).get("login") == "github-actions[bot]" and MARKER in (item.get("body") or "")
        ),
        None,
    )
    if previous:
        github_request("PATCH", f"repos/{repo}/issues/comments/{previous['id']}", {"body": body})
    else:
        github_request("POST", f"repos/{repo}/issues/{number}/comments", {"body": body})


def main() -> int:
    """Post the review comment only when the pull request still points at this CI head."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts", type=Path, required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--head", required=True)
    args = parser.parse_args()
    repo = os.environ["GITHUB_REPOSITORY"]
    pull = find_pull_request(repo, args.head)
    if pull is None:
        print("No open pull request matches this CI head.")
        return 0
    current = github_request("GET", f"repos/{repo}/pulls/{pull['number']}")
    if not isinstance(current, dict) or current.get("state") != "open" or current.get("head", {}).get("sha") != args.head:
        print("Skipping a closed pull request or an outdated commit.")
        return 0
    package = load_json(args.artifacts / "package.json") or load_json(
        args.artifacts / "extensions-package" / "package.json"
    )
    blueprint_json = first_existing(
        args.artifacts / "blueprint-coverage" / "coverage.json",
        args.artifacts / "coverage.json",
    )
    dashboard_json = first_existing(args.artifacts / "dashboard-coverage" / "coverage.json")
    blueprint_md = first_existing(
        args.artifacts / "blueprint-coverage" / "summary.md",
        args.artifacts / "summary.md",
    )
    dashboard_md = first_existing(args.artifacts / "dashboard-coverage" / "summary.md")
    body = render_comment(
        head=args.head,
        run_url=f"https://github.com/{repo}/actions/runs/{args.run_id}",
        blueprint=load_json(blueprint_json) if blueprint_json else None,
        dashboard=load_json(dashboard_json) if dashboard_json else None,
        blueprint_summary=load_text(blueprint_md) if blueprint_md else None,
        dashboard_summary=load_text(dashboard_md) if dashboard_md else None,
        package=package,
        package_url=artifact_download_url(repo, args.run_id, "extensions-package")
        if package and package.get("packaged") else None,
        blueprint_url=artifact_download_url(repo, args.run_id, "blueprint-coverage"),
        dashboard_url=artifact_download_url(repo, args.run_id, "dashboard-coverage"),
    )
    upsert_comment(repo, int(pull["number"]), body)
    print(f"Updated review comment on pull request #{pull['number']}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
