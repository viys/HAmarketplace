"""Publish master and dev Pages trees without letting either replace the other.

Master owns the site root. Dev owns /preview. A ref whose catalog did not change
keeps the files already on Pages. A ref whose files are missing is restored
only from that ref's sources.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import sys

from catalog_sources import REPOSITORY, download, quirk_artifact
from generate_catalog import load_yaml

_COMMIT = re.compile(r"[0-9a-f]{40}")
_SOURCE_FILE = re.compile(r"[a-zA-Z0-9_-]+(?:/[a-zA-Z0-9_-]+)+\.py")


def _safe(relative: str) -> Path:
    """Reject a Pages path that could escape its own tree."""
    path = Path(relative)
    if not relative or path.is_absolute() or ".." in path.parts:
        raise ValueError(f"unsafe pages path: {relative}")
    return path


def _write(root: Path, relative: str, raw: bytes) -> None:
    """Write one file underneath a single Pages prefix."""
    target = root / _safe(relative)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(raw)


def _try_download(url: str) -> bytes | None:
    """Return a Pages object, or None when this publish must not depend on it."""
    try:
        return download(url)
    except (OSError, ValueError):
        return None


def _quirk_paths(catalog: dict) -> list[str]:
    """List the quirk files a catalog promises to serve."""
    quirks = catalog.get("quirks") or {}
    if not isinstance(quirks, dict):
        raise ValueError("catalog quirks must be an object")
    paths = []
    for key, entry in quirks.items():
        if not isinstance(entry, dict) or not isinstance(entry.get("version"), str):
            raise ValueError(f"invalid quirk entry: {key}")
        paths.append(quirk_artifact(key, entry))
    return paths


def _read_catalog(directory: Path) -> dict:
    """Read the catalog generated for one ref."""
    document = json.loads((directory / "catalog.json").read_text(encoding="utf-8"))
    if not isinstance(document, dict):
        raise ValueError(f"catalog.json must be an object: {directory}")
    return document


def _complete(root: Path, catalog: dict) -> bool:
    """Require every advertised quirk file to exist in this prefix."""
    return all((root / _safe(relative)).is_file() for relative in _quirk_paths(catalog))


def _fetch_live(catalog: dict, pages_url: str) -> dict[str, bytes] | None:
    """Read the current prefix. Missing quirk bytes mean it cannot be kept."""
    base = pages_url.removesuffix("/catalog.json")
    quirks = catalog.get("quirks") or {}
    if not isinstance(quirks, dict):
        raise ValueError("catalog quirks must be an object")
    files: dict[str, bytes] = {}
    for key, entry in quirks.items():
        if not isinstance(entry, dict):
            raise ValueError(f"invalid quirk entry: {key}")
        url = entry.get("download_url")
        if not isinstance(url, str):
            return None
        body = _try_download(url)
        if body is None:
            return None
        files[quirk_artifact(key, entry)] = body
    for name in ("LICENSE", "catalog.previous.json"):
        body = _try_download(f"{base}/{name}")
        if body is not None:
            files[name] = body
    return files


def _copy_tree(src: Path, dest: Path, block_names: frozenset[str]) -> None:
    """Copy one ref's output without taking a directory owned by the other ref."""
    dest.mkdir(parents=True, exist_ok=True)
    for child in src.iterdir():
        if child.name in block_names:
            continue
        target = dest / child.name
        if child.is_dir():
            if target.exists():
                shutil.rmtree(target)
            shutil.copytree(child, target)
        else:
            shutil.copyfile(child, target)


def _fill_from_sources(sources: Path, dest: Path, catalog: dict) -> None:
    """Restore quirk bytes from the git tree that owns this prefix."""
    specs = load_yaml(sources / "quirks" / "catalog.yaml")
    for key, entry in (catalog.get("quirks") or {}).items():
        source = specs.get(key) if isinstance(specs, dict) else None
        if not isinstance(source, dict) or source.get("version") != entry.get("version"):
            raise ValueError(f"cannot restore {key} from its own sources")
        repo, commit, file = (source.get(name) for name in ("repository", "commit", "file"))
        if (
            not isinstance(repo, str) or not REPOSITORY.fullmatch(repo)
            or not isinstance(commit, str) or not _COMMIT.fullmatch(commit)
            or not isinstance(file, str) or not _SOURCE_FILE.fullmatch(file)
        ):
            raise ValueError(f"cannot restore {key} from its own sources")
        _write(dest, quirk_artifact(key, entry), download(
            f"https://raw.githubusercontent.com/{repo}/{commit}/{file}",
        ))
    license_path = sources / "LICENSE"
    if license_path.is_file():
        _write(dest, "LICENSE", license_path.read_bytes())


