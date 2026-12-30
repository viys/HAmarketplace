"""Read Git history for pull request package-scope checks."""

from pathlib import Path
import subprocess


def git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    """Run one Git command in the repository and return decoded text output."""
    return subprocess.run(
        ["git", *args], cwd=repo, check=check, capture_output=True, text=True, encoding="utf-8",
    )


def changed_files(repo: Path, base: str, head: str) -> list[str]:
    """List paths changed between the merge base of two commits and the head."""
    output = git(repo, "diff", "--name-only", "--no-ext-diff", f"{base}...{head}").stdout
    return [line.replace("\\", "/") for line in output.splitlines() if line]
