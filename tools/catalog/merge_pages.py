"""Publish one Pages prefix while keeping the other prefix's live bytes.

Production and preview are deployed as one site. Updating one side copies the
other side from Pages. A missing catalog is left absent. Any other read error
stops the publish so a partial site cannot replace a live one.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import sys
import time
from urllib.error import HTTPError

from catalog_sources import download, pages_relative


SKIP_FILES = {"changed.txt", "acceptance.json", "resource-digests.previous.json"}
SKIP_DIRS = {"preview", "previous-hosted"}
_HOSTED_FIELDS = (("blueprints", "import_url"), ("quirks", "download_url"), ("dashboard", "download_url"))
OPTIONAL_FILES = ("catalog.previous.json", "resource-digests.json", "LICENSE")


def _write(root: Path, relative: str, raw: bytes) -> None:
    """Write one file underneath a Pages prefix."""
    path = Path(relative)
    if not relative or path.is_absolute() or ".." in path.parts:
        raise ValueError(f"unsafe pages path: {relative}")
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(raw)


def _optional(url: str) -> bytes | None:
    """Read a companion file. Only a 404 means the file is intentionally absent."""
    try:
        return download(url)
    except HTTPError as error:
        error.close()
        if error.code == 404:
            return None
        raise ValueError(f"could not read {url}") from error
    except OSError as error:
        raise ValueError(f"could not read {url}") from error


def _required(url: str) -> bytes:
    """Read a file the published catalog promises to serve."""
    try:
        return download(url)
    except (HTTPError, OSError, ValueError) as error:
        if isinstance(error, HTTPError):
            error.close()
        raise ValueError(f"could not read {url}") from error


def _hosted_paths(document: dict, base: str) -> list[str]:
    """List the files one catalog serves from this Pages prefix."""
    paths = []
    for section, field in _HOSTED_FIELDS:
        entries = document.get(section) or {}
        if isinstance(entries, dict):
            values = list(entries.values())
        elif isinstance(entries, list):
            values = entries
        else:
            raise ValueError(f"catalog {section} must be an object")
        for entry in values:
            if not isinstance(entry, dict):
                raise ValueError(f"invalid {section} entry")
            relative = pages_relative(base, entry.get(field))
            if relative and relative not in paths:
                paths.append(relative)
    return paths


def snapshot_changed(source: Path) -> bool:
    """Read the acceptance flag written beside catalog.json."""
    flag = source / "changed.txt"
    if not flag.is_file():
        raise ValueError("snapshot is missing changed.txt")
    value = flag.read_text(encoding="ascii").strip()
    if value not in {"true", "false"}:
        raise ValueError("changed.txt must be true or false")
    return value == "true"


def read_source(source: Path) -> dict[str, bytes]:
    """Read a snapshot without its CI metadata or a nested preview prefix."""
    files = {}
    for path in source.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(source).as_posix()
        parts = relative.split("/")
        if parts[0] in SKIP_DIRS or parts[-1] in SKIP_FILES or ".." in parts:
            continue
        files[relative] = path.read_bytes()
    if "catalog.json" not in files:
        raise ValueError("snapshot is missing catalog.json")
    return files


def preserve_prefix(catalog_url: str) -> dict[str, bytes] | None:
    """Copy one live prefix. A 404 catalog leaves that prefix absent."""
    if not catalog_url.endswith("/catalog.json"):
        raise ValueError("pages URL must end in /catalog.json")
    try:
        raw = download(catalog_url)
    except HTTPError as error:
        error.close()
        if error.code == 404:
            return None
        raise ValueError(f"could not read {catalog_url}") from error
    except OSError as error:
        raise ValueError(f"could not read {catalog_url}") from error
    document = json.loads(raw)
    if not isinstance(document, dict):
        raise ValueError(f"catalog is not an object: {catalog_url}")
    base = catalog_url.removesuffix("/catalog.json")
    files = {"catalog.json": raw}
    documents = [document]
    for name in OPTIONAL_FILES:
        body = _optional(f"{base}/{name}")
        if body is None:
            continue
        files[name] = body
        if name == "catalog.previous.json":
            previous = json.loads(body)
            if isinstance(previous, dict):
                documents.append(previous)
    for item in documents:
        for relative in _hosted_paths(item, base):
            if relative not in files:
                files[relative] = _required(f"{base}/{relative}")
    return files


def _write_site(destination: Path, root: dict[str, bytes], preview: dict[str, bytes]) -> None:
    """Replace destination with one complete site tree."""
    if destination.exists():
        shutil.rmtree(destination)
    for relative, raw in root.items():
        _write(destination, relative, raw)
    for relative, raw in preview.items():
        _write(destination / "preview", relative, raw)


def merge(*, update: str, source: Path, production_url: str, preview_url: str, destination: Path) -> bool:
    """Build a site that changes only the requested prefix."""
    if update not in {"production", "preview"}:
        raise ValueError("update must be production or preview")
    if not snapshot_changed(source):
        return False
    source_files = read_source(source)
    if update == "preview":
        root = preserve_prefix(production_url) or {}
        preview = source_files
    else:
        root = source_files
        preview = preserve_prefix(preview_url) or {}
    _write_site(destination, root, preview)
    return True


def rollback_files(source: Path) -> dict[str, bytes]:
    """Turn the previous catalog snapshot into the tree that should be served."""
    previous = source / "catalog.previous.json"
    if not previous.is_file():
        raise ValueError("no previous snapshot to restore")
    files = read_source(source)
    previous_root = source / "previous-hosted"
    if previous_root.is_dir():
        for path in previous_root.rglob("*"):
            if not path.is_file():
                continue
            relative = path.relative_to(previous_root).as_posix()
            if ".." in relative.split("/"):
                raise ValueError(f"unsafe pages path: {relative}")
            files[relative] = path.read_bytes()
    files["catalog.json"] = previous.read_bytes()
    old_digest = source / "resource-digests.previous.json"
    if old_digest.is_file():
        files["resource-digests.json"] = old_digest.read_bytes()
    else:
        files.pop("resource-digests.json", None)
    files.pop("catalog.previous.json", None)
    return files


def rollback(*, update: str, source: Path, production_url: str, preview_url: str, destination: Path) -> None:
    """Restore one prefix from its previous snapshot and keep the other prefix."""
    if update not in {"production", "preview"}:
        raise ValueError("rollback must be production or preview")
    restored = rollback_files(source)
    if update == "preview":
        root = preserve_prefix(production_url) or {}
        preview = restored
    else:
        root = restored
        preview = preserve_prefix(preview_url) or {}
    _write_site(destination, root, preview)


def verify_published(catalog_url: str, source: Path) -> None:
    """Require the live prefix to match the snapshot that was just deployed."""
    expected = (source / "catalog.json").read_bytes()
    if _required(catalog_url) != expected:
        raise ValueError("published catalog does not match the accepted snapshot")
    base = catalog_url.removesuffix("/catalog.json")
    document = json.loads(expected)
    for relative in _hosted_paths(document, base):
        if _required(f"{base}/{relative}") != (source / relative).read_bytes():
            raise ValueError(f"published file does not match the accepted snapshot: {relative}")
    digest = source / "resource-digests.json"
    if digest.is_file() and _required(f"{base}/resource-digests.json") != digest.read_bytes():
        raise ValueError("published resource digests do not match the accepted snapshot")


def verify_until(catalog_url: str, source: Path, attempts: int, sleep=time.sleep) -> None:
    """Retry the live check so a Pages propagation delay is not reported as success or failure too early."""
    if attempts < 1:
        raise ValueError("attempts must be positive")
    last = None
    for attempt in range(attempts):
        try:
            verify_published(catalog_url, source)
            return
        except (OSError, ValueError) as error:
            last = error
            if attempt + 1 < attempts:
                sleep(10)
    raise ValueError(f"published site did not match the accepted snapshot: {last}")


def _record(changed: bool) -> None:
    """Expose the deploy decision to the calling workflow."""
    print(f"changed={str(changed).lower()}")
    if output := os.environ.get("GITHUB_OUTPUT"):
        with open(output, "a", encoding="utf-8") as stream:
            stream.write(f"changed={str(changed).lower()}\n")


def main(argv=None) -> int:
    """Merge, restore, or verify one Pages prefix."""
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--update", choices=("production", "preview"))
    mode.add_argument("--rollback", choices=("production", "preview"))
    mode.add_argument("--verify", action="store_true")
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--destination", type=Path)
    parser.add_argument("--production-url")
    parser.add_argument("--preview-url")
    parser.add_argument("--url", help="Catalog URL checked by --verify")
    parser.add_argument("--attempts", type=int, default=6)
    args = parser.parse_args(argv)
    try:
        if args.verify:
            if not args.url:
                parser.error("--verify requires --url")
            verify_until(args.url, args.source, args.attempts)
            print("verified")
            return 0
        if not args.destination or not args.production_url or not args.preview_url:
            parser.error("a site update requires --destination, --production-url, and --preview-url")
        if args.rollback:
            rollback(update=args.rollback, source=args.source, production_url=args.production_url,
                     preview_url=args.preview_url, destination=args.destination)
            _record(True)
            return 0
        changed = merge(update=args.update, source=args.source, production_url=args.production_url,
                        preview_url=args.preview_url, destination=args.destination)
        _record(changed)
        return 0
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
        if args.destination and args.destination.exists() and not args.verify:
            shutil.rmtree(args.destination, ignore_errors=True)
        print(f"ERROR: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
