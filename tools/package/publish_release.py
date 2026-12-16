"""Publish the accepted Hub ZIP. A public release is never rebuilt or overwritten."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.release_tag import release_plan


PACKAGE_NAMES = ("sonoff_device_hub.zip", "SHA256SUMS.txt")


def file_hashes(directory):
    """Hash the two release files that must stay byte-for-byte stable."""
    directory = Path(directory)
    hashes = {}
    for name in PACKAGE_NAMES:
        path = directory / name
        if not path.is_file():
            raise ValueError(f"accepted package is missing {name}")
        hashes[name] = sha256(path.read_bytes()).hexdigest()
    return hashes


def check_sums(directory):
    """Require SHA256SUMS.txt to describe the ZIP sitting beside it."""
    directory = Path(directory)
    line = (directory / "SHA256SUMS.txt").read_text(encoding="ascii").strip()
    digest, separator, name = line.partition("  ")
    if separator != "  " or name != "sonoff_device_hub.zip" or len(digest) != 64:
        raise ValueError("SHA256SUMS.txt must name sonoff_device_hub.zip")
    actual = sha256((directory / name).read_bytes()).hexdigest()
    if actual != digest:
        raise ValueError("package digest does not match SHA256SUMS.txt")


def publication_plan(*, exists, draft, local, remote):
    """Decide whether a Hub tag may create, replace a draft, or leave a public release alone."""
    if not exists:
        return "create-draft"
    if draft:
        return "replace-draft"
    if remote != local:
        raise ValueError("refusing to replace published release assets")
    return "already-published"


def _gh(repository, *arguments, check=True):
    """Run gh with the repository pinned and no shell interpolation."""
    return subprocess.run(["gh", *arguments, "--repo", repository], check=check,
                          capture_output=True, timeout=120)


def _release_hashes(repository, tag):
    """Download the current release assets and hash the two package files."""
    with tempfile.TemporaryDirectory() as temporary:
        _gh(repository, "release", "download", tag, "--dir", temporary, "--clobber")
        return file_hashes(temporary)


def _inspect(repository, tag):
    """Return whether a release exists, whether it is still a draft, and its asset hashes."""
    view = _gh(repository, "release", "view", tag, "--json", "isDraft", check=False)
    if view.returncode != 0:
        return False, False, None
    document = json.loads(view.stdout.decode("utf-8"))
    draft = bool(document.get("isDraft"))
    if draft:
        return True, True, None
    try:
        remote = _release_hashes(repository, tag)
    except (OSError, subprocess.CalledProcessError, ValueError) as error:
        raise ValueError("refusing to replace published release assets") from error
    return True, False, remote


def _verify_downloaded(repository, tag, local):
    """Reject the publish when GitHub is not serving the accepted bytes."""
    if _release_hashes(repository, tag) != local:
        raise ValueError("published release assets do not match the accepted package")


def main(argv=None):
    """Attach the accepted ZIP to a draft, then make it public only after the bytes match."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--dir", type=Path, required=True)
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--expected-master", required=True)
    parser.add_argument("--repository-path", type=Path, default=Path.cwd())
    parser.add_argument("--github-repository")
    args = parser.parse_args(argv)
    github_repository = args.github_repository or os.environ.get("GITHUB_REPOSITORY", "")
    if not github_repository:
        parser.error("--github-repository or GITHUB_REPOSITORY is required")
    try:
        plan = release_plan(args.repository_path, args.tag, args.candidate, args.expected_master)
        if plan["product"] != "hub":
            raise ValueError("this workflow only publishes Hub tags.")
        check_sums(args.dir)
        local = file_hashes(args.dir)
        exists, draft, remote = _inspect(github_repository, args.tag)
        decision = publication_plan(exists=exists, draft=draft, local=local, remote=remote)
        if decision == "already-published":
            release_plan(args.repository_path, args.tag, args.candidate, args.expected_master)
            print("published Hub package already matches the accepted bytes")
            return 0
        notes = f"Home Assistant package for Sonoff Device Hub {plan['version']}."
        files = [str(args.dir / name) for name in PACKAGE_NAMES]
        if decision == "create-draft":
            _gh(github_repository, "release", "create", args.tag, *files,
                "--draft", "--verify-tag", "--title", args.tag, "--notes", notes)
        else:
            _gh(github_repository, "release", "upload", args.tag, *files, "--clobber")
        _verify_downloaded(github_repository, args.tag, local)
        # Recheck the tag after the upload and before the release becomes public.
        release_plan(args.repository_path, args.tag, args.candidate, args.expected_master)
        _gh(github_repository, "release", "edit", args.tag, "--draft=false")
        _verify_downloaded(github_repository, args.tag, local)
        print(f"published Hub package {plan['version']}")
        return 0
    except (ValueError, subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError) as error:
        print(f"Release stopped: {error}", file=sys.stderr)
        if isinstance(error, subprocess.CalledProcessError) and error.stderr:
            sys.stderr.buffer.write(error.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
