"""Decide whether a pull request should publish a downloadable extensions ZIP."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

from tools.pr_bot.gitutil import changed_files


def package_all_enabled(value: str | None = None) -> bool:
    """Treat the workflow switch as on only when it is explicitly enabled."""
    raw = os.environ.get("PR_PACKAGE_ALL", "false") if value is None else value
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


def decide_package(paths: list[str], *, package_all: bool) -> dict:
    """Package every pull request while the switch is on; otherwise require an extensions-only diff."""
    normalized = [path.replace("\\", "/") for path in paths if path]
    if package_all:
        return {"package": True, "reason": "package_all", "changed_files": normalized}
    if not normalized:
        return {"package": False, "reason": "empty", "changed_files": normalized}
    extensions = [path for path in normalized if path == "extensions" or path.startswith("extensions/")]
    if not extensions:
        return {"package": False, "reason": "no_extensions", "changed_files": normalized}
    if len(extensions) != len(normalized):
        return {"package": False, "reason": "mixed", "changed_files": normalized}
    return {"package": True, "reason": "extensions_only", "changed_files": normalized}


def main() -> int:
    """Print the package decision as JSON for the CI package job."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--package-all", default=None)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    decision = decide_package(
        changed_files(args.repo, args.base, args.head),
        package_all=package_all_enabled(args.package_all),
    )
    text = json.dumps(decision, indent=2) + "\n"
    if args.output:
        args.output.write_text(text, encoding="utf-8")
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
