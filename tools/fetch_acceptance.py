"""Download one accepted master artifact. Never rebuild it inside a tag job."""

import argparse
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from urllib.parse import quote
from zipfile import ZipFile


def choose_artifact(artifacts, runs, name, workflow_path):
    """Pick the newest successful artifact produced by the named workflow."""
    matches = [item for item in artifacts if item.get("name") == name and not item.get("expired")]
    matches.sort(key=lambda item: int(item.get("id") or 0), reverse=True)
    for item in matches:
        run_id = (item.get("workflow_run") or {}).get("id")
        run = runs.get(run_id) or {}
        if run.get("conclusion") == "success" and run.get("path") == workflow_path:
            return item
    raise ValueError(
        f"this commit has no accepted {name} artifact; rebuild it on master before publishing"
    )


def require_acceptance(directory, sha, product):
    """Reject an artifact that was built for a different commit or product."""
    path = Path(directory) / "acceptance.json"
    if not path.is_file():
        raise ValueError("accepted artifact is missing acceptance.json")
    document = json.loads(path.read_text(encoding="utf-8"))
    if document.get("sha") != sha or document.get("product") != product:
        raise ValueError("acceptance record does not match this release")
    return document


def safe_extract(raw, dest):
    """Extract an Actions artifact without letting a path escape the destination."""
    root = Path(dest).resolve()
    root.mkdir(parents=True, exist_ok=True)
    with ZipFile(io.BytesIO(raw)) as archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            relative = Path(info.filename)
            if relative.is_absolute() or ".." in relative.parts:
                raise ValueError(f"unsafe artifact path: {info.filename}")
            target = (root / relative).resolve()
            if root != target and root not in target.parents:
                raise ValueError(f"unsafe artifact path: {info.filename}")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.read(info))


def gh_json(repository_route):
    """Read one GitHub API JSON object with the Actions token."""
    result = subprocess.run(["gh", "api", repository_route], check=True,
                            capture_output=True, timeout=120)
    return json.loads(result.stdout.decode("utf-8"))


def list_artifacts(repository, name):
    """Page the artifact list until the named acceptance record is exhausted."""
    items = []
    encoded = quote(name, safe="")
    for page in range(1, 21):
        payload = gh_json(f"repos/{repository}/actions/artifacts?name={encoded}&per_page=100&page={page}")
        batch = payload.get("artifacts") or []
        items.extend(batch)
        if len(batch) < 100:
            break
    return items


def download_artifact(repository, artifact_id, dest):
    """Download one artifact zip and extract it under dest."""
    result = subprocess.run(
        ["gh", "api", f"repos/{repository}/actions/artifacts/{artifact_id}/zip"],
        check=True, capture_output=True, timeout=120,
    )
    safe_extract(result.stdout, dest)


def main(argv=None):
    """Fetch the artifact whose name embeds the accepted commit."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--dest", type=Path, required=True)
    parser.add_argument("--workflow", required=True)
    parser.add_argument("--product", choices=("hub", "extensions"), required=True)
    parser.add_argument("--repository")
    args = parser.parse_args(argv)
    repository = args.repository or os.environ.get("GITHUB_REPOSITORY", "")
    if not repository:
        parser.error("--repository or GITHUB_REPOSITORY is required")
    try:
        artifacts = list_artifacts(repository, args.name)
        runs = {}
        for item in artifacts:
            run_id = (item.get("workflow_run") or {}).get("id")
            if run_id and run_id not in runs:
                runs[run_id] = gh_json(f"repos/{repository}/actions/runs/{run_id}")
        chosen = choose_artifact(artifacts, runs, args.name, args.workflow)
        download_artifact(repository, chosen["id"], args.dest)
        require_acceptance(args.dest, args.sha, args.product)
        return 0
    except (ValueError, subprocess.CalledProcessError, subprocess.TimeoutExpired,
            OSError, json.JSONDecodeError) as error:
        print(f"Release stopped: {error}", file=sys.stderr)
        if isinstance(error, subprocess.CalledProcessError) and error.stderr:
            sys.stderr.buffer.write(error.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
