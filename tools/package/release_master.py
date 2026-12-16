"""Validate a Hub or Extensions tag on the current master tip.

Tags do not fast-forward or otherwise move a branch.
"""

from tools.release_tag import git, main, release_plan

__all__ = ["git", "main", "release_plan"]


if __name__ == "__main__":
    raise SystemExit(main())
