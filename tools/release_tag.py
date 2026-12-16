"""Validate a Hub or Extensions tag that already points at the current master tip.

vX.Y.Z publishes Hub. extensions-vX.Y.Z publishes Extensions. Neither tag moves a branch.
"""

import argparse
import json
from pathlib import Path
import re
import subprocess
import sys


HUB_TAG = re.compile(r"v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)")
EXTENSIONS_TAG = re.compile(r"extensions-v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)")


def git(repository, *arguments, check=True):
    """Run Git with argument boundaries preserved and capture diagnostics."""
    # Never invoke a shell or interpolate a revision into executable command text.
    try:
        return subprocess.run(["git", *arguments], cwd=repository, check=check,
                              capture_output=True, text=True, encoding="utf-8", timeout=120)
    except subprocess.CalledProcessError as error:
        error.add_note(error.stderr.strip())
        raise


def release_plan(repository, tag, candidate, expected_master=None):
    """Accept one stable tag only when it still names the current master commit."""
    hub = HUB_TAG.fullmatch(tag)
    extensions = EXTENSIONS_TAG.fullmatch(tag)
    if hub is None and extensions is None:
        raise ValueError("Use a stable version tag such as v1.2.3 or extensions-v1.2.3.")
    if not re.fullmatch(r"[0-9a-f]{40}", candidate):
        raise ValueError("The candidate must be a full commit SHA.")
    product = "hub" if hub is not None else "extensions"
    version = ".".join((hub or extensions).groups())
    git(repository, "fetch", "--no-tags", "origin",
        "refs/heads/master:refs/remotes/origin/master")
    master = git(repository, "rev-parse", "refs/remotes/origin/master").stdout.strip()
    if expected_master is not None and master != expected_master:
        raise ValueError("master changed after validation; rerun the release to validate the new baseline.")
    if candidate != master:
        raise ValueError("The release tag must identify the current master tip.")
    tag_ref = f"refs/tags/{tag}"
    remote_tags = dict(line.split()[::-1] for line in
                       git(repository, "ls-remote", "origin", tag_ref, tag_ref + "^{}").stdout.splitlines())
    if remote_tags.get(tag_ref + "^{}", remote_tags.get(tag_ref)) != candidate:
        raise ValueError("The remote tag no longer identifies the validated candidate.")
    return {"candidate": candidate, "master": master, "tag": tag, "product": product, "version": version}


def main(argv=None):
    """Plan a tag publish. --push is rejected because tags do not move branches."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--expected-master")
    parser.add_argument("--repository", type=Path, default=Path.cwd())
    parser.add_argument("--github-output", type=Path)
    parser.add_argument("--require-product", choices=("hub", "extensions"))
    parser.add_argument("--push", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.push:
            raise ValueError("release tags do not move branches.")
        plan = release_plan(args.repository, args.tag, args.candidate, args.expected_master)
        if args.require_product and plan["product"] != args.require_product:
            raise ValueError(f"this tag publishes {plan['product']}, not {args.require_product}.")
        if args.github_output:
            with args.github_output.open("a", encoding="utf-8") as output:
                output.write(
                    f"candidate={plan['candidate']}\nmaster={plan['master']}\n"
                    f"product={plan['product']}\nversion={plan['version']}\n"
                )
        print(json.dumps(plan))
        return 0
    except (ValueError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
        print(f"Release stopped: {error}", file=sys.stderr)
        if isinstance(error, subprocess.CalledProcessError) and error.stderr:
            print(error.stderr, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
