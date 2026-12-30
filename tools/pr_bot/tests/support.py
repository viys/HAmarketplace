"""Create disposable Git repositories for pull request bot tests."""

from pathlib import Path
import subprocess


def git(repo: Path, *args: str) -> str:
    """Run Git in a fixture repository and return stdout."""
    result = subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True, encoding="utf-8",
    )
    return result.stdout.strip()


def init_repo(root: Path) -> Path:
    """Create one empty repository with a local identity."""
    repo = root / "repo"
    repo.mkdir()
    git(repo, "init")
    git(repo, "config", "user.name", "PR Bot Test")
    git(repo, "config", "user.email", "pr-bot@example.invalid")
    git(repo, "checkout", "-b", "master")
    return repo


def write(repo: Path, relative: str, content: str | bytes) -> None:
    """Write one fixture file, creating parent directories as needed."""
    path = repo / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content, encoding="utf-8")


def commit(repo: Path, message: str) -> str:
    """Commit every current change and return the new HEAD SHA."""
    git(repo, "add", "-A")
    git(repo, "commit", "-m", message, "--allow-empty")
    return git(repo, "rev-parse", "HEAD")