def _materialize(
    src: Path, dest: Path, action: str, live: dict[str, bytes] | None, sources: Path, catalog: dict,
    *, replace_dest: bool, block_names: frozenset[str],
) -> None:
    """Write one prefix from its live files, its build output, or its own sources."""
    if replace_dest and dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True, exist_ok=True)
    if action == "keep":
        _write(dest, "catalog.json", (src / "catalog.json").read_bytes())
        for relative, raw in (live or {}).items():
            _write(dest, relative, raw)
    elif action == "publish" and _complete(src, catalog):
        _copy_tree(src, dest, block_names)
    else:
        _fill_from_sources(sources, dest, catalog)
        _write(dest, "catalog.json", (src / "catalog.json").read_bytes())
    if not _complete(dest, catalog):
        raise ValueError(f"refusing to publish an incomplete tree: {dest}")


def _inspect(changed: bool, catalog: dict, pages_url: str) -> tuple[str, dict[str, bytes] | None]:
    """Choose keep, publish, or restore for a single ref."""
    if changed:
        return "publish", None
    live = _fetch_live(catalog, pages_url)
    if live is None:
        return "restore", None
    return "keep", live


def assemble(
    *, prod_dir: Path, prod_url: str, prod_changed: bool, prod_sources: Path,
    preview_dir: Path, preview_url: str, preview_changed: bool, preview_sources: Path,
    destination: Path,
) -> bool:
    """Build one site where master and dev each keep their own prefix."""
    prod_catalog = _read_catalog(prod_dir)
    preview_catalog = _read_catalog(preview_dir)
    prod_action, prod_live = _inspect(prod_changed, prod_catalog, prod_url)
    preview_action, preview_live = _inspect(preview_changed, preview_catalog, preview_url)
    deploy = prod_action != "keep" or preview_action != "keep"
    if not deploy:
        return False
    _materialize(
        prod_dir, destination, prod_action, prod_live, prod_sources, prod_catalog,
        replace_dest=False, block_names=frozenset({"preview"}),
    )
    _materialize(
        preview_dir, destination / "preview", preview_action, preview_live, preview_sources, preview_catalog,
        replace_dest=True, block_names=frozenset(),
    )
    return True


def _flag(value: str) -> bool:
    """Accept the true/false flags written by the catalog generator."""
    if value not in {"true", "false"}:
        raise argparse.ArgumentTypeError("expected true or false")
    return value == "true"


def main() -> int:
    """Assemble public/ and record whether Pages has anything new to deploy."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prod-dir", type=Path, required=True)
    parser.add_argument("--prod-url", required=True)
    parser.add_argument("--prod-changed", type=_flag, required=True)
    parser.add_argument("--prod-sources", type=Path, required=True)
    parser.add_argument("--preview-dir", type=Path, required=True)
    parser.add_argument("--preview-url", required=True)
    parser.add_argument("--preview-changed", type=_flag, required=True)
    parser.add_argument("--preview-sources", type=Path, required=True)
    parser.add_argument("--destination", type=Path, required=True)
    args = parser.parse_args()
    try:
        changed = assemble(
            prod_dir=args.prod_dir, prod_url=args.prod_url, prod_changed=args.prod_changed,
            prod_sources=args.prod_sources, preview_dir=args.preview_dir, preview_url=args.preview_url,
            preview_changed=args.preview_changed, preview_sources=args.preview_sources,
            destination=args.destination,
        )
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    if output := os.environ.get("GITHUB_OUTPUT"):
        with open(output, "a", encoding="utf-8") as stream:
            stream.write(f"changed={str(changed).lower()}\n")
    print(f"changed={str(changed).lower()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
