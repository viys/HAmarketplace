"""Generate the GitLab child pipeline from the files changed by a push or MR."""

import os
from pathlib import Path
import subprocess


def generate(repo, env):
    """Select the full suite unless a nonempty diff is confined to extensions/."""
    head = env["CI_COMMIT_SHA"]
    base = env.get("CI_COMMIT_BEFORE_SHA")
    if env["CI_PIPELINE_SOURCE"] == "merge_request_event":
        base = env.get("CI_MERGE_REQUEST_DIFF_BASE_SHA")
    elif base == "0" * 40 and env["CI_COMMIT_BRANCH"] != "master":
        # The first branch push has no previous tip. Compare from the fork point.
        fetch = subprocess.run(["git", "fetch", "--no-tags", "origin", "refs/heads/master"], cwd=repo)
        base = None
        if fetch.returncode == 0:
            fork = subprocess.run(["git", "merge-base", "FETCH_HEAD", head], cwd=repo,
                                  capture_output=True, text=True)
            if fork.returncode == 0:
                base = fork.stdout.strip()

    paths = []
    if base and base != "0" * 40:
        # Count both sides of renames and keep filenames as raw, NUL-separated bytes.
        diff = subprocess.run(["git", "diff", "--name-only", "--no-renames", "-z", base, head, "--"],
                              cwd=repo, stdout=subprocess.PIPE)
        if diff.returncode == 0:
            paths = diff.stdout.split(b"\0")[:-1]
        else:
            base = None
    else:
        base = None

    config = Path(__file__).resolve().parents[2] / ".gitlab"
    pipeline = f'variables:\n  BASE_SHA: "{base or ""}"\n'
    pipeline += (config / "extensions.yml").read_text(encoding="utf-8")
    if paths and all(path.startswith(b"extensions/") for path in paths):
        print("Extensions only")
    else:
        print("Full suite")
        pipeline += "\n" + (config / "hub.yml").read_text(encoding="utf-8")
    return pipeline


if __name__ == "__main__":
    Path("test-pipeline.yml").write_text(generate(Path.cwd(), os.environ), encoding="utf-8")
