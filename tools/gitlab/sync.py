"""Copy one protected GitLab ref to GitHub without moving any other ref."""

import base64
import os
from pathlib import Path
import re
import subprocess
import sys

from tools.release_tag import git


def remote_oid(repo, remote, ref):
    """Read the exact ref, keeping annotated tag objects intact."""
    # A missing tag is different from a failed remote request.
    rows = git(repo, "ls-remote", "--refs", remote, ref).stdout.splitlines()
    return next((sha for sha, name in (row.split() for row in rows) if name == ref), None)


def synchronize(repo, target, sha, tag=""):
    """Push only the pipeline's verified master commit or its original tag object."""
    if not re.fullmatch(r"[0-9a-f]{40}", sha) or sha == "0" * 40:
        raise ValueError("Missing or deleted source commit")
    ref = "refs/heads/master"
    oid = sha
    if tag:
        if not re.fullmatch(r"(?:extensions-)?v[0-9]+\.[0-9]+\.[0-9]+", tag):
            raise ValueError("Unsupported tag")
        ref = "refs/tags/" + tag
        # A detached checkout may not contain the original annotated tag.
        git(repo, "fetch", "--no-tags", "origin", ref)
        oid = git(repo, "rev-parse", "FETCH_HEAD").stdout.strip()
        if git(repo, "rev-parse", "FETCH_HEAD^{commit}").stdout.strip() != sha:
            raise ValueError("Tag changed since pipeline creation")
    old = remote_oid(repo, target, ref)
    print(f"{ref} source={oid} destination={old or 'absent'}")
    if old != oid:
        if tag and old:
            raise ValueError("Conflicting tag on GitHub")
        if not tag:
            if not old:
                raise ValueError("GitHub master is missing")
            # Full GitLab history must contain the destination as an ancestor.
            if git(repo, "merge-base", "--is-ancestor", old, oid, check=False).returncode:
                raise ValueError("GitHub master is ahead, divergent or unknown")

    if remote_oid(repo, "origin", ref) != oid:
        raise ValueError("GitLab ref changed or disappeared")
    if old != oid:
        git(repo, "-c", "push.followTags=false", "push", target, f"{oid}:{ref}")
    # Verify both ends, including idempotent retries.
    if remote_oid(repo, target, ref) != oid or remote_oid(repo, "origin", ref) != oid:
        raise ValueError("Refs changed during synchronization")
    print("Already synchronized" if old == oid else "Synchronized", ref, oid)


def main():
    """Restrict the CI entry point to protected pushes and one configured repository."""
    env = os.environ
    tag = env.get("CI_COMMIT_TAG", "")
    if (env.get("CI_PIPELINE_SOURCE") != "push" or env.get("CI_COMMIT_REF_PROTECTED") != "true"
            or env.get("CI_COMMIT_BRANCH", "") != ("" if tag else "master")):
        raise ValueError("Expected a protected master or version tag push")
    slug = env.get("GITHUB_SYNC_REPOSITORY", "")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_][A-Za-z0-9_.-]*", slug):
        raise ValueError("Set GITHUB_SYNC_REPOSITORY to owner/repository")
    token = env.pop("GITHUB_SYNC_TOKEN", "")
    if not token:
        raise ValueError("Missing environment-scoped GITHUB_SYNC_TOKEN")
    # Scope credentials to this GitHub URL. Keep them out of argv and Git config files.
    target = f"https://github.com/{slug}.git"
    basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    offset = int(env.get("GIT_CONFIG_COUNT", "0"))
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_CONFIG_COUNT"] = str(offset + 2)
    env[f"GIT_CONFIG_KEY_{offset}"] = f"http.{target}.extraHeader"
    env[f"GIT_CONFIG_VALUE_{offset}"] = f"Authorization: Basic {basic}"
    env[f"GIT_CONFIG_KEY_{offset + 1}"] = "http.followRedirects"
    env[f"GIT_CONFIG_VALUE_{offset + 1}"] = "false"
    synchronize(Path.cwd(), target, env["CI_COMMIT_SHA"], tag)


if __name__ == "__main__":
    try:
        main()
    except (subprocess.SubprocessError, ValueError) as error:
        # Git diagnostics can contain authenticated URLs.
        print(str(error) if isinstance(error, ValueError) else
              f"Git {error.cmd[1]} failed or timed out. Check access and ref protection.", file=sys.stderr)
        sys.exit(1)
